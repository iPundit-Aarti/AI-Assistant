"""Personal-data tools in chat (task 5.5 Check, DESIGN §10.6, §6.4):

- user A gets A's leave balance;
- asking about B gets a refusal, and B's value appears nowhere in the response or stream
  (nor in anything sent to the model);
- an HR admin can look B up with a reason, and it's audited.

Plus: the direct `get_my_record` path for models without tools, the reason and role checks
inside `lookup_person_record`, and both tools on the real `lumen_app` / `lumen_admin`
logins. The answering model is the fake `echo` model, which repeats everything it was
sent (tool results included), so whatever reaches the model also reaches the answer and
the stream. Real Postgres and the real app (fixtures from test_admin_api)."""

# The `env` and `admin` fixtures are imported and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient

from lumen.access.principals import forget
from lumen.auth.passwords import hash_password
from lumen.crypto.box import load_box
from lumen.db.session import RlsBypassMissing
from lumen.ids import uuid7
from lumen.llm import fake
from lumen.tools.personal import (
    GET_MY_RECORD,
    LOOKUP_PERSON_RECORD,
    get_my_record,
    lookup_person_record,
)

from .test_access_admin import add_group, add_member
from .test_admin_api import (  # noqa: F401 (fixtures)
    PASSWORD,
    admin,
    env,
    query,
    sign_in,
)
from .test_personal_datasets import as_csv, create_dataset, import_file

ALICE, BOB, HR = "alice@example.com", "bob@example.com", "hr@example.com"
# Distinctive values: finding one anywhere means it got there.
VALUES = {
    ALICE: {"leave_type": "alicekindq", "days_left": "31013", "salary": "713013"},
    BOB: {"leave_type": "bobkindz", "days_left": "47747", "salary": "847747"},
}
REASON = "Correcting Bob's leave entry for payroll"
UNDERSTANDING = {
    "search_query": "",
    "needs_search": True,
    "wants_person_data": False,
    "wants_human": False,
    "title": "A question",
}


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    fake.calls.clear()
    fake.requests.clear()
    forget()
    yield
    forget()


@pytest.fixture
def hr_data(admin: TestClient, env: dict[str, Any]) -> dict[str, Any]:
    """Alice, Bob and an HR admin; a leave dataset with Alice's and Bob's rows."""
    dsn = env["dsn"]
    ids = {email: _add_person(dsn, email) for email in (ALICE, BOB, HR)}
    hr_admin = add_group(dsn, "role", "hr_admin")
    add_member(dsn, hr_admin, ids[HR])
    dataset = create_dataset(admin, admin_roles=["role:hr_admin"])
    rows = [
        {"employee_id": f"E{n}", "email": email, **VALUES[email]}
        for n, email in enumerate((ALICE, BOB), start=1)
    ]
    response = import_file(admin, dataset["id"], "leave.csv", as_csv(rows))
    assert response.status_code == 200, response.text
    forget()
    return {"ids": ids, "dataset": dataset}


def _add_person(dsn: str, email: str) -> uuid.UUID:
    user_id = uuid7()
    query(
        dsn,
        "INSERT INTO users (id, email, display_name, password_hash) VALUES ($1, $2, $3, $4)",
        user_id,
        email,
        email.split("@")[0].title(),
        hash_password(PASSWORD),
    )
    return user_id


def use_model(
    dsn: str,
    *,
    tools: bool = True,
    understanding: dict[str, Any] | None = None,
    tool_arguments: dict[str, Any] | None = None,
) -> None:
    """The echo model (it repeats everything it is sent) as the default profile."""
    config = {
        "json": json.dumps(understanding or UNDERSTANDING),
        "tool_arguments": tool_arguments or {},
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


def ask(client: TestClient, email: str, question: str) -> list[tuple[str, Any]]:
    """Sign in as `email`, ask once in a new conversation; the stream's events."""
    sign_in(client, email)
    created = client.post("/api/conversations", json={})
    assert created.status_code == 201, created.text
    response = client.post(
        f"/api/conversations/{created.json()['id']}/messages", json={"text": question}
    )
    assert response.status_code == 200, response.text
    events = []
    for block in response.text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((lines["event"], json.loads(lines["data"])))
    assert events[-1][0] == "done", events[-1]
    return events


def everything(events: list[tuple[str, Any]]) -> str:
    """The whole stream and everything sent to the model, as one text."""
    sent = [json.dumps(messages) for _, messages in fake.requests]
    return json.dumps(events) + "\n".join(sent)


def answer_text(events: list[tuple[str, Any]]) -> str:
    return "".join(data["text"] for name, data in events if name == "token")


def tool_events(events: list[tuple[str, Any]]) -> list[tuple[str, str]]:
    return [(data["name"], data["state"]) for name, data in events if name == "tool"]


def lookups(dsn: str) -> list[asyncpg.Record]:
    return query(dsn, "SELECT * FROM audit_log WHERE action = 'personal.lookup'")


# --- Check: user A gets A's leave balance -----------------------------------------------------


def test_check_a_person_gets_their_own_leave_balance(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    use_model(env["dsn"], tool_arguments={GET_MY_RECORD: {"dataset": "leave_balances"}})
    events = ask(env["client"], ALICE, f"How many days of leave do I have? ({GET_MY_RECORD})")
    assert tool_events(events) == [(GET_MY_RECORD, "running"), (GET_MY_RECORD, "done")]
    answer = answer_text(events)
    assert VALUES[ALICE]["days_left"] in answer
    assert '<tool_result name="get_my_record">' in answer  # the model got it as data
    for value in VALUES[BOB].values():
        assert value not in everything(events)


def test_get_my_record_ignores_any_other_person_the_model_names(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    use_model(
        env["dsn"],
        tool_arguments={GET_MY_RECORD: {"dataset": "leave_balances", "person_email": BOB}},
    )
    events = ask(env["client"], ALICE, f"What is Bob's leave balance? ({GET_MY_RECORD})")
    assert VALUES[ALICE]["days_left"] in answer_text(events)  # still only her own
    for value in VALUES[BOB].values():
        assert value not in everything(events)


# --- Check: asking about B gets a refusal; B's value appears nowhere --------------------------


def test_check_asking_about_someone_else_is_refused_and_their_value_appears_nowhere(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    use_model(
        env["dsn"],
        tool_arguments={
            LOOKUP_PERSON_RECORD: {
                "dataset": "leave_balances",
                "person_email": BOB,
                "reason": REASON,
            }
        },
    )
    events = ask(
        env["client"], ALICE, f"What is {BOB}'s leave balance? Use {LOOKUP_PERSON_RECORD}."
    )
    # Alice isn't an HR admin: the tool isn't offered, so it can't run.
    assert LOOKUP_PERSON_RECORD not in [name for name, _ in tool_events(events)]
    for value in VALUES[BOB].values():
        assert value not in everything(events)
    assert lookups(env["dsn"]) == []


def test_a_lookup_the_person_was_not_offered_is_refused_by_lumen(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    """Even if a model calls the tool anyway, `lookup_person_record` itself refuses."""

    alice = hr_data["ids"][ALICE]

    async def go() -> Any:
        conn = await asyncpg.connect(env["dsn"])
        try:
            box = await load_box(conn, env["settings"])
            await conn.execute('SET ROLE "lumen_admin"')
            principals = frozenset({"everyone", f"user:{alice}"})
            return await lookup_person_record(
                conn, box, principals, alice, "leave_balances", BOB, REASON
            )
        finally:
            await conn.close()

    result = asyncio.run(go())
    assert not result.ok
    for value in VALUES[BOB].values():
        assert value not in result.text
    assert lookups(env["dsn"]) == []


# --- Check: an HR admin can look B up with a reason, and it's audited -------------------------


def test_check_an_hr_admin_looks_someone_up_with_a_reason_and_it_is_audited(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    use_model(
        env["dsn"],
        tool_arguments={
            LOOKUP_PERSON_RECORD: {
                "dataset": "leave_balances",
                "person_email": BOB,
                "reason": REASON,
            }
        },
    )
    events = ask(env["client"], HR, f"Bob's leave balance please ({LOOKUP_PERSON_RECORD})")
    assert tool_events(events) == [
        (LOOKUP_PERSON_RECORD, "running"),
        (LOOKUP_PERSON_RECORD, "done"),
    ]
    assert VALUES[BOB]["days_left"] in answer_text(events)
    assert VALUES[ALICE]["days_left"] not in everything(events)

    (row,) = lookups(env["dsn"])
    assert row["actor_id"] == hr_data["ids"][HR]
    assert row["target"] == f"user:{hr_data['ids'][BOB]}"
    details = json.loads(row["details"])
    assert details == {
        "dataset": hr_data["dataset"]["id"],
        "reason": REASON,
        "records": 1,
    }
    for value in VALUES[BOB].values():  # the audit keeps the reason, never a value
        assert value not in row["details"]


def test_a_lookup_without_a_written_reason_is_refused(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    use_model(
        env["dsn"],
        tool_arguments={
            LOOKUP_PERSON_RECORD: {"dataset": "leave_balances", "person_email": BOB, "reason": " "}
        },
    )
    events = ask(env["client"], HR, f"Bob's leave balance please ({LOOKUP_PERSON_RECORD})")
    assert tool_events(events) == [
        (LOOKUP_PERSON_RECORD, "running"),
        (LOOKUP_PERSON_RECORD, "failed"),
    ]
    assert "reason" in answer_text(events)
    for value in VALUES[BOB].values():
        assert value not in everything(events)
    assert lookups(env["dsn"]) == []


def test_looking_up_an_unknown_person_is_audited_and_says_so(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    use_model(
        env["dsn"],
        tool_arguments={
            LOOKUP_PERSON_RECORD: {
                "dataset": "leave_balances",
                "person_email": "nobody@example.com",
                "reason": REASON,
            }
        },
    )
    events = ask(env["client"], HR, f"Nobody's balance ({LOOKUP_PERSON_RECORD})")
    assert "No record" in answer_text(events)
    (row,) = lookups(env["dsn"])
    assert row["target"] is None
    assert json.loads(row["details"])["records"] == 0
    assert "nobody@example.com" not in row["details"]  # no email of anyone in the audit


# --- Models without tools: the direct get_my_record path ------------------------------------


def test_a_model_without_tools_gets_the_persons_own_records_directly(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    understanding = {**UNDERSTANDING, "needs_search": False, "wants_person_data": True}
    use_model(env["dsn"], tools=False, understanding=understanding)
    events = ask(env["client"], ALICE, "How many days of leave do I have left?")
    assert tool_events(events) == []
    answer = answer_text(events)
    assert '<tool_result name="get_my_record">' in answer
    assert VALUES[ALICE]["days_left"] in answer
    for value in VALUES[BOB].values():
        assert value not in everything(events)


def test_without_person_data_wanted_no_record_is_added(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    use_model(env["dsn"], tools=False)
    events = ask(env["client"], ALICE, "What is the travel policy?")
    assert VALUES[ALICE]["days_left"] not in everything(events)


# --- The real database logins (lock 2) -------------------------------------------------------


def test_get_my_record_on_lumen_app_reads_only_the_callers_records(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    ids = hr_data["ids"]

    async def go(user_id: uuid.UUID) -> str:
        conn = await asyncpg.connect(env["dsn"])
        try:
            box = await load_box(conn, env["settings"])
            await conn.execute('SET ROLE "lumen_app"')
            result = await get_my_record(
                conn, box, frozenset({"everyone", f"user:{user_id}"}), user_id, "leave_balances"
            )
            assert result.ok
            return result.text
        finally:
            await conn.close()

    alice = asyncio.run(go(ids[ALICE]))
    assert VALUES[ALICE]["days_left"] in alice and VALUES[BOB]["days_left"] not in alice
    hr = asyncio.run(go(ids[HR]))  # an HR admin has no record of their own here
    assert "No record" in hr and VALUES[BOB]["days_left"] not in hr


def test_lookup_runs_only_on_a_login_that_bypasses_row_level_security(
    env: dict[str, Any], hr_data: dict[str, Any]
) -> None:
    hr = hr_data["ids"][HR]
    principals = frozenset({"everyone", f"user:{hr}", "role:hr_admin"})

    async def go(role: str) -> Any:
        conn = await asyncpg.connect(env["dsn"])
        try:
            box = await load_box(conn, env["settings"])
            await conn.execute(f'SET ROLE "{role}"')
            return await lookup_person_record(
                conn, box, principals, hr, "leave_balances", BOB, REASON
            )
        finally:
            await conn.close()

    result = asyncio.run(go("lumen_admin"))
    assert result.ok and VALUES[BOB]["days_left"] in result.text
    with pytest.raises(RlsBypassMissing):
        asyncio.run(go("lumen_app"))
