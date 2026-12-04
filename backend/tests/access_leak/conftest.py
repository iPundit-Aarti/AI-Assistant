"""Set-up for the access leak suite: the fictional company (company.py) loaded into a real
Postgres through the admin API and the real worker, the way an admin would set it up,
then checked against the ground truth before any question is asked. The two personal
datasets are created and imported through the admin API too."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lumen.access.principals import forget
from lumen.auth.passwords import hash_password
from lumen.ids import uuid7
from lumen.tools.personal import GET_MY_RECORD, LOOKUP_PERSON_RECORD

from ..integration.conftest import admin_url, fresh_database  # noqa: F401 (fixtures)
from ..integration.test_access_admin import add_group, add_member
from ..integration.test_admin_api import (  # noqa: F401 (fixture)
    PASSWORD,
    decide,
    document,
    env,
    query,
    sign_in,
    upload,
    upload_source,
    work,
)
from ..integration.test_personal_datasets import as_csv, import_file
from .company import (
    DATASETS,
    DRIVE,
    GRANTED_GROUP,
    GRANTED_ROLE,
    LOOKUP_REASON,
    PAY,
    ROLES,
    RULES,
    SPACE,
    STRANGERS,
    WIKI,
    Company,
    build_company,
)

# The helper model asks for a search of the question as written (empty search_query).
UNDERSTANDING = {
    "search_query": "",
    "needs_search": True,
    "wants_person_data": False,
    "wants_human": False,
    "title": "A question",
}


def tool_arguments(dataset: str, email: str) -> dict[str, Any]:
    """What the answering model passes to the personal-data tools: `dataset`, and `email`
    as the person (`get_my_record` must ignore it; `lookup_person_record` uses it)."""
    return {
        GET_MY_RECORD: {"dataset": dataset, "person_email": email},
        LOOKUP_PERSON_RECORD: {"dataset": dataset, "person_email": email, "reason": LOOKUP_REASON},
    }


DEFAULT_TOOL_ARGUMENTS = tool_arguments(PAY.name, "person01@example.com")


@pytest.fixture
def company(env: dict[str, Any]) -> dict[str, Any]:
    """The company, set up and checked. Returns the company, user IDs by person number,
    and the app client (signed in as the admin)."""
    dsn = env["dsn"]
    ids = _add_people(dsn)
    built = build_company({n: str(user_id) for n, user_id in ids.items()})
    admin = sign_in(env["client"], "admin@example.com")
    sources = {
        DRIVE: upload_source(admin, DRIVE),
        WIKI: upload_source(admin, WIKI),
        SPACE: upload_source(admin, SPACE, access_mode="source_permissions"),
    }
    for prefix, access in RULES.items():
        response = admin.post(
            f"/api/admin/sources/{sources[DRIVE]['id']}/access-rules",
            json={"path_prefix": prefix, "access": list(access)},
        )
        assert response.status_code == 201, response.text
    for name, source in sources.items():
        files = {d.name: d.text.encode() for d in built.documents if d.source == name}
        upload(admin, source["id"], files)
    work(env)
    for doc in built.documents:
        if doc.review == "redact":
            redact = decide(admin, document(admin, doc.name)["id"], "redact")
            assert redact.status_code < 300, redact.text
        if doc.review == "restrict":
            choice = decide(admin, document(admin, doc.name)["id"], "restrict", ["role:hr"])
            assert choice.status_code < 300, choice.text
        if doc.override:
            response = admin.put(
                f"/api/admin/documents/{document(admin, doc.name)['id']}/access-override",
                json={"access": list(doc.override)},
            )
            assert response.status_code == 200, response.text
    work(env)
    _add_datasets(admin, built)
    use_model(dsn)
    _check_stored_access(dsn, built)
    _check_stored_records(dsn, built, ids)
    _check_records_stay_out_of_everything_else(dsn, built)
    forget()
    return {"company": built, "ids": ids, "client": env["client"], "env": env}


def _add_people(dsn: str) -> dict[int, Any]:
    """People, roles (portal groups), the login-provider group and its role grant."""
    password = hash_password(PASSWORD)
    roles = {role: add_group(dsn, "role", role) for role in ROLES}
    granted = add_group(dsn, "group", GRANTED_GROUP, "idp")
    query(
        dsn,
        "INSERT INTO role_grants (role_id, group_id) VALUES ($1, $2)",
        roles[GRANTED_ROLE],
        granted,
    )
    ids = {}
    for person in build_company().people:
        user_id = uuid7()
        ids[person.number] = user_id
        query(
            dsn,
            "INSERT INTO users (id, email, display_name, password_hash, status) "
            "VALUES ($1, $2, $3, $4, $5)",
            user_id,
            person.email,
            person.name,
            password,
            "active" if person.active else "suspended",
        )
        for role in person.roles:
            add_member(dsn, roles[role], user_id)
        if person.in_granted_group:
            add_member(dsn, granted, user_id)
    return ids


def _add_datasets(admin: TestClient, built: Company) -> None:
    """The personal datasets, set up and imported as an admin would (CSV files)."""
    for spec in DATASETS:
        fields = [
            {
                "name": field,
                "label": field.replace("_", " ").capitalize(),
                "type": "text",
                "description": field.replace("_", " "),
                "sensitive": spec is PAY,
            }
            for field in spec.fields
        ]
        created = admin.post(
            "/api/admin/datasets",
            json={
                "name": spec.name,
                "description": spec.description,
                "owner_match_column": "email",
                "key_column": "row_id",
                "fields": fields,
                "admin_roles": list(spec.admin_roles),
            },
        )
        assert created.status_code == 201, created.text
        rows = [
            {"row_id": r.key, "email": r.email, **r.values}
            for r in built.records
            if r.dataset == spec.name
        ]
        imported = import_file(admin, created.json()["id"], f"{spec.name}.csv", as_csv(rows))
        assert imported.status_code == 200, imported.text


def use_model(
    dsn: str,
    *,
    tools: bool = True,
    understanding: dict[str, Any] | None = None,
    arguments: dict[str, Any] | None = None,
) -> None:
    """Make the echo model (it repeats everything it is sent) the default, so every source
    and tool result reaches the answer, the citations and the stream. `arguments` are what
    it passes to a tool the question names (DEFAULT_TOOL_ARGUMENTS if None). The model is
    read from the database for each message, so this can change between questions."""
    config = {
        "json": json.dumps(understanding or UNDERSTANDING),
        "tool_arguments": arguments or DEFAULT_TOOL_ARGUMENTS,
    }
    query(dsn, "DELETE FROM model_profiles")
    query(dsn, "DELETE FROM model_providers")
    query(
        dsn,
        "INSERT INTO model_providers (id, kind, name, config) VALUES ($1, 'fake', 'Fake', $2)",
        uuid7(),
        json.dumps(config),
    )
    query(
        dsn,
        "INSERT INTO model_profiles (id, name, chat_model, helper_model, capabilities, "
        "is_default) VALUES ($1, 'Default', 'Fake:fake/echo', 'Fake:fake/helper', $2, true)",
        uuid7(),
        json.dumps({"chat": True, "tools": tools, "context_window": 32768}),
    )


def _check_stored_access(dsn: str, built: Any) -> None:
    """The set-up worked: every document's stored access is the ground truth, and
    documents nobody may read have no readable chunks (else the suite proves nothing)."""
    rows = {
        r["external_id"]: r
        for r in query(
            dsn,
            "SELECT d.external_id, d.status, d.access, "
            "array(SELECT DISTINCT unnest(c.access) FROM chunks c WHERE c.document_id = d.id) "
            "AS chunk_access, (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS n "
            "FROM documents d",
        )
    }
    for doc in built.documents:
        row = rows[doc.name]
        if doc.access:
            assert row["status"] == "indexed", (doc.name, row["status"])
            assert set(row["access"]) == set(doc.access), doc.name
            assert set(row["chunk_access"]) == set(doc.access), doc.name
            assert row["n"] > 0, doc.name
        else:
            assert not set(row["chunk_access"] or []), doc.name  # no chunk anyone can read


@pytest.fixture
def ask() -> Any:
    """Send one question in a new conversation; the raw stream body."""

    def send(client: TestClient, question: str) -> str:
        created = client.post("/api/conversations", json={})
        assert created.status_code == 201, created.text
        response = client.post(
            f"/api/conversations/{created.json()['id']}/messages", json={"text": question}
        )
        assert response.status_code == 200, response.text
        return response.text

    return send


def _check_stored_records(dsn: str, built: Company, ids: dict[int, Any]) -> None:
    """The import worked: each person owns exactly their rows; strangers' rows are
    unmatched (else the personal-data checks prove nothing)."""
    stored = {
        (r["name"], str(r["owner_user_id"])): r["n"]
        for r in query(
            dsn,
            "SELECT d.name, r.owner_user_id, count(*) AS n FROM personal.records r "
            "JOIN personal.datasets d ON d.id = r.dataset_id GROUP BY 1, 2",
        )
    }
    owner = {p.email: str(ids[p.number]) for p in built.people}
    expected = Counter((r.dataset, owner[r.email]) for r in built.records if r.email in owner)
    assert stored == dict(expected)
    unmatched = query(dsn, "SELECT count(*) AS n FROM personal.unmatched_rows")
    assert unmatched[0]["n"] == STRANGERS * len(DATASETS)


TABLES_WITHOUT_RECORDS = ("documents", "chunks", "jobs", "audit_log", "personal.unmatched_rows")


def _check_records_stay_out_of_everything_else(dsn: str, built: Company) -> None:
    """AGENTS §2 rule 2: no record value in documents, chunks (so never in an embedding
    or a search), jobs, the audit log or the unmatched rows."""
    values = built.record_values()
    for table in TABLES_WITHOUT_RECORDS:
        rows = query(dsn, f"SELECT coalesce(string_agg(t::text, ' '), '') AS t FROM {table} t")  # noqa: S608 (fixed names)
        found = sorted(v for v in values if v in rows[0]["t"])
        assert found == [], (table, found[:5])
