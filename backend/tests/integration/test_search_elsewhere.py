"""Search a website too, in the chat (pilot, 2026-12-24): the card comes only AFTER the
answer has ended, prominent when nothing confident was found and compact otherwise; never
for personal questions, without usable sources, outside every source's audience, or
after two dismissals. Real Postgres, the fake model."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator, Sequence
from typing import Any

import asyncpg
import pytest

from lumen.chat.store import create_conversation
from lumen.chat.stream import event_for
from lumen.chat.turn import AnswerDone, SearchElsewhere, TurnContext, run_turn
from lumen.searchlinks.offers import OFFERS

from ..unit.test_search_links import settings
from .test_chat_turn import add_user, context
from .test_search import add_document

# The `db` fixture and the autouse `clean_state` (fake model calls, principal cache).
pytest_plugins = ("tests.integration.test_chat_turn",)

NO_ANSWER = "I don't have information about 2d symbols in the sources."
QUESTION = "give 2d symbols info"
PERSONAL_JSON = json.dumps(
    {
        "search_query": "my leave balance",
        "needs_search": True,
        "wants_person_data": True,
        "wants_human": False,
    }
)
LEAVE = [("Leave policy", "Employees get 20 days of annual leave.", ["everyone"])]


@pytest.fixture(autouse=True)
def _no_open_cards() -> Iterator[None]:
    OFFERS.clear()
    yield
    OFFERS.clear()


async def _turn(
    db: str,
    ctx: TurnContext,
    question: str,
    sources: list[tuple[str, list[str]]],
    documents: Sequence[tuple[str, str, list[str]]] = (),
    offers_off: bool = False,
) -> list[Any]:
    conn = await asyncpg.connect(db)
    try:
        for name, access in sources:
            await conn.execute(
                "INSERT INTO connectors (id, type, name, config, default_access) "
                "VALUES ($1, 'search_link', $2, $3::jsonb, $4)",
                uuid.uuid4(),
                name,
                json.dumps(settings(description=f"{name} documentation")),
                access,
            )
        for title, text, access in documents:
            await add_document(conn, title, [text], access)
        user_id = await add_user(conn)
        conversation_id = await create_conversation(conn, user_id, channel="app")
        if offers_off:
            await conn.execute(
                "UPDATE conversations SET search_offers_off = true WHERE id = $1", conversation_id
            )
        return [e async for e in run_turn(conn, ctx, conversation_id, user_id, question)]
    finally:
        await conn.close()


def _offers(events: list[Any]) -> list[SearchElsewhere]:
    return [e for e in events if isinstance(e, SearchElsewhere)]


def test_prominent_card_after_a_not_found_answer(db: str) -> None:
    events = asyncio.run(_turn(db, context(NO_ANSWER), QUESTION, [("Manuals", ["everyone"])]))

    (offer,) = _offers(events)
    assert events[-1] is offer  # only after the answer has finished
    assert isinstance(events[-2], AnswerDone) and events[-2].low_confidence
    assert offer.prominent is True
    assert offer.query == "2d symbols"
    assert [s["name"] for s in offer.sources] == ["Manuals"]
    (frame,) = event_for(offer)
    assert frame.startswith("event: search_elsewhere")
    assert OFFERS.get(offer.offer_id, uuid.uuid4(), uuid.uuid4()) is None


def test_compact_card_after_a_confident_answer(db: str) -> None:
    ctx = context("You get 20 days of leave [1].")
    events = asyncio.run(
        _turn(db, ctx, "How many days of annual leave?", [("Manuals", ["everyone"])], LEAVE)
    )
    assert not events[-2].low_confidence
    (offer,) = _offers(events)
    assert offer.prominent is False


def test_sources_ordered_by_description_match(db: str) -> None:
    sources = [("Travel rules", ["everyone"]), ("Symbols library", ["everyone"])]
    (offer,) = _offers(asyncio.run(_turn(db, context(NO_ANSWER), QUESTION, sources)))
    assert [s["name"] for s in offer.sources] == ["Symbols library", "Travel rules"]


@pytest.mark.parametrize(
    ("question", "understanding", "sources", "off"),
    [
        ("What is my leave balance?", PERSONAL_JSON, [("Manuals", ["everyone"])], False),
        ("what is my salary", None, [("Manuals", ["everyone"])], False),
        (QUESTION, None, [], False),
        (QUESTION, None, [("Finance", ["role:finance"])], False),
        (QUESTION, None, [("Manuals", ["everyone"])], True),
    ],
    ids=["personal", "salary", "no-sources", "outside-audience", "two-dismissals"],
)
def test_no_card(
    db: str, question: str, understanding: str | None, sources: Any, off: bool
) -> None:
    ctx = context(NO_ANSWER, understanding) if understanding else context(NO_ANSWER)
    events = asyncio.run(_turn(db, ctx, question, sources, offers_off=off))
    assert events and not _offers(events)
