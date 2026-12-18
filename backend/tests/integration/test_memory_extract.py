"""Creating and using memories (task 9.2 Check, DESIGN §14.2, §14.3):

- a preference from conversation 1 is applied in conversation 2;
- a memory from a restricted document stops being used when the user loses that role.

Plus: the job is queued 10 minutes after the last message (a later message moves it), the
gate is checked again when it runs, and the filters: categories without consent, personal
data, near-duplicates (update instead of add), ids that aren't the person's; expiry.
The access leak cases are in `tests/access_leak/test_memory_leaks.py`.
"""

# The `db` and `clean_state` fixtures are imported and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import asyncpg

from lumen.access.principals import forget
from lumen.chat.store import create_conversation
from lumen.chat.turn import TurnContext, run_turn
from lumen.ids import uuid7
from lumen.llm import fake
from lumen.memory.expiry import delete_expired
from lumen.memory.extract import Extractor, Outcome, extract

from .test_chat_turn import (  # noqa: F401 (fixtures)
    SETTINGS,
    add_user,
    clean_state,
    context,
    db,
)
from .test_search import add_document

PREFERENCE = "Likes short answers with bullet points."
WORK = "Works on the yearly budget plan."


def model_json(*operations: dict[str, Any], search: bool = False) -> str:
    """One JSON answer for every helper call: the question understanding and the memory
    operations (each schema ignores the other's keys)."""
    return json.dumps(
        {
            "search_query": "annual leave days" if search else "",
            "needs_search": search,
            "wants_person_data": False,
            "wants_human": False,
            "operations": list(operations),
        }
    )


def add(category: str, text: str) -> dict[str, Any]:
    return {"op": "add", "category": category, "text": text, "from_messages": []}


def with_model(ctx: TurnContext, answer: str) -> TurnContext:
    """The same keys and models, with a fake helper model that answers `answer`."""
    return replace(ctx, gateway=context("Sure.", answer).gateway)


def extractor(ctx: TurnContext) -> Extractor:
    return Extractor(SETTINGS, ctx.box, ctx.gateway, ctx.profile, ctx.embedder)


def run(db_url: str, steps: Callable[[asyncpg.Connection], Awaitable[None]]) -> None:
    async def go() -> None:
        conn = await asyncpg.connect(db_url)
        try:
            await steps(conn)
        finally:
            await conn.close()

    asyncio.run(go())


async def consent(
    conn: asyncpg.Connection, user_id: uuid.UUID, *, preferences: bool, work: bool
) -> None:
    """The person's answer to the consent card for the default policy (version "1")."""
    for category, granted in (("preferences", preferences), ("work_context", work)):
        await conn.execute(
            "INSERT INTO consents (user_id, category, granted, policy_version) "
            "VALUES ($1, $2, $3, '1') ON CONFLICT (user_id, category) "
            "DO UPDATE SET granted = EXCLUDED.granted",
            user_id,
            category,
            granted,
        )


async def chat(
    conn: asyncpg.Connection,
    ctx: TurnContext,
    user_id: uuid.UUID,
    question: str,
    conversation_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Ask once (in a new conversation unless one is given); return the conversation."""
    if conversation_id is None:
        conversation_id = await create_conversation(conn, user_id, channel="app")
    async for _ in run_turn(conn, ctx, conversation_id, user_id, question):
        pass
    return conversation_id


def last_system_prompt() -> str:
    """The system message of the last call to the answering model."""
    chat_calls = [messages for model, messages in fake.requests if "chat" in model]
    content: str = chat_calls[-1][0]["content"]
    return content


async def add_role(conn: asyncpg.Connection, user_id: uuid.UUID, key: str) -> uuid.UUID:
    group_id = uuid7()
    await conn.execute(
        "INSERT INTO groups (id, kind, key, display_name, managed_by) "
        "VALUES ($1, 'role', $2, $2, 'lumen')",
        group_id,
        key,
    )
    await conn.execute(
        "INSERT INTO group_members (group_id, user_id) VALUES ($1, $2)", group_id, user_id
    )
    forget(user_id)
    return group_id


async def memories(conn: asyncpg.Connection, user_id: uuid.UUID) -> list[asyncpg.Record]:
    rows: list[asyncpg.Record] = await conn.fetch(
        "SELECT * FROM memories WHERE user_id = $1 ORDER BY created_at", user_id
    )
    return rows


# --- Check: a preference from conversation 1 is applied in conversation 2 ----------------------


def test_check_a_preference_from_one_conversation_is_used_in_the_next(db: str) -> None:
    ctx = context("Sure.", model_json(add("preferences", PREFERENCE)))

    async def steps(conn: asyncpg.Connection) -> None:
        user_id = await add_user(conn)
        await consent(conn, user_id, preferences=True, work=False)
        first = await chat(conn, ctx, user_id, "Please keep answers short, with bullets.")

        # Queued for 10 minutes after the last message; a later message moves it.
        job = await conn.fetchrow(
            "SELECT payload, run_after > now() + interval '9 minutes' AS later "
            "FROM jobs WHERE kind = 'extract_memories'"
        )
        assert job is not None and job["later"]
        assert json.loads(job["payload"]) == {"conversation_id": str(first)}
        await chat(conn, ctx, user_id, "Thanks.", first)
        assert await conn.fetchval("SELECT count(*) FROM jobs WHERE kind = 'extract_memories'") == 1

        outcome = await extract(conn, extractor(ctx), first)
        assert outcome == Outcome(added=1)
        (saved,) = await memories(conn, user_id)
        assert saved["category"] == "preferences"
        assert saved["needs_access"] is None  # no documents were cited
        assert PREFERENCE.encode() not in saved["content_enc"]  # encrypted
        audit = await conn.fetchrow("SELECT * FROM audit_log WHERE action = 'memory.extract'")
        assert PREFERENCE not in json.dumps(json.loads(audit["details"]))

        fake.requests.clear()
        second = await chat(conn, ctx, user_id, "What should I pack for a trip?")
        assert second != first
        prompt = last_system_prompt()
        assert f"<user_memory>\n- {PREFERENCE}\n</user_memory>" in prompt
        assert "the user's current message wins" in prompt
        trace = await conn.fetchval(
            "SELECT memory_ids FROM answer_traces ORDER BY created_at DESC LIMIT 1"
        )
        assert trace == [saved["id"]]
        used = await conn.fetchrow("SELECT last_used_at FROM memories WHERE id = $1", saved["id"])
        assert used["last_used_at"] is not None

    run(db, steps)


# --- Check: a memory from a restricted document stops when the role is lost --------------------


def test_check_a_memory_from_a_restricted_document_stops_when_the_role_is_lost(db: str) -> None:
    ctx = context(
        "The finance team plans the budget in Budgie [1].",
        model_json(add("work_context", WORK), search=True),
    )

    async def steps(conn: asyncpg.Connection) -> None:
        user_id = await add_user(conn)
        await consent(conn, user_id, preferences=False, work=True)
        role = await add_role(conn, user_id, "finance")
        await add_document(
            conn,
            "Budget 2027",
            ["annual leave days and the budget plan in Budgie"],
            ["role:finance"],
        )
        first = await chat(conn, ctx, user_id, "How do we plan the budget?")
        outcome = await extract(conn, extractor(ctx), first)
        assert outcome.added == 1
        (saved,) = await memories(conn, user_id)
        assert saved["needs_access"] == ["role:finance"]

        await chat(conn, ctx, user_id, "Anything else?")
        assert WORK in last_system_prompt()  # still holds the role

        await conn.execute("DELETE FROM group_members WHERE group_id = $1", role)
        forget(user_id)
        await chat(conn, ctx, user_id, "Anything else?")
        assert WORK not in last_system_prompt()
        assert "<user_memory>" not in last_system_prompt()

    run(db, steps)


# --- The gate and the filters ------------------------------------------------------------------


def test_nothing_is_made_without_consent_or_with_memory_off(db: str) -> None:
    ctx = context("Sure.", model_json(add("preferences", PREFERENCE)))

    async def steps(conn: asyncpg.Connection) -> None:
        user_id = await add_user(conn)
        await consent(conn, user_id, preferences=True, work=False)
        conversation = await chat(conn, ctx, user_id, "Short answers please.")
        await consent(conn, user_id, preferences=False, work=False)  # withdrawn since
        fake.calls.clear()
        assert await extract(conn, extractor(ctx), conversation) == Outcome()
        assert not fake.calls  # the model wasn't asked

        await consent(conn, user_id, preferences=True, work=False)
        await conn.execute("UPDATE conversations SET remember = false WHERE id = $1", conversation)
        assert await extract(conn, extractor(ctx), conversation) == Outcome()
        assert await memories(conn, user_id) == []

    run(db, steps)


def test_operations_are_filtered(db: str) -> None:
    async def steps(conn: asyncpg.Connection) -> None:
        user_id = await add_user(conn)
        other = await add_user(conn)
        await consent(conn, user_id, preferences=True, work=False)
        ctx = context("Sure.", model_json(add("preferences", PREFERENCE)))
        conversation = await chat(conn, ctx, user_id, "Short answers please.")
        await extract(conn, extractor(ctx), conversation)
        (mine,) = await memories(conn, user_id)

        await consent(conn, other, preferences=True, work=False)
        other_ctx = with_model(ctx, model_json(add("preferences", "Likes tables.")))
        others = await chat(conn, other_ctx, other, "Tables please.")
        await extract(conn, extractor(other_ctx), others)
        (theirs,) = await memories(conn, other)

        operations = [
            add("work_context", WORK),  # no consent for this category
            add("personal", "Anything."),  # not a category
            add("preferences", "Send answers to jane.doe@example.com by email."),  # personal data
            add("preferences", PREFERENCE),  # the same as an existing one: update it
            {"op": "update", "id": str(theirs["id"]), "category": "preferences", "text": "Mine"},
            {"op": "delete", "id": str(theirs["id"])},  # not hers
            {"op": "update", "id": str(uuid.uuid4()), "category": "preferences", "text": "X"},
            {"op": "rename", "category": "preferences", "text": "Y"},
        ]
        ctx = with_model(ctx, model_json(*operations))
        outcome = await extract(conn, extractor(ctx), conversation)
        assert outcome == Outcome(updated=1, dropped=7)
        assert [row["id"] for row in await memories(conn, user_id)] == [mine["id"]]
        assert [row["id"] for row in await memories(conn, other)] == [theirs["id"]]
        theirs_now = await conn.fetchrow(
            "SELECT content_enc FROM memories WHERE id = $1", theirs["id"]
        )
        assert theirs_now["content_enc"] == theirs["content_enc"]

        delete = {"op": "delete", "id": str(mine["id"])}
        ctx = with_model(ctx, model_json(delete))
        assert (await extract(conn, extractor(ctx), conversation)).deleted == 1
        assert await memories(conn, user_id) == []

    run(db, steps)


def test_expired_memories_are_deleted(db: str) -> None:
    ctx = context("Sure.", model_json(add("preferences", PREFERENCE)))

    async def steps(conn: asyncpg.Connection) -> None:
        user_id = await add_user(conn)
        await consent(conn, user_id, preferences=True, work=False)
        conversation = await chat(conn, ctx, user_id, "Short answers please.")
        await extract(conn, extractor(ctx), conversation)
        (saved,) = await memories(conn, user_id)
        months = await conn.fetchval(
            "SELECT expires_at > now() + interval '11 months' FROM memories WHERE id = $1",
            saved["id"],
        )
        assert months  # memory.expire_months = 12
        assert await delete_expired(conn) == 0

        await conn.execute("UPDATE memories SET expires_at = now() - interval '1 day'")
        fake.requests.clear()
        await chat(conn, ctx, user_id, "Hello")
        assert PREFERENCE not in last_system_prompt()  # expired: never used
        assert await delete_expired(conn) == 1
        assert await memories(conn, user_id) == []

    run(db, steps)
