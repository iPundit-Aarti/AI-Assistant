"""Admin API for sources, documents, review and jobs (task 2.2 Check): every endpoint,
admin checks and audit rows; each review decision leads to the right status, chunks and
access. Real Postgres, the real app, the real worker (plain extractor, fake embedder and
the keyword screener in this process, as in test_process.py)."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import threading
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, ClassVar

import asyncpg
import pytest
from fastapi.testclient import TestClient

from lumen.app import create_app
from lumen.auth.passwords import hash_password
from lumen.config import Settings
from lumen.connectors.base import Connector, Deleted, FetchedItem, ItemRef, Skipped, TestResult
from lumen.db.migrate import migrate
from lumen.ids import uuid7
from lumen.jobs import pool
from lumen.jobs.worker import WorkerOptions, run_worker
from lumen.plugins.registry import CONNECTORS, EXTRACTORS, load_plugins

from ..conftest import MemoryKeyring
from .test_process import KeywordScreener  # noqa: F401 (registers the `keyword_test` screener)

PASSWORD = "correct horse battery staple"  # noqa: S105 (test accounts)
FAST = WorkerOptions(poll_seconds=0.05, backoff_seconds=0, housekeeping_seconds=0.2)
SALARIES = b"Name,Salary\nAlice Smith,85000\nBob Jones,72000\n"


class TokenConnector(Connector):
    """A connector with a secret, for create/test/sync (no external service)."""

    type = "token_test"
    display_name = "Token test"

    class Settings(Connector.Settings):
        url: str = "https://example.com"

    class Secrets(Connector.Secrets):
        token: str = ""

    seen_tokens: ClassVar[list[str]] = []

    async def test(self) -> TestResult:
        self.seen_tokens.append(self.secrets.token)  # type: ignore[attr-defined]
        return TestResult(True, "connected")

    async def list_changes(self, cursor: dict | None) -> Any:  # type: ignore[override]
        items: list[ItemRef | Deleted | Skipped] = [
            ItemRef("page-1", path="/page-1", mime_type="text/markdown")
        ]
        for item in items:
            yield item

    async def list_all_ids(self) -> Any:  # type: ignore[override]
        yield "page-1"

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        return FetchedItem(
            "page-1",
            "Page one",
            content=b"# Page one\n\nHello from the wiki.\n",
            mime_type="text/markdown",
            path="/page-1",
        )

    def new_cursor(self) -> dict:
        return {"done": True}


if "token_test" not in CONNECTORS.names():
    CONNECTORS.add("token_test", TokenConnector)


def query(dsn: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return list(await conn.fetch(sql, *args))
        finally:
            await conn.close()

    return asyncio.run(run())


@pytest.fixture
def env(
    fresh_database: str,
    lumen_home: Path,
    memory_keyring: MemoryKeyring,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[dict[str, Any]]:
    migrate(fresh_database, "head", role="lumen_migrator")
    memory_keyring.set_password(
        "lumen", "master-key", base64.urlsafe_b64encode(os.urandom(32)).decode()
    )
    settings = Settings.model_validate(
        {
            "database": {
                "url": fresh_database,
                "worker_url": fresh_database,
                "admin_url": fresh_database,
            },
            "storage": {"files_path": str(tmp_path / "files")},
            "search": {"embedder": "fake"},
            "ingest": {"pii_screener": "keyword_test"},
            # No rate limits (task 11.2): suites like the access leak test ask hundreds of
            # questions. tests/security sets small limits on the app where it checks them.
            "security": {
                "chat_per_minute": 0,
                "chat_per_hour": 0,
                "live_sockets_per_person": 0,
                "live_requests_per_minute": 0,
                "widget_sign_ins_per_minute": 0,
            },
        }
    )

    async def inline(function: Callable[..., Any], *args: Any, **_: Any) -> Any:
        return await asyncio.to_thread(function, *args)

    monkeypatch.setattr(pool, "run_in_process", inline)
    load_plugins()
    monkeypatch.delitem(EXTRACTORS.classes, "docling")
    users = {}
    for email, admin in (("admin@example.com", True), ("user@example.com", False)):
        users[email] = uuid7()
        query(
            fresh_database,
            "INSERT INTO users (id, email, password_hash, is_admin) VALUES ($1, $2, $3, $4)",
            users[email],
            email,
            hash_password(PASSWORD),
            admin,
        )
    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8600") as client:
        yield {"dsn": fresh_database, "settings": settings, "client": client, "users": users}


def sign_in(client: TestClient, email: str) -> TestClient:
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


@pytest.fixture
def admin(env: dict[str, Any]) -> TestClient:
    return sign_in(env["client"], "admin@example.com")


def work(env: dict[str, Any]) -> None:
    """Run the real worker until no job is waiting (except delayed ones)."""

    async def scenario() -> None:
        stop = asyncio.Event()
        task = asyncio.create_task(
            run_worker(env["settings"], stop, options=FAST, dsn=env["dsn"], worker_id="t")
        )
        conn = await asyncpg.connect(env["dsn"])
        try:
            async with asyncio.timeout(60):
                while await conn.fetchval(
                    "SELECT count(*) FROM jobs WHERE status IN ('queued', 'running') "
                    "AND run_after <= now() + interval '1 minute' AND kind <> 'delete_original'"
                ):
                    await asyncio.sleep(0.05)
        finally:
            stop.set()
            await task
            await conn.close()

    asyncio.run(scenario())


def audit_actions(dsn: str) -> list[str]:
    return [r["action"] for r in query(dsn, "SELECT action FROM audit_log ORDER BY id")]


def upload_source(admin: TestClient, name: str = "Uploads", **extra: Any) -> dict[str, Any]:
    response = admin.post("/api/admin/sources", json={"type": "upload", "name": name, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def upload(admin: TestClient, source_id: str, files: dict[str, bytes]) -> dict[str, Any]:
    response = admin.post(
        f"/api/admin/sources/{source_id}/upload",
        files=[("files", (name, data, "application/octet-stream")) for name, data in files.items()],
    )
    assert response.status_code == 200, response.text
    return response.json()


def document(admin: TestClient, external_id: str) -> dict[str, Any]:
    items = admin.get("/api/admin/documents", params={"q": external_id}).json()["items"]
    (match,) = [d for d in items if d["external_id"] == external_id]
    return admin.get(f"/api/admin/documents/{match['id']}").json()


# --- Admin checks: every admin endpoint ------------------------------------------------


def admin_routes(client: TestClient) -> list[tuple[str, str]]:
    """Every admin endpoint, from the published OpenAPI description (what the web app sees)."""
    spec = client.get("/api/openapi.json").json()
    found = []
    for path, methods in spec["paths"].items():
        if path.startswith("/api/admin/"):
            concrete = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
            found.extend((method.upper(), concrete) for method in methods)
    return found


def test_check_every_admin_endpoint_refuses_non_admins_and_signed_out(env: dict[str, Any]) -> None:
    client = env["client"]
    routes = admin_routes(client)
    assert len(routes) >= 25  # sources, rules, folders, documents, review, jobs
    for method, path in routes:
        assert client.request(method, path).status_code == 401, (method, path)
    sign_in(client, "user@example.com")
    for method, path in routes:
        response = client.request(method, path)
        assert response.status_code == 403, (method, path)
        assert response.json()["code"] == "admin_only"


def test_changes_need_the_csrf_header(admin: TestClient) -> None:
    del admin.headers["X-CSRF-Token"]
    response = admin.post("/api/admin/sources", json={"type": "upload", "name": "X"})
    assert response.status_code == 403 and response.json()["code"] == "csrf_failed"


# --- Sources ---------------------------------------------------------------------------


def test_sources_create_list_get_update_with_audit(admin: TestClient, env: dict[str, Any]) -> None:
    source = upload_source(admin, default_access=["role:staff"])
    assert source["type"] == "upload" and source["pii_policy"] == "review"
    assert source["default_access"] == ["role:staff"] and source["has_secrets"] is False
    assert admin.get("/api/admin/sources").json()[0]["id"] == source["id"]
    assert admin.get(f"/api/admin/sources/{source['id']}").json()["name"] == "Uploads"

    changed = admin.patch(
        f"/api/admin/sources/{source['id']}",
        json={"name": "Shared", "default_access": ["everyone"]},
    )
    assert changed.status_code == 200 and changed.json()["name"] == "Shared"
    # The default access changed: existing documents get their access decided again.
    jobs = query(env["dsn"], "SELECT kind, payload FROM jobs")
    assert [(j["kind"], json.loads(j["payload"])) for j in jobs] == [
        ("update_access", {"source_id": source["id"]})
    ]
    assert audit_actions(env["dsn"])[-2:] == ["source.create", "source.update"]
    (row,) = query(env["dsn"], "SELECT details FROM audit_log WHERE action = 'source.update'")
    assert json.loads(row["details"]) == {"fields": ["default_access", "name"]}


def test_source_input_is_checked(admin: TestClient) -> None:
    def create(**body: Any) -> Any:
        return admin.post("/api/admin/sources", json={"name": "X", "type": "upload", **body})

    assert create(type="nope").json()["code"] == "unknown_plugin"
    assert create(default_access=["finance"]).json()["code"] == "invalid_principal"
    no_confirm = create(pii_policy="allow")
    assert no_confirm.status_code == 400 and no_confirm.json()["code"] == "confirmation_required"
    assert create(pii_policy="allow", confirm_no_personal_data=True).status_code == 201
    assert create(config={"surprise": 1}).json()["code"] == "invalid_settings"
    assert create(schedule="every day").json()["code"] == "invalid_schedule"
    assert admin.get(f"/api/admin/sources/{uuid.uuid4()}").status_code == 404


def test_secrets_are_encrypted_never_returned_and_used_by_test(
    admin: TestClient, env: dict[str, Any]
) -> None:
    TokenConnector.seen_tokens.clear()
    response = admin.post(
        "/api/admin/sources",
        json={
            "type": "token_test",
            "name": "Wiki",
            "config": {"url": "https://wiki.example"},
            "secrets": {"token": "s3cr3t-wiki-token"},
        },
    )
    assert response.status_code == 201, response.text
    source = response.json()
    assert source["has_secrets"] is True and "s3cr3t" not in response.text
    (row,) = query(env["dsn"], "SELECT secrets_enc FROM connectors")
    assert row["secrets_enc"].startswith(b"LB1") and b"s3cr3t" not in row["secrets_enc"]
    tested = admin.post(f"/api/admin/sources/{source['id']}/test")
    assert tested.json() == {"ok": True, "message": "connected"}
    assert TokenConnector.seen_tokens == ["s3cr3t-wiki-token"]  # decrypted for the connector
    details = " ".join(
        str(r["details"]) for r in query(env["dsn"], "SELECT details FROM audit_log")
    )
    assert "s3cr3t" not in details
    assert "source.test" in audit_actions(env["dsn"])


def test_sync_now(admin: TestClient, env: dict[str, Any]) -> None:
    wiki = admin.post(
        "/api/admin/sources", json={"type": "token_test", "name": "Wiki", "secrets": {"token": "t"}}
    ).json()
    response = admin.post(f"/api/admin/sources/{wiki['id']}/sync")
    assert response.status_code == 202 and response.json() == {"queued": True}
    assert admin.post(f"/api/admin/sources/{wiki['id']}/sync").json() == {"queued": False}
    work(env)
    assert document(admin, "page-1")["status"] == "indexed"
    (row,) = query(env["dsn"], "SELECT cursor, last_sync_at FROM connectors")
    assert json.loads(row["cursor"]) == {"done": True} and row["last_sync_at"] is not None
    uploads = upload_source(admin)
    refused = admin.post(f"/api/admin/sources/{uploads['id']}/sync")
    assert refused.status_code == 409 and "upload" in refused.json()["message"]
    assert audit_actions(env["dsn"]).count("source.sync") == 2


def test_upload_files_and_folders(admin: TestClient, env: dict[str, Any]) -> None:
    source = upload_source(admin)
    result = upload(
        admin,
        source["id"],
        {
            "notes.md": b"# Notes\n\nCanteen opens at noon.\n",
            "Finance/budget.md": b"# Budget\n\nFour million.\n",
            "tool.exe": b"MZ\x90\x00",
            "../escape.md": b"# no",
        },
    )
    assert sorted(result["queued"]) == ["Finance/budget.md", "notes.md"]
    reasons = {s["external_id"]: s["reason"] for s in result["skipped"]}
    assert "not supported" in reasons["tool.exe"]
    assert "not allowed" in reasons["../escape.md"]
    work(env)
    assert document(admin, "Finance/budget.md")["path"] == "/Finance/budget.md"
    assert document(admin, "notes.md")["status"] == "indexed"
    assert "source.upload" in audit_actions(env["dsn"])
    assert admin.post(f"/api/admin/sources/{source['id']}/upload").status_code == 422  # no files


def test_access_rules_and_the_folder_tree(admin: TestClient, env: dict[str, Any]) -> None:
    source = upload_source(admin)
    upload(
        admin,
        source["id"],
        {
            "Finance/budget.md": b"# Budget\n\nFour million.\n",
            "Finance/Q1/plan.md": b"# Plan\n\nQ1.\n",
            "notes.md": b"# Notes\n\nHi.\n",
        },
    )
    work(env)
    rules = f"/api/admin/sources/{source['id']}/access-rules"
    rule = admin.post(rules, json={"path_prefix": "/Finance/", "access": ["role:finance"]})
    assert rule.status_code == 201, rule.text
    work(env)  # update_access was queued
    budget = document(admin, "Finance/budget.md")
    assert budget["access"] == ["role:finance"] and budget["access_from"] == "rule /Finance/"
    assert {tuple(c["access"]) for c in budget["chunks"]} == {("role:finance",)}
    assert document(admin, "notes.md")["access"] == ["everyone"]
    assert admin.get(rules).json() == [rule.json()]

    changed = admin.put(
        f"{rules}/{rule.json()['id']}", json={"path_prefix": "/Finance/", "access": ["role:cfo"]}
    )
    assert changed.status_code == 200
    work(env)
    assert document(admin, "Finance/Q1/plan.md")["access"] == ["role:cfo"]
    duplicate = admin.post(rules, json={"path_prefix": "/Finance/", "access": ["everyone"]})
    assert duplicate.status_code == 409

    tree = admin.get(f"/api/admin/sources/{source['id']}/folders").json()
    assert tree["path"] == "/" and tree["documents"] == 3
    (finance,) = [c for c in tree["children"] if c["name"] == "Finance"]
    assert finance["path"] == "/Finance/" and finance["documents"] == 2
    assert finance["access"] == ["role:cfo"]  # the rule set on this folder
    assert finance["children"][0]["name"] == "Q1"

    assert admin.delete(f"{rules}/{rule.json()['id']}").status_code == 204
    work(env)
    assert document(admin, "Finance/budget.md")["access"] == ["everyone"]
    assert audit_actions(env["dsn"]).count("access.rule") == 3


def test_delete_a_source_with_the_count_shown(admin: TestClient, env: dict[str, Any]) -> None:
    source = upload_source(admin)
    upload(admin, source["id"], {"a.md": b"# A\n\nText.\n", "b.md": b"# B\n\nText.\n"})
    work(env)
    preview = admin.get(f"/api/admin/sources/{source['id']}/delete-preview").json()
    assert preview["documents"] == 2 and preview["chunks"] >= 2
    wrong = admin.delete(f"/api/admin/sources/{source['id']}", params={"documents": 1})
    assert wrong.status_code == 409 and wrong.json()["details"] == {"documents": 2}
    assert (
        admin.delete(f"/api/admin/sources/{source['id']}", params={"documents": 2}).status_code
        == 204
    )
    assert query(env["dsn"], "SELECT id FROM documents") == []
    assert query(env["dsn"], "SELECT id FROM chunks") == []
    originals = query(env["dsn"], "SELECT payload FROM jobs WHERE kind = 'delete_original'")
    assert len(originals) == 2
    (row,) = query(env["dsn"], "SELECT details FROM audit_log WHERE action = 'source.delete'")
    assert json.loads(row["details"]) == {"documents": 2}


# --- Documents -------------------------------------------------------------------------


def test_documents_list_detail_retry_exclude_include_override(
    admin: TestClient, env: dict[str, Any]
) -> None:
    source = upload_source(admin)
    upload(admin, source["id"], {"a.md": b"# A\n\nAlpha text.\n", "b.md": b"# B\n\nBeta text.\n"})
    work(env)
    listing = admin.get("/api/admin/documents", params={"status": "indexed"}).json()
    assert listing["total"] == 2 and {d["external_id"] for d in listing["items"]} == {
        "a.md",
        "b.md",
    }
    assert admin.get("/api/admin/documents", params={"q": "a.md"}).json()["total"] == 1
    assert (
        admin.get("/api/admin/documents", params={"source_id": str(uuid.uuid4())}).json()["total"]
        == 0
    )
    detail = document(admin, "a.md")
    assert (
        detail["chunks"][0]["text"].startswith("Alpha")
        and detail["access_from"] == "the source's default access"
    )
    doc_id = detail["id"]

    assert admin.post(f"/api/admin/documents/{doc_id}/retry").json()["status"] == "queued"
    work(env)
    assert document(admin, "a.md")["status"] == "indexed"

    excluded = admin.post(f"/api/admin/documents/{doc_id}/exclude").json()
    assert excluded["status"] == "excluded" and document(admin, "a.md")["chunks"] == []
    again = upload(admin, source["id"], {"a.md": b"# A\n\nAlpha text, changed.\n"})
    assert again["queued"] == [] and "excluded" in again["skipped"][0]["reason"]
    assert admin.post(f"/api/admin/documents/{doc_id}/include").json()["status"] == "queued"
    work(env)
    assert document(admin, "a.md")["status"] == "indexed"

    override = admin.put(
        f"/api/admin/documents/{doc_id}/access-override",
        json={"access": ["user:00000000-0000-0000-0000-000000000009"]},
    )
    assert override.status_code == 200
    detail = document(admin, "a.md")  # at once, no worker needed
    assert (
        detail["access"]
        == detail["access_override"]
        == ["user:00000000-0000-0000-0000-000000000009"]
    )
    assert {tuple(c["access"]) for c in detail["chunks"]} == {
        ("user:00000000-0000-0000-0000-000000000009",)
    }
    assert detail["access_from"] == "set on this document"
    admin.put(f"/api/admin/documents/{doc_id}/access-override", json={"access": None})
    assert document(admin, "a.md")["access"] == ["everyone"]
    assert (
        admin.put(
            f"/api/admin/documents/{doc_id}/access-override", json={"access": ["finance"]}
        ).status_code
        == 400
    )
    actions = audit_actions(env["dsn"])
    for action in ("document.retry", "document.exclude", "document.include", "access.override"):
        assert action in actions


# --- Review ----------------------------------------------------------------------------


@pytest.fixture
def held(admin: TestClient, env: dict[str, Any]) -> Callable[[str], str]:
    source = upload_source(admin)

    def make(name: str) -> str:
        upload(admin, source["id"], {name: SALARIES})
        work(env)
        doc = document(admin, name)
        assert doc["status"] == "held", doc
        return str(doc["id"])

    make.source_id = source["id"]  # type: ignore[attr-defined]
    return make


def decide(
    admin: TestClient, document_id: str, choice: str, access: list[str] | None = None
) -> Any:
    body: dict[str, Any] = {"choice": choice}
    if access is not None:
        body["access"] = access
    return admin.post(f"/api/admin/review/{document_id}", json=body)


def test_review_queue_lists_finding_types_and_positions(
    admin: TestClient, held: Callable[[str], str]
) -> None:
    held("salaries.csv")
    (item,) = admin.get("/api/admin/review").json()["items"]
    assert item["external_id"] == "salaries.csv"
    assert item["findings"]["counts"] == {"PERSON": 2, "SALARY": 2}
    assert item["findings"]["sensitive"] == ["PERSON + SALARY"]
    positions = item["findings"]["positions"]
    assert {p["type"] for p in positions} == {"PERSON", "SALARY"}
    assert all(p["end"] > p["start"] >= 0 for p in positions)
    assert "Alice" not in json.dumps(item)  # positions, never values


def test_held_document_preview_is_encrypted_and_cleared_after_decision(
    admin: TestClient, env: dict[str, Any], held: Callable[[str], str]
) -> None:
    doc_id = held("salaries.csv")
    detail = admin.get(f"/api/admin/documents/{doc_id}").json()
    assert detail["review_preview"]["text"].startswith("| Name | Salary |")
    assert detail["review_preview"]["truncated"] is False
    assert "Alice" not in json.dumps(detail["findings"])
    (row,) = query(env["dsn"], "SELECT review_preview_enc FROM documents WHERE id = $1", doc_id)
    assert row["review_preview_enc"].startswith(b"LB1")
    assert b"Alice Smith" not in row["review_preview_enc"]

    decided = decide(admin, doc_id, "restrict", ["role:hr"])
    assert decided.status_code == 200
    (row,) = query(env["dsn"], "SELECT review_preview_enc FROM documents WHERE id = $1", doc_id)
    assert row["review_preview_enc"] is None
    work(env)
    detail = admin.get(f"/api/admin/documents/{doc_id}").json()
    assert detail["review_preview"] is None
    assert any(event["action"] == "pii.decision" for event in detail["history"])


def test_admin_search_includes_restricted_indexed_documents(
    admin: TestClient, env: dict[str, Any]
) -> None:
    source = upload_source(admin, default_access=["role:finance"])
    upload(
        admin,
        source["id"],
        {"Finance/plan.md": b"# Plan\n\nThe pterodactyl initiative is funded.\n"},
    )
    work(env)

    nobody = upload_source(admin, default_access=[])
    upload(
        admin,
        nobody["id"],
        {"private.md": b"# Private\n\nThe pterodactyl memo is indexed for nobody.\n"},
    )
    work(env)

    response = admin.post(
        "/api/admin/documents/search", json={"question": "pterodactyl initiative"}
    )
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert results
    assert results[0]["text"] == "The pterodactyl initiative is funded."
    assert results[0]["access"] == ["role:finance"]
    assert any("memo is indexed for nobody" in item["text"] for item in results)
    assert "search" in audit_actions(env["dsn"])


def test_check_approve_indexes_as_is(
    admin: TestClient, env: dict[str, Any], held: Callable[[str], str]
) -> None:
    doc_id = held("salaries.csv")
    assert decide(admin, doc_id, "approve").json()["status"] == "queued"
    work(env)
    doc = document(admin, "salaries.csv")
    assert (doc["status"], doc["pii_status"], doc["access"]) == (
        "indexed",
        "approved",
        ["everyone"],
    )
    assert any("Alice Smith" in c["text"] for c in doc["chunks"])


def test_check_redact_indexes_without_the_findings(
    admin: TestClient, env: dict[str, Any], held: Callable[[str], str]
) -> None:
    doc_id = held("salaries.csv")
    decide(admin, doc_id, "redact")
    work(env)
    doc = document(admin, "salaries.csv")
    assert (doc["status"], doc["pii_status"]) == ("indexed", "redacted")
    text = " ".join(c["text"] for c in doc["chunks"])
    assert "Alice" not in text and "85000" not in text and "[PERSON]" in text


def test_check_restrict_indexes_for_the_chosen_roles_only(
    admin: TestClient, env: dict[str, Any], held: Callable[[str], str]
) -> None:
    doc_id = held("salaries.csv")
    assert decide(admin, doc_id, "restrict").status_code == 400  # roles are required
    decide(admin, doc_id, "restrict", ["role:hr"])
    work(env)
    doc = document(admin, "salaries.csv")
    assert (doc["status"], doc["pii_status"]) == ("indexed", "approved")
    assert doc["access"] == doc["access_override"] == ["role:hr"]
    assert {tuple(c["access"]) for c in doc["chunks"]} == {("role:hr",)}


def test_check_exclude_never_indexes(
    admin: TestClient, env: dict[str, Any], held: Callable[[str], str]
) -> None:
    doc_id = held("salaries.csv")
    assert decide(admin, doc_id, "exclude").json()["status"] == "excluded"
    work(env)
    doc = document(admin, "salaries.csv")
    assert (doc["status"], doc["chunks"]) == ("excluded", [])


def test_each_decision_is_audited_and_only_held_documents_can_be_decided(
    admin: TestClient, env: dict[str, Any], held: Callable[[str], str]
) -> None:
    doc_id = held("salaries.csv")
    decide(admin, doc_id, "restrict", ["role:hr"])
    (row,) = query(
        env["dsn"], "SELECT actor_id, target, details FROM audit_log WHERE action = 'pii.decision'"
    )
    assert row["actor_id"] == env["users"]["admin@example.com"]
    assert row["target"] == f"document:{doc_id}"
    assert json.loads(row["details"]) == {"choice": "restrict", "access": ["role:hr"]}
    work(env)
    again = decide(admin, doc_id, "approve")
    assert again.status_code == 409 and again.json()["code"] == "not_held"


def test_a_decision_covers_only_the_content_it_was_made_on(
    admin: TestClient, env: dict[str, Any], held: Callable[[str], str]
) -> None:
    doc_id = held("salaries.csv")
    decide(admin, doc_id, "approve")
    work(env)
    upload(admin, held.source_id, {"salaries.csv": SALARIES})  # type: ignore[attr-defined]
    work(env)
    assert document(admin, "salaries.csv")["status"] == "indexed"  # same content: still approved
    upload(admin, held.source_id, {"salaries.csv": SALARIES + b"Carol Diaz,91000\n"})  # type: ignore[attr-defined]
    work(env)
    doc = document(admin, "salaries.csv")
    assert (doc["status"], doc["chunks"]) == ("held", [])  # changed: screened and held again


def test_bulk_decisions(admin: TestClient, env: dict[str, Any], held: Callable[[str], str]) -> None:
    first, second = held("a.csv"), held("b.csv")
    response = admin.post(
        "/api/admin/review/bulk",
        json={"document_ids": [first, second, str(uuid.uuid4())], "choice": "approve"},
    )
    body = response.json()
    assert sorted(body["decided"]) == sorted([first, second]) and len(body["skipped"]) == 1
    work(env)
    assert {document(admin, n)["status"] for n in ("a.csv", "b.csv")} == {"indexed"}
    assert audit_actions(env["dsn"]).count("pii.decision") == 2


# --- Jobs ------------------------------------------------------------------------------


def test_jobs_waiting_failed_and_retry(admin: TestClient, env: dict[str, Any]) -> None:
    query(
        env["dsn"],
        "INSERT INTO jobs (kind, payload, status, attempts, last_error) VALUES "
        "('process_document', '{}', 'failed', 5, 'Extracting text failed'), "
        "('sync_connector', '{}', 'queued', 0, NULL)",
    )
    failed = admin.get("/api/admin/jobs", params={"status": "failed"}).json()
    assert [(j["kind"], j["attempts"], j["last_error"]) for j in failed] == [
        ("process_document", 5, "Extracting text failed")
    ]
    assert [j["kind"] for j in admin.get("/api/admin/jobs").json()] == ["sync_connector"]  # waiting
    retried = admin.post(f"/api/admin/jobs/{failed[0]['id']}/retry").json()
    assert (retried["status"], retried["attempts"]) == ("queued", 0)
    assert (
        admin.post(f"/api/admin/jobs/{failed[0]['id']}/retry").status_code == 409
    )  # not failed now
    assert admin.post("/api/admin/jobs/999999/retry").status_code == 404
    assert "job.retry" in audit_actions(env["dsn"])


def test_openapi_describes_the_admin_api(env: dict[str, Any]) -> None:
    spec = env["client"].get("/api/openapi.json").json()
    for path in (
        "/api/admin/sources",
        "/api/admin/documents",
        "/api/admin/documents/search",
        "/api/admin/review",
        "/api/admin/jobs",
        "/api/admin/sources/{source_id}/access-rules",
        "/api/admin/review/bulk",
    ):
        assert path in spec["paths"], path


# --- Task 2.5: what the portal's wizard and source page need ---------------------------


def test_connector_types_describe_their_forms(admin: TestClient) -> None:
    types = {t["type"]: t for t in admin.get("/api/admin/connector-types").json()}
    upload = types["upload"]
    assert upload["display_name"] == "Upload" and upload["can_sync"] is False
    # `paths` is for `lumen ingest` only: the portal's form never shows it.
    assert upload["settings_schema"]["properties"] == {}
    token = types["token_test"]
    assert token["can_sync"] is True
    assert set(token["settings_schema"]["properties"]) == {"url"}
    assert set(token["secrets_schema"]["properties"]) == {"token"}


def test_a_connection_can_be_tested_before_the_source_is_saved(
    admin: TestClient, env: dict[str, Any]
) -> None:
    TokenConnector.seen_tokens.clear()
    response = admin.post(
        "/api/admin/connector-types/token_test/test",
        json={"config": {"url": "https://wiki.example"}, "secrets": {"token": "try-me"}},
    )
    assert response.json() == {"ok": True, "message": "connected"}
    assert TokenConnector.seen_tokens == ["try-me"]
    assert query(env["dsn"], "SELECT id FROM connectors") == []  # nothing saved
    bad = admin.post("/api/admin/connector-types/token_test/test", json={"config": {"nope": 1}})
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_settings"


def test_jobs_of_one_source_including_finished_ones(admin: TestClient, env: dict[str, Any]) -> None:
    wiki = admin.post("/api/admin/sources", json={"type": "token_test", "name": "Wiki"}).json()
    other = admin.post("/api/admin/sources", json={"type": "token_test", "name": "Other"}).json()
    admin.post(f"/api/admin/sources/{wiki['id']}/sync")
    admin.post(f"/api/admin/sources/{other['id']}/sync")
    work(env)
    history = admin.get(
        "/api/admin/jobs", params={"source_id": wiki["id"], "status": "recent"}
    ).json()
    assert [(j["kind"], j["status"]) for j in history] == [("sync_connector", "done")]
    assert history[0]["finished_at"] is not None


def test_search_ingest_settings_are_saved_and_credentials_stay_encrypted(
    admin: TestClient, env: dict[str, Any]
) -> None:
    path = "/api/admin/settings/search-ingest"
    initial = admin.get(path)
    assert initial.status_code == 200, initial.text
    settings = initial.json()
    assert settings["search"]["reranker"] == "none"
    assert settings["has_provider_api_key"] is False

    secret = "provider-test-key-must-not-be-returned"  # noqa: S105 (test credential)
    saved = admin.put(
        path,
        json={
            "search": settings["search"],
            "ingest": {
                **settings["ingest"],
                "max_file_mb": 75,
                "pii_custom_patterns": [
                    {
                        "name": "EMPLOYEE_ID",
                        "regex": r"EMP-\d{6}",
                        "score": 0.9,
                        "sensitive_with_person": True,
                    }
                ],
            },
            "provider_api_key": secret,
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["ingest"]["max_file_mb"] == 75
    assert body["has_provider_api_key"] is True
    assert "provider_api_key" not in body
    assert secret not in saved.text

    stored = query(
        env["dsn"],
        "SELECT value::text AS value FROM settings WHERE key = 'portal.provider_credentials'",
    )[0]["value"]
    assert secret not in stored
    audit = query(
        env["dsn"],
        "SELECT details::text AS details FROM audit_log WHERE action = 'settings.update'",
    )[-1]["details"]
    assert secret not in audit
    assert "provider_api_key" not in audit

    invalid = admin.put(
        path,
        json={
            "search": settings["search"],
            "ingest": {
                **settings["ingest"],
                "pii_custom_patterns": [{"name": "BAD", "regex": "["}],
            },
        },
    )
    assert invalid.status_code == 422


def test_embedder_and_reranker_tests_return_timing_and_output_size(admin: TestClient) -> None:
    embedder = admin.post(
        "/api/admin/settings/search-ingest/test-embedder",
        json={"embedder": "fake", "embedding_model": "microsoft/harrier-oss-v1-0.6b"},
    )
    assert embedder.status_code == 200, embedder.text
    assert embedder.json()["output_size"] == 1024
    assert embedder.json()["elapsed_ms"] >= 0

    reranker = admin.post(
        "/api/admin/settings/search-ingest/test-reranker",
        json={"reranker": "none", "reranker_model": "Qwen/Qwen3-Reranker-0.6B"},
    )
    assert reranker.status_code == 200, reranker.text
    assert reranker.json()["output_size"] == 2
    assert reranker.json()["elapsed_ms"] >= 0


def test_reembedding_keeps_search_available_until_the_new_model_is_ready(
    admin: TestClient, env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    source_id, document_id, chunk_id = uuid7(), uuid7(), uuid7()
    vector = "[" + ",".join(["0"] * 1024) + "]"
    query(
        env["dsn"],
        "INSERT INTO connectors (id, type, name, config) VALUES ($1, 'upload', 'Re-embed', '{}')",
        source_id,
    )
    query(
        env["dsn"],
        "INSERT INTO documents (id, connector_id, external_id, title, access, status) "
        "VALUES ($1, $2, 'reembed-fixture', 'Re-embed fixture', '{everyone}', 'indexed')",
        document_id,
        source_id,
    )
    query(
        env["dsn"],
        "INSERT INTO chunks (id, document_id, position, text, token_count, access, embedding) "
        "VALUES ($1, $2, 0, 'alpha sprocket remains searchable', 4, '{everyone}', $3::halfvec)",
        chunk_id,
        document_id,
        vector,
    )

    path = "/api/admin/settings/search-ingest"
    current = admin.get(path).json()
    next_model = "test/new-embedding-model"
    changed = admin.put(
        path,
        json={
            "search": {**current["search"], "embedding_model": next_model},
            "ingest": current["ingest"],
        },
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["search"]["embedding_model"] != next_model
    assert changed.json()["pending_embedding"] == {
        "embedder": current["search"]["embedder"],
        "embedding_model": next_model,
        "query_instruction": current["search"]["query_instruction"],
    }

    queued = admin.post(f"{path}/re-embed")
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["job_id"]

    started, release = threading.Event(), threading.Event()

    class SlowTestEmbedder:
        dimensions = 1024

        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            started.set()
            if not release.wait(10):
                raise TimeoutError("test embedder was not released")
            return [[0.01] * self.dimensions for _ in texts]

    from lumen.ingest import reembed

    monkeypatch.setattr(reembed, "start_embedder", lambda _: SlowTestEmbedder())

    async def scenario() -> None:
        stop = asyncio.Event()
        worker = asyncio.create_task(
            run_worker(
                env["settings"], stop, options=FAST, dsn=env["dsn"], worker_id="reembed-test"
            )
        )
        conn = await asyncpg.connect(env["dsn"])
        try:
            assert await asyncio.to_thread(started.wait, 20)
            from lumen.search.query import search as run_search

            results = await run_search(env["settings"], "alpha sprocket", ["everyone"])
            assert any(item.ranked.hit.title == "Re-embed fixture" for item in results)
            release.set()
            async with asyncio.timeout(30):
                while (
                    await conn.fetchval("SELECT status FROM jobs WHERE id = $1", job_id) != "done"
                ):
                    await asyncio.sleep(0.05)
        finally:
            release.set()
            stop.set()
            await worker
            await conn.close()

    asyncio.run(scenario())
    final = admin.get(path).json()
    assert final["search"]["embedding_model"] == next_model
    assert final["pending_embedding"] is None
    assert query(
        env["dsn"], "SELECT embedding_next IS NULL AS clear FROM chunks WHERE id = $1", chunk_id
    )[0]["clear"]


# --- Website source fix (pilot change 2026-12-23) -------------------------------------


def test_website_source_saves_with_defaults_and_plain_errors(
    admin: TestClient, env: dict[str, Any]
) -> None:
    bad = admin.post(
        "/api/admin/sources",
        json={"type": "website", "name": "Site", "config": {"start_urls": ["https//x"]}},
    )
    assert bad.status_code == 400
    assert "Start URLs" in bad.json()["message"]
    assert "full web address" in bad.json()["message"]

    site = admin.post(
        "/api/admin/sources",
        json={
            "type": "website",
            "name": "Site",
            "config": {"start_urls": ["www.example.com"], "allowed_domains": []},
            "secrets": {"request_header_name": "", "request_header_value": ""},
        },
    )
    assert site.status_code == 201, site.text
    config = site.json()["config"]
    assert config["start_urls"] == ["https://www.example.com/"]
    assert config["allowed_domains"] == ["www.example.com"]


def test_switching_a_website_source_to_live_removes_its_stored_pages(
    admin: TestClient, env: dict[str, Any]
) -> None:
    site = admin.post(
        "/api/admin/sources",
        json={
            "type": "website",
            "name": "Site",
            "config": {"start_urls": ["https://www.example.com/"]},
            "schedule": "0 2 * * *",
        },
    ).json()
    document_id = uuid7()
    query(
        env["dsn"],
        "INSERT INTO documents (id, connector_id, external_id, title, access, status) "
        "VALUES ($1, $2, 'https://www.example.com/', 'Home', '{everyone}', 'indexed')",
        document_id,
        uuid.UUID(site["id"]),
    )

    live = admin.patch(
        f"/api/admin/sources/{site['id']}",
        json={"config": {"start_urls": ["https://www.example.com/"], "mode": "live"}},
    )

    assert live.status_code == 200, live.text
    assert live.json()["config"]["mode"] == "live"
    assert live.json()["schedule"] is None
    status = query(env["dsn"], "SELECT status FROM documents WHERE id = $1", document_id)
    assert status[0]["status"] == "deleted"
