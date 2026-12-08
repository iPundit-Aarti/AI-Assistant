"""Handover states (task 10.2, DESIGN §15.1).

```
          offer accepted / user asks / auto rule
  bot ─────────────────────────────▶ waiting_for_agent ── agent accepts ──▶ with_agent
   ▲                                     │                                     │
   │◀──── user cancels / no agent ───────┘                                     │
   │◀──────────────────────── agent clicks "Return to assistant" ──────────────┘
   └──────────────▶ closed ◀── agent or user closes
```

`check_transition` says whether a change is allowed (pure, for tests); `change_state`
makes it in the database: it locks the conversation row, checks the change, updates
`conversations.state` (and `agent_id`), adds a `handover_events` row, writes the audit log
and tells every API process (`conversation.state`, plus `queue.changed` when the agent
queue changes). `record_offer` notes that a person was offered (the state stays `bot`).
Nothing here holds message text (AGENTS §2 rule 6).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

import asyncpg

from lumen import audit
from lumen.errors import LumenError
from lumen.handover.events import CONVERSATION_STATE, QUEUE_CHANGED, publish

BOT = "bot"
WAITING = "waiting_for_agent"
WITH_AGENT = "with_agent"
CLOSED = "closed"
STATES = (BOT, WAITING, WITH_AGENT, CLOSED)

# Trigger reasons (§15.2), in the order they are offered when several fire at once.
USER_REQUEST = "user_request"
THUMBS_DOWN = "thumbs_down"
LOW_CONFIDENCE = "low_confidence"
TIME_LIMIT = "time_limit"
REASONS = (USER_REQUEST, THUMBS_DOWN, LOW_CONFIDENCE, TIME_LIMIT)

# (from, to) → the handover events that may record it.
TRANSITIONS: dict[tuple[str, str], frozenset[str]] = {
    (BOT, WAITING): frozenset({"requested"}),  # offer accepted, user asks, auto rule
    (WAITING, WITH_AGENT): frozenset({"accepted"}),  # an agent picks it (task 10.3)
    (WAITING, BOT): frozenset({"returned_to_bot", "no_agent"}),  # user cancels / no agent
    (WITH_AGENT, BOT): frozenset({"returned_to_bot"}),  # "Return to assistant"
    (BOT, CLOSED): frozenset({"closed"}),
    (WAITING, CLOSED): frozenset({"closed"}),
    (WITH_AGENT, CLOSED): frozenset({"closed"}),
}


class InvalidTransition(LumenError):
    """The conversation can't change to that state from the one it is in."""

    code = "invalid_transition"
    status = 409


class HandoverUnavailable(LumenError):
    """Handover is switched off (in the settings, or for this widget)."""

    code = "handover_unavailable"
    status = 409


class NobodyAvailable(LumenError):
    """Nobody can join now (task 10.4, §15.3): outside business hours, or no agent is
    Available. The person stays with the assistant and may leave a message instead."""

    code = "nobody_available"
    status = 409

    def __init__(self, reason: Literal["outside_hours", "no_agent"]) -> None:
        super().__init__("No one from support is available right now.")
        self.reason = reason


class HandoverConversationNotFound(LumenError):
    """No such conversation."""

    code = "not_found"
    status = 404


@dataclass(frozen=True)
class StateChange:
    """A change that was made."""

    conversation_id: uuid.UUID
    old: str
    new: str
    event: str
    reason: str | None


def check_transition(old: str, new: str, event: str, reason: str | None = None) -> None:
    """Raise InvalidTransition unless `old → new`, recorded as `event`, is allowed."""
    if old not in STATES or new not in STATES:
        raise InvalidTransition(f"Unknown conversation state: {old} → {new}.")
    allowed = TRANSITIONS.get((old, new))
    if allowed is None:
        raise InvalidTransition(f"A conversation can't go from {old} to {new}.")
    if event not in allowed:
        raise InvalidTransition(f"{old} → {new} can't be recorded as {event}.")
    if reason is not None and reason not in REASONS:
        raise InvalidTransition(f"Unknown handover reason: {reason}.")


async def change_state(
    conn: asyncpg.Connection,
    conversation_id: uuid.UUID,
    new: str,
    *,
    event: str,
    reason: str | None = None,
    actor_id: uuid.UUID | None = None,
    agent_id: uuid.UUID | None = None,
    note: str | None = None,
) -> StateChange:
    """Move the conversation to `new`, checked against its current state under a row lock
    (two agents accepting at once: the second gets InvalidTransition). `agent_id` is
    required to go to `with_agent`; going back to `bot` clears it."""
    if new == WITH_AGENT and agent_id is None:
        raise InvalidTransition("An agent is needed to take over a conversation.")
    async with conn.transaction():
        old = await conn.fetchval(
            "SELECT state FROM conversations WHERE id = $1 FOR UPDATE", conversation_id
        )
        if old is None:
            raise HandoverConversationNotFound("Conversation not found.")
        check_transition(old, new, event, reason)
        if new == WITH_AGENT:
            await conn.execute(
                "UPDATE conversations SET state = $2, agent_id = $3 WHERE id = $1",
                conversation_id,
                new,
                agent_id,
            )
        elif new == BOT:
            await conn.execute(
                "UPDATE conversations SET state = $2, agent_id = NULL WHERE id = $1",
                conversation_id,
                new,
            )
        else:
            await conn.execute(
                "UPDATE conversations SET state = $2 WHERE id = $1", conversation_id, new
            )
        await add_event(conn, conversation_id, event, reason, actor_id, note)
        await audit.write(
            conn,
            actor_id,
            f"handover.{event}",
            target=f"conversation:{conversation_id}",
            details={"from": old, "to": new, "reason": reason},
        )
        await publish(conn, CONVERSATION_STATE, conversation_id)
        if WAITING in (old, new):
            await publish(conn, QUEUE_CHANGED)
    return StateChange(conversation_id, old, new, event, reason)


async def record_offer(conn: asyncpg.Connection, conversation_id: uuid.UUID, reason: str) -> None:
    """Note that a person was offered for `reason` (the state stays `bot`)."""
    if reason not in REASONS:
        raise InvalidTransition(f"Unknown handover reason: {reason}.")
    async with conn.transaction():
        await add_event(conn, conversation_id, "offered", reason, None, None)
        await audit.write(
            conn,
            None,
            "handover.offered",
            target=f"conversation:{conversation_id}",
            details={"reason": reason},
        )


async def add_event(
    conn: asyncpg.Connection,
    conversation_id: uuid.UUID,
    event: str,
    reason: str | None,
    actor_id: uuid.UUID | None,
    note: str | None,
) -> None:
    """Add a `handover_events` row (no message text: notes and replies are kept elsewhere)."""
    await conn.execute(
        "INSERT INTO handover_events (conversation_id, event, reason, actor_id, note) "
        "VALUES ($1, $2, $3, $4, $5)",
        conversation_id,
        event,
        reason,
        actor_id,
        note,
    )
