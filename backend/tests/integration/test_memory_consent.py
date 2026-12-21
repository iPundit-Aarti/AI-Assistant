"""Consent to memory and the person's memory rights (task 9.1 Check, DESIGN §14.1, §6.4):

- no consent → no memory job runs (the gate `memory_allowed`, checked after every answer);
- a new policy version shows the card again.

Plus: the consent API (both off is an answer; an outdated version is refused), the
admin's policy text (a changed text gets a new version), the person's memories (list,
delete one, delete all; never another person's, also under row-level security as
`lumen_app`), the per-conversation switch and the export.
"""

# The `env` and `admin` fixtures are imported and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient

from lumen.chat import turn
from lumen.crypto.box import load_box
from lumen.db.session import user_session
from lumen.ids import uuid7
from lumen.memory.policy import DEFAULT_POLICY_TEXT

from .test_admin_api import (  # noqa: F401 (fixtures)
    admin,
    env,
    query,
    sign_in,
)
from .test_personal_datasets import run_as_app
from .test_personal_tools import _add_person, ask, use_model

ALICE = "alice@example.com"
BOB = "bob@example.com"


@pytest.fixture
def people(env: dict[str, Any]) -> dict[str, uuid.UUID]:
    return {email: _add_person(env["dsn"], email) for email in (ALICE, BOB)}


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """What the memory gate decided after each answer."""
    decisions: list[bool] = []
    real = turn.memory_allowed

    async def spy(*args: Any, **kwargs: Any) -> bool:
        allowed = await real(*args, **kwargs)
        decisions.append(allowed)
        return allowed

    monkeypatch.setattr(turn, "memory_allowed", spy)
    return decisions


def consent(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/me/consent")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def choose(client: TestClient, version: str, *, preferences: bool, work: bool) -> Any:
    return client.put(
        "/api/me/consent",
        json={"preferences": preferences, "work_context": work, "policy_version": version},
    )


def add_memory(env: dict[str, Any], user_id: uuid.UUID, text: str) -> uuid.UUID:
    """A memory as task 9.2's job would store it (encrypted, `messages` key)."""
    memory_id = uuid7()

    async def go() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            box = await load_box(conn, env["settings"])
            await conn.execute(
                "INSERT INTO memories (id, user_id, category, content_enc, expires_at) "
                "VALUES ($1, $2, 'preferences', $3, $4)",
                memory_id,
                user_id,
                box.encrypt("messages", text.encode("utf-8")),
                datetime.now(UTC) + timedelta(days=365),
            )
        finally:
            await conn.close()

    asyncio.run(go())
    return memory_id


# --- Check: no consent → no memory job runs ---------------------------------------------------


def test_check_without_consent_no_memory_job_runs(
    env: dict[str, Any], people: dict[str, uuid.UUID], gate: list[bool]
) -> None:
    use_model(env["dsn"])
    ask(env["client"], ALICE, "What is the travel policy?")
    assert gate == [False]  # never asked: nothing consented

    client = sign_in(env["client"], ALICE)
    assert choose(client, "1", preferences=False, work=False).status_code == 200
    ask(env["client"], ALICE, "And for trains?")
    assert gate[-1] is False  # both switched off

    assert choose(client, "1", preferences=True, work=False).status_code == 200
    ask(env["client"], ALICE, "And for planes?")
    assert gate[-1] is True  # one category is enough


def test_the_job_doesnt_run_when_the_conversation_or_memory_is_off(
    env: dict[str, Any], people: dict[str, uuid.UUID], gate: list[bool], monkeypatch: Any
) -> None:
    use_model(env["dsn"])
    client = sign_in(env["client"], ALICE)
    choose(client, "1", preferences=True, work=True)
    created = client.post("/api/conversations", json={"remember": False})
    assert created.status_code == 201
    response = client.post(
        f"/api/conversations/{created.json()['id']}/messages", json={"text": "Hello"}
    )
    assert response.status_code == 200
    assert gate == [False]  # memory switched off for this conversation

    monkeypatch.setattr(env["settings"].memory, "enabled", False)
    ask(env["client"], ALICE, "Hello again")
    assert gate[-1] is False  # memory switched off for everyone
    assert consent(sign_in(env["client"], ALICE))["needs_answer"] is False  # no card either


# --- Check: a new policy version shows the card again -----------------------------------------


def test_check_a_new_policy_version_shows_the_card_again(
    env: dict[str, Any], admin: TestClient, people: dict[str, uuid.UUID], gate: list[bool]
) -> None:
    policy = admin.get("/api/admin/settings/memory-policy").json()
    assert policy == {"text": DEFAULT_POLICY_TEXT, "version": "1"}

    client = sign_in(env["client"], ALICE)
    first = consent(client)
    assert first["needs_answer"] is True
    assert first["policy_text"] == DEFAULT_POLICY_TEXT
    assert (first["preferences"], first["work_context"]) == (False, False)  # off by default
    choose(client, "1", preferences=True, work=False)
    assert consent(client)["needs_answer"] is False

    admin = sign_in(env["client"], "admin@example.com")
    same = admin.put("/api/admin/settings/memory-policy", json={"text": DEFAULT_POLICY_TEXT})
    assert same.json()["version"] == "1"  # the same text: nobody is asked again
    changed = admin.put(
        "/api/admin/settings/memory-policy", json={"text": "We now remember projects too."}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json() == {"text": "We now remember projects too.", "version": "2"}

    client = sign_in(env["client"], ALICE)
    again = consent(client)
    assert again["needs_answer"] is True
    assert again["policy_version"] == "2"
    assert again["policy_text"] == "We now remember projects too."
    assert again["preferences"] is False  # the old answer no longer counts
    use_model(env["dsn"])
    ask(env["client"], ALICE, "Anything new?")
    assert gate[-1] is False  # until the person answers again

    stale = choose(sign_in(env["client"], ALICE), "1", preferences=True, work=True)
    assert stale.status_code == 409  # answered the old text
    assert choose(client, "2", preferences=True, work=True).status_code == 200
    assert consent(client)["needs_answer"] is False


# --- Consent API -------------------------------------------------------------------------------


def test_consent_is_audited_without_content(
    env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    client = sign_in(env["client"], ALICE)
    response = choose(client, "1", preferences=False, work=True)
    assert response.status_code == 200, response.text
    assert (response.json()["preferences"], response.json()["work_context"]) == (False, True)
    rows = query(env["dsn"], "SELECT details FROM audit_log WHERE action = 'consent.update'")
    assert json.loads(rows[0]["details"]) == {
        "preferences": False,
        "work_context": True,
        "policy_version": "1",
    }


def test_consent_needs_sign_in_and_rejects_unknown_fields(
    env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    client = env["client"]
    client.cookies.clear()
    assert client.get("/api/me/consent").status_code == 401
    client = sign_in(client, ALICE)
    bad = client.put(
        "/api/me/consent",
        json={"preferences": True, "work_context": True, "policy_version": "1", "personal": True},
    )
    assert bad.status_code == 422


def test_the_policy_text_is_admin_only_and_not_empty(
    env: dict[str, Any], admin: TestClient, people: dict[str, uuid.UUID]
) -> None:
    assert admin.put("/api/admin/settings/memory-policy", json={"text": "   "}).status_code == 400
    client = sign_in(env["client"], ALICE)
    assert client.get("/api/admin/settings/memory-policy").status_code == 403
    assert client.put("/api/admin/settings/memory-policy", json={"text": "x"}).status_code == 403


# --- Memories ----------------------------------------------------------------------------------


def test_a_person_lists_and_deletes_only_their_own_memories(
    env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    alice, bob = people[ALICE], people[BOB]
    first = add_memory(env, alice, "Prefers short answers.")
    add_memory(env, alice, "Works on the A-1042 assembly.")
    bobs = add_memory(env, bob, "Prefers German.")

    client = sign_in(env["client"], ALICE)
    listed = client.get("/api/me/memories").json()
    assert {m["text"] for m in listed} == {
        "Prefers short answers.",
        "Works on the A-1042 assembly.",
    }
    assert client.delete(f"/api/me/memories/{bobs}").status_code == 404  # not hers
    assert client.delete(f"/api/me/memories/{first}").status_code == 204
    assert client.delete(f"/api/me/memories/{first}").status_code == 404
    assert [m["text"] for m in client.get("/api/me/memories").json()] == [
        "Works on the A-1042 assembly."
    ]
    assert client.delete("/api/me/memories").json() == {"deleted": 1}
    assert client.get("/api/me/memories").json() == []

    bob_client = sign_in(env["client"], BOB)
    assert [m["text"] for m in bob_client.get("/api/me/memories").json()] == ["Prefers German."]
    audit = query(env["dsn"], "SELECT action, details FROM audit_log WHERE action LIKE 'memory.%'")
    assert "Prefers" not in str([dict(row) for row in audit])  # never the text


def test_row_level_security_shows_lumen_app_only_the_persons_memories(
    env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    alice, bob = people[ALICE], people[BOB]
    add_memory(env, alice, "A")
    add_memory(env, bob, "B")

    def as_person(user_id: uuid.UUID | None) -> Any:
        async def work(conn: asyncpg.Connection) -> list[uuid.UUID]:
            async with user_session(conn, ["everyone"], user_id) as session:
                rows = await session.fetch("SELECT user_id FROM memories")
                await session.execute("DELETE FROM memories")  # only her own rows go
            return [row["user_id"] for row in rows]

        return run_as_app(env["dsn"], work)

    assert as_person(None) == []  # no person set: nothing
    assert as_person(alice) == [alice]
    left = query(env["dsn"], "SELECT user_id FROM memories")
    assert [row["user_id"] for row in left] == [bob]


# --- Per conversation, export ------------------------------------------------------------------


def test_memory_can_be_switched_off_per_conversation(
    env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    client = sign_in(env["client"], ALICE)
    created = client.post("/api/conversations", json={}).json()
    assert created["remember"] is True
    changed = client.patch(f"/api/conversations/{created['id']}", json={"remember": False})
    assert changed.status_code == 200
    assert changed.json()["remember"] is False


def test_export_has_the_persons_data_only(
    env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    add_memory(env, people[ALICE], "Prefers short answers.")
    add_memory(env, people[BOB], "Prefers German.")
    use_model(env["dsn"])
    ask(env["client"], ALICE, "What is the travel policy?")
    client = sign_in(env["client"], ALICE)
    choose(client, "1", preferences=True, work=False)

    response = client.get("/api/me/export")
    assert response.status_code == 200, response.text
    assert "attachment" in response.headers["content-disposition"]
    data = response.json()
    assert data["user"]["email"] == ALICE
    assert data["memory_consent"] == {
        "policy_version": "1",
        "preferences": True,
        "work_context": False,
    }
    assert [m["text"] for m in data["memories"]] == ["Prefers short answers."]
    assert len(data["conversations"]) == 1
    texts = [m["text"] for m in data["conversations"][0]["messages"]]
    assert "What is the travel policy?" in texts
    assert "Prefers German." not in json.dumps(data)
    assert (
        query(env["dsn"], "SELECT count(*) AS n FROM audit_log WHERE action = 'me.export'")[0]["n"]
        == 1
    )
