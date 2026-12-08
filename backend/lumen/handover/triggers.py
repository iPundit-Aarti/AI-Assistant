"""When to offer a person (task 10.2, DESIGN §15.2, assumption A10).

Each trigger fires within the current stretch with the assistant, when:
- `user_request`: the person asks ("Talk to a person", `request_human`, or the helper
  model saw they want a person). Always on.
- `thumbs_down`: `handover.thumbs_down_count` answers got a thumbs-down.
- `low_confidence`: the last `handover.low_confidence_count` answers were all low
  confidence.
- `time_limit`: `handover.time_limit_minutes` have passed, there's no thumbs-up and the
  person is still asking.

A setting of 0 switches its trigger off. The "current stretch with the assistant" starts
when the conversation starts or last came back to the assistant (`returned_to_bot`,
`no_agent`), so the counts start again after a person hands it back. Each reason is
offered at most once per stretch; when several fire at once, the first in the list wins.

When a trigger fires, the assistant **offers** a person (`offered`; the chat shows a
button). With `handover.auto` on it asks for one straight away instead
(`bot → waiting_for_agent`). A person asking explicitly (the button, the API, the
`request_human` tool) always asks straight away.

Task 10.4: a person can only be asked for when someone can join (`desk.nobody_available`:
inside business hours and an agent is Available). Otherwise asking raises
`NobodyAvailable` (the chat offers the "leave a message" form instead), and an automatic
rule only offers a person.

`decide` is pure (the clock is a parameter, so tests use a fake one); the other functions
read the facts from the database and act on the result.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import asyncpg

from lumen import audit
from lumen.chat.answer import LOW_CONFIDENCE as LOW_SCORE
from lumen.chat.widget_settings import load_widget_chat
from lumen.config import HandoverSettings
from lumen.handover.desk import nobody_available
from lumen.handover.states import (
    BOT,
    LOW_CONFIDENCE,
    REASONS,
    THUMBS_DOWN,
    TIME_LIMIT,
    USER_REQUEST,
    WAITING,
    HandoverConversationNotFound,
    HandoverUnavailable,
    NobodyAvailable,
    StateChange,
    change_state,
    check_transition,
    record_offer,
)

BACK_TO_BOT = ("returned_to_bot", "no_agent")


@dataclass(frozen=True)
class Facts:
    """What the triggers look at, for the current stretch with the assistant."""

    state: str
    stretch_started_at: datetime
    thumbs_up: bool  # any answer got a thumbs-up
    thumbs_down: int  # answers with a thumbs-down
    confidences: tuple[float | None, ...]  # the answers' confidence, newest first
    offered: frozenset[str]  # reasons already offered


@dataclass(frozen=True)
class Outcome:
    """What a trigger did: offered a person, or (`started`) asked for one."""

    reason: str
    started: bool


def decide(
    facts: Facts,
    settings: HandoverSettings,
    now: datetime,
    *,
    wants_human: bool = False,
    only: frozenset[str] | None = None,
) -> str | None:
    """The reason to offer a person now, or None. `only` limits which triggers count
    (after a thumbs-down, only `thumbs_down`)."""
    if facts.state != BOT:
        return None
    fired = {
        USER_REQUEST: wants_human,
        THUMBS_DOWN: 0 < settings.thumbs_down_count <= facts.thumbs_down,
        LOW_CONFIDENCE: _low_in_a_row(facts.confidences, settings.low_confidence_count),
        TIME_LIMIT: settings.time_limit_minutes > 0
        and not facts.thumbs_up
        and now - facts.stretch_started_at >= timedelta(minutes=settings.time_limit_minutes),
    }
    for reason in REASONS:
        if fired[reason] and reason not in facts.offered and (only is None or reason in only):
            return reason
    return None


def _low_in_a_row(confidences: tuple[float | None, ...], count: int) -> bool:
    if count <= 0 or len(confidences) < count:
        return False
    return all(score is not None and score < LOW_SCORE for score in confidences[:count])


async def available(
    conn: asyncpg.Connection, settings: HandoverSettings, conversation_id: uuid.UUID
) -> bool:
    """True if a person may be offered in this conversation: handover is on in the
    settings and, in a widget, the widget's switch is on (task 7.3)."""
    if not settings.enabled:
        return False
    widget_id = await conn.fetchval(
        "SELECT widget_id FROM conversations WHERE id = $1", conversation_id
    )
    if widget_id is None:
        return True
    widget = await load_widget_chat(conn, widget_id)
    return widget is None or widget.handover_enabled


async def load_facts(conn: asyncpg.Connection, conversation_id: uuid.UUID) -> Facts:
    """The facts for `decide`, read from the conversation, its answers and its handover
    events."""
    row = await conn.fetchrow(
        """
        SELECT c.state,
               greatest(c.started_at,
                        coalesce((SELECT max(e.created_at) FROM handover_events e
                                  WHERE e.conversation_id = c.id
                                    AND e.event = ANY($2::text[])), c.started_at)) AS since
        FROM conversations c WHERE c.id = $1
        """,
        conversation_id,
        list(BACK_TO_BOT),
    )
    if row is None:
        raise HandoverConversationNotFound("Conversation not found.")
    since = row["since"]
    answers = await conn.fetch(
        "SELECT confidence, feedback FROM messages "
        "WHERE conversation_id = $1 AND role = 'assistant' AND created_at >= $2 "
        "ORDER BY created_at DESC, id DESC",
        conversation_id,
        since,
    )
    offered = await conn.fetch(
        "SELECT DISTINCT reason FROM handover_events "
        "WHERE conversation_id = $1 AND event = 'offered' AND created_at >= $2 "
        "AND reason IS NOT NULL",
        conversation_id,
        since,
    )
    return Facts(
        state=row["state"],
        stretch_started_at=since,
        thumbs_up=any(a["feedback"] == 1 for a in answers),
        thumbs_down=sum(1 for a in answers if a["feedback"] == -1),
        confidences=tuple(a["confidence"] for a in answers),
        offered=frozenset(r["reason"] for r in offered),
    )


async def act(
    conn: asyncpg.Connection,
    settings: HandoverSettings,
    conversation_id: uuid.UUID,
    reason: str,
) -> Outcome:
    """Offer a person for `reason`, or with `handover.auto` ask for one straight away (only
    when someone can join; otherwise it is offered, and accepting shows the form)."""
    if settings.auto and await nobody_available(conn, settings, datetime.now(UTC)) is None:
        await change_state(conn, conversation_id, WAITING, event="requested", reason=reason)
        return Outcome(reason, started=True)
    await record_offer(conn, conversation_id, reason)
    return Outcome(reason, started=False)


async def after_answer(
    conn: asyncpg.Connection,
    settings: HandoverSettings,
    conversation_id: uuid.UUID,
    *,
    wants_human: bool = False,
    now: datetime | None = None,
) -> Outcome | None:
    """§10.1 step 10: check every trigger after an answer was saved."""
    if not await available(conn, settings, conversation_id):
        return None
    facts = await load_facts(conn, conversation_id)
    reason = decide(facts, settings, now or datetime.now(UTC), wants_human=wants_human)
    return await act(conn, settings, conversation_id, reason) if reason else None


async def after_feedback(
    conn: asyncpg.Connection,
    settings: HandoverSettings,
    conversation_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> Outcome | None:
    """After a thumbs-down: check the thumbs-down trigger."""
    if not await available(conn, settings, conversation_id):
        return None
    facts = await load_facts(conn, conversation_id)
    reason = decide(facts, settings, now or datetime.now(UTC), only=frozenset({THUMBS_DOWN}))
    return await act(conn, settings, conversation_id, reason) if reason else None


async def request(
    conn: asyncpg.Connection,
    settings: HandoverSettings,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> StateChange:
    """The person asks for a person (the button, an accepted offer, `request_human`):
    `bot → waiting_for_agent`. HandoverUnavailable when handover is off here;
    InvalidTransition when the conversation isn't with the assistant; NobodyAvailable
    (recorded in the audit log) outside business hours or with no agent Available."""
    if not await available(conn, settings, conversation_id):
        raise HandoverUnavailable("Talking to a person isn't available here.")
    state = await conn.fetchval("SELECT state FROM conversations WHERE id = $1", conversation_id)
    if state is None:
        raise HandoverConversationNotFound("Conversation not found.")
    check_transition(state, WAITING, "requested", USER_REQUEST)
    why = await nobody_available(conn, settings, now or datetime.now(UTC))
    if why is not None:
        await audit.write(
            conn,
            user_id,
            "handover.nobody_available",
            target=f"conversation:{conversation_id}",
            details={"reason": why},
        )
        raise NobodyAvailable(why)
    return await change_state(
        conn, conversation_id, WAITING, event="requested", reason=USER_REQUEST, actor_id=user_id
    )


async def cancel(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> StateChange:
    """The person stops waiting for a person: `waiting_for_agent → bot`."""
    return await change_state(conn, conversation_id, BOT, event="returned_to_bot", actor_id=user_id)
