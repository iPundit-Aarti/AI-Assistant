"""Set-up for the access leak suite: the fictional company (company.py) loaded into a real
Postgres through the admin API and the real worker, the way an admin would set it up,
then checked against the ground truth before any question is asked."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lumen.access.principals import forget
from lumen.auth.passwords import hash_password
from lumen.ids import uuid7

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
from .company import DRIVE, GRANTED_GROUP, GRANTED_ROLE, ROLES, RULES, SPACE, WIKI, build_company

# The helper model asks for a search of the question as written (empty search_query).
UNDERSTANDING = {
    "search_query": "",
    "needs_search": True,
    "wants_person_data": False,
    "wants_human": False,
    "title": "A question",
}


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
    _add_model(dsn)
    _check_stored_access(dsn, built)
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


def _add_model(dsn: str) -> None:
    """The echo model (it repeats everything it is sent) with tools, so every source and
    tool result reaches the answer, the citations and the stream."""
    query(
        dsn,
        "INSERT INTO model_providers (id, kind, name, config) VALUES ($1, 'fake', 'Fake', $2)",
        uuid7(),
        json.dumps({"json": json.dumps(UNDERSTANDING)}),
    )
    query(
        dsn,
        "INSERT INTO model_profiles (id, name, chat_model, helper_model, capabilities, "
        "is_default) VALUES ($1, 'Default', 'Fake:fake/echo', 'Fake:fake/helper', $2, true)",
        uuid7(),
        json.dumps({"chat": True, "tools": True, "context_window": 32768}),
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
