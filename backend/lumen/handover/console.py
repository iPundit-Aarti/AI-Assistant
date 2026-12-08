"""The agent console (task 10.3, DESIGN §15.3).

People with `is_agent` set themselves Available or Away, see the queue (conversations
waiting for a person, oldest first, with the wait time and the reason) and their own
conversations, and pick one: the first to click wins (`change_state` locks the row; the
second gets `invalid_transition`). In a conversation they see the transcript, the sources
the assistant used, a short AI summary and the shared notes, and can reply, return it to
the assistant or close it. **Suggest reply** only drafts text for the agent to edit; it is
never sent by itself.

Who may see what (§5.4, the same rule as live updates): an agent sees a conversation while
it waits in the queue or once it is theirs; anything else is "not found". Only the agent
handling a conversation replies to it and returns it; a waiting one may also be closed.

Message text and notes are encrypted (`messages` data key) and never logged or audited.
The transcript goes to the AI model wrapped in tags as data, never as instructions
(AGENTS §2 rule 5).
"""

from __future__ import annotations

import html
import string
import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg

from lumen.chat.prompt import load_prompt
from lumen.chat.store import (
    StoredMessage,
    agent_name,
    get_message,
    list_messages,
    save_agent_message,
)
from lumen.crypto.box import Box
from lumen.errors import LumenError
from lumen.handover.states import (
    BOT,
    CLOSED,
    WAITING,
    WITH_AGENT,
    HandoverConversationNotFound,
    InvalidTransition,
    StateChange,
    add_event,
    change_state,
)
from lumen.llm.gateway import Gateway
from lumen.llm.types import Profile, TextDelta

AVAILABLE = "available"
AWAY = "away"
STATUSES = (AVAILABLE, AWAY)
VISITOR = "Visitor"  # a widget's anonymous visitor
MAX_NOTES_CHARACTERS = 5000
MAX_REPLY_CHARACTERS = 20_000
TRANSCRIPT_MESSAGES = 40  # the newest messages the AI summary and Suggest reply read
TRANSCRIPT_CHARACTERS = 2000  # per message
SUMMARY_PROMPT = "agent_summary_v1.txt"
SUGGEST_PROMPT = "agent_suggest_v1.txt"


class AgentsOnly(LumenError):
    """Only agents use the agent console."""

    code = "agents_only"
    status = 403


class AlreadyTaken(LumenError):
    """Another agent picked the conversation first."""

    code = "already_taken"
    status = 409


class NotYours(LumenError):
    """Another agent handles this conversation, or none does yet."""

    code = "not_your_conversation"
    status = 409


@dataclass(frozen=True)
class WaitingItem:
    """A conversation in the queue."""

    conversation_id: uuid.UUID
    title: str | None
    channel: str
    person: str
    reason: str | None
    waiting_since: datetime
    waited_seconds: int


@dataclass(frozen=True)
class AssignedItem:
    """A conversation the agent handles."""

    conversation_id: uuid.UUID
    title: str | None
    channel: str
    person: str
    last_message_at: datetime


@dataclass(frozen=True)
class Source:
    """A source the assistant cited in the conversation."""

    document_id: str
    title: str
    url: str | None


@dataclass(frozen=True)
class AgentView:
    """One conversation as the console shows it."""

    id: uuid.UUID
    title: str | None
    channel: str
    state: str
    person: str
    reason: str | None
    agent_id: uuid.UUID | None
    agent_name: str | None
    notes: str
    messages: list[StoredMessage]
    sources: list[Source]


def person_name(display_name: str | None, email: str, kind: str) -> str:
    """How the console names the person asking: "Visitor" for a widget's anonymous
    visitor, else their display name or email address (agents work for the company)."""
    if kind != "person":
        return VISITOR
    return (display_name or "").strip() or email


# --- Status and queue --------------------------------------------------------------------------


async def get_status(conn: asyncpg.Connection, agent_id: uuid.UUID) -> str:
    """The agent's status: `available` or `away`."""
    status = await conn.fetchval("SELECT agent_status FROM users WHERE id = $1", agent_id)
    return str(status or AWAY)


async def set_status(conn: asyncpg.Connection, agent_id: uuid.UUID, status: str) -> str:
    """Set the agent Available or Away."""
    if status not in STATUSES:
        raise InvalidTransition(f"Unknown agent status: {status}.")
    await conn.execute("UPDATE users SET agent_status = $2 WHERE id = $1", agent_id, status)
    return status


async def waiting_queue(conn: asyncpg.Connection) -> list[WaitingItem]:
    """Conversations waiting for a person, oldest first, with the reason they were asked
    for (the latest `requested` event)."""
    rows = await conn.fetch(
        """
        SELECT c.id, c.title, c.channel, u.display_name, u.email, u.kind, e.reason,
               coalesce(e.created_at, c.last_message_at) AS since,
               greatest(0, extract(epoch FROM now() - coalesce(e.created_at,
                                                              c.last_message_at)))::int
                 AS waited
        FROM conversations c
        JOIN users u ON u.id = c.user_id
        LEFT JOIN LATERAL (
          SELECT reason, created_at FROM handover_events
          WHERE conversation_id = c.id AND event = 'requested'
          ORDER BY id DESC LIMIT 1
        ) e ON true
        WHERE c.state = 'waiting_for_agent'
        ORDER BY since, c.id
        """
    )
    return [
        WaitingItem(
            conversation_id=row["id"],
            title=row["title"],
            channel=row["channel"],
            person=person_name(row["display_name"], row["email"], row["kind"]),
            reason=row["reason"],
            waiting_since=row["since"],
            waited_seconds=row["waited"],
        )
        for row in rows
    ]


async def assigned_to(conn: asyncpg.Connection, agent_id: uuid.UUID) -> list[AssignedItem]:
    """The conversations this agent handles, newest message first."""
    rows = await conn.fetch(
        """
        SELECT c.id, c.title, c.channel, c.last_message_at, u.display_name, u.email, u.kind
        FROM conversations c JOIN users u ON u.id = c.user_id
        WHERE c.state = 'with_agent' AND c.agent_id = $1
        ORDER BY c.last_message_at DESC, c.id
        """,
        agent_id,
    )
    return [
        AssignedItem(
            conversation_id=row["id"],
            title=row["title"],
            channel=row["channel"],
            person=person_name(row["display_name"], row["email"], row["kind"]),
            last_message_at=row["last_message_at"],
        )
        for row in rows
    ]


async def handling_agent_name(conn: asyncpg.Connection, conversation_id: uuid.UUID) -> str | None:
    """The name of the agent handling the conversation (as the person sees it), or None."""
    row = await conn.fetchrow(
        "SELECT u.display_name FROM conversations c JOIN users u ON u.id = c.agent_id "
        "WHERE c.id = $1 AND c.state = 'with_agent'",
        conversation_id,
    )
    return None if row is None else agent_name(row["display_name"])


# --- One conversation --------------------------------------------------------------------------


async def _locked(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, agent_id: uuid.UUID
) -> asyncpg.Record:
    """The conversation's state and agent, locked; "not found" unless the agent may see
    it (waiting, or theirs). Call inside a transaction."""
    row = await conn.fetchrow(
        "SELECT state, agent_id FROM conversations WHERE id = $1 FOR UPDATE", conversation_id
    )
    if row is None or not (row["state"] == WAITING or row["agent_id"] == agent_id):
        raise HandoverConversationNotFound("Conversation not found.")
    return row


def _must_be_theirs(row: asyncpg.Record, agent_id: uuid.UUID) -> None:
    if row["state"] != WITH_AGENT or row["agent_id"] != agent_id:
        raise NotYours("Pick this conversation first.")


async def view(
    conn: asyncpg.Connection, box: Box, conversation_id: uuid.UUID, agent_id: uuid.UUID
) -> AgentView:
    """The conversation as the console shows it ("not found" unless waiting or theirs)."""
    row = await conn.fetchrow(
        """
        SELECT c.id, c.title, c.channel, c.state, c.agent_id, c.agent_notes_enc,
               u.display_name, u.email, u.kind, a.display_name AS agent_display_name,
               (SELECT reason FROM handover_events
                WHERE conversation_id = c.id AND event = 'requested'
                ORDER BY id DESC LIMIT 1) AS reason
        FROM conversations c
        JOIN users u ON u.id = c.user_id
        LEFT JOIN users a ON a.id = c.agent_id
        WHERE c.id = $1
        """,
        conversation_id,
    )
    if row is None or not (row["state"] == WAITING or row["agent_id"] == agent_id):
        raise HandoverConversationNotFound("Conversation not found.")
    messages = await list_messages(conn, box, conversation_id)
    notes = row["agent_notes_enc"]
    return AgentView(
        id=row["id"],
        title=row["title"],
        channel=row["channel"],
        state=row["state"],
        person=person_name(row["display_name"], row["email"], row["kind"]),
        reason=row["reason"],
        agent_id=row["agent_id"],
        agent_name=agent_name(row["agent_display_name"]) if row["agent_id"] else None,
        notes=box.decrypt("messages", notes).decode("utf-8") if notes else "",
        messages=messages,
        sources=sources_used(messages),
    )


def sources_used(messages: list[StoredMessage]) -> list[Source]:
    """The sources the assistant cited, once each, in the order first cited. These are the
    citations saved with the answers the person saw (title and link only); opening one
    still checks the agent's own access (`GET /api/citations/{chunk_id}`)."""
    seen: dict[str, Source] = {}
    for message in messages:
        if message.role != "assistant":
            continue
        for citation in message.citations:
            key = str(citation.get("document_id") or citation.get("chunk_id") or "")
            if key and key not in seen:
                url = citation.get("url")
                seen[key] = Source(
                    document_id=key,
                    title=str(citation.get("title") or "Untitled"),
                    url=str(url) if url else None,
                )
    return list(seen.values())


async def accept(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, agent_id: uuid.UUID
) -> StateChange:
    """Pick a waiting conversation: the first agent wins (the row is locked); the second
    gets `already_taken`."""
    async with conn.transaction():
        row = await conn.fetchrow(
            "SELECT state, agent_id FROM conversations WHERE id = $1 FOR UPDATE",
            conversation_id,
        )
        if row is not None and row["state"] == WITH_AGENT and row["agent_id"] != agent_id:
            raise AlreadyTaken("Another agent has already picked this conversation.")
        await _locked(conn, conversation_id, agent_id)
        return await change_state(
            conn,
            conversation_id,
            WITH_AGENT,
            event="accepted",
            actor_id=agent_id,
            agent_id=agent_id,
        )


async def reply(
    conn: asyncpg.Connection,
    box: Box,
    conversation_id: uuid.UUID,
    agent_id: uuid.UUID,
    text: str,
) -> StoredMessage:
    """Send the agent's reply to the person (only in a conversation they handle)."""
    async with conn.transaction():
        _must_be_theirs(await _locked(conn, conversation_id, agent_id), agent_id)
        message_id = await save_agent_message(conn, box, conversation_id, agent_id, text)
        await add_event(conn, conversation_id, "message", None, agent_id, None)
    message = await get_message(conn, box, conversation_id, message_id)
    if message is None:  # deleted in the meantime
        raise HandoverConversationNotFound("Conversation not found.")
    return message


async def give_back(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, agent_id: uuid.UUID
) -> StateChange:
    """Return to assistant: the assistant answers the next question again."""
    async with conn.transaction():
        _must_be_theirs(await _locked(conn, conversation_id, agent_id), agent_id)
        return await change_state(
            conn, conversation_id, BOT, event="returned_to_bot", actor_id=agent_id
        )


async def close(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, agent_id: uuid.UUID
) -> StateChange:
    """Close a conversation the agent handles, or one still waiting in the queue."""
    async with conn.transaction():
        await _locked(conn, conversation_id, agent_id)
        return await change_state(conn, conversation_id, CLOSED, event="closed", actor_id=agent_id)


async def save_notes(
    conn: asyncpg.Connection,
    box: Box,
    conversation_id: uuid.UUID,
    agent_id: uuid.UUID,
    notes: str,
) -> str:
    """Replace the conversation's shared notes (encrypted; empty clears them)."""
    notes = notes.strip()[:MAX_NOTES_CHARACTERS]
    async with conn.transaction():
        await _locked(conn, conversation_id, agent_id)
        await conn.execute(
            "UPDATE conversations SET agent_notes_enc = $2 WHERE id = $1",
            conversation_id,
            box.encrypt("messages", notes.encode("utf-8")) if notes else None,
        )
    return notes


# --- AI summary and Suggest reply --------------------------------------------------------------


def transcript(messages: list[StoredMessage]) -> str:
    """The newest messages as tagged data for the AI model (text escaped, so a message
    can't close its tag)."""
    labels = {"user": "person", "assistant": "assistant", "agent": "agent", "system": "system"}
    lines = []
    for message in messages[-TRANSCRIPT_MESSAGES:]:
        text = html.escape(message.text[:TRANSCRIPT_CHARACTERS], quote=False)
        lines.append(f'<message from="{labels.get(message.role, "system")}">{text}</message>')
    return "\n".join(lines)


async def write_with_model(gateway: Gateway, profile: Profile, prompt_file: str, chat: str) -> str:
    """The chat model's text for one of the console prompts, filled with the transcript."""
    prompt = string.Template(load_prompt(prompt_file)).safe_substitute(transcript=chat)
    text = ""
    async for event in gateway.stream_chat(profile, [{"role": "user", "content": prompt}]):
        if isinstance(event, TextDelta):
            text += event.text
    return text.strip()


async def summarise(gateway: Gateway, profile: Profile, messages: list[StoredMessage]) -> str:
    """A short AI summary of the conversation for the agent."""
    return await write_with_model(gateway, profile, SUMMARY_PROMPT, transcript(messages))


async def suggest_reply(gateway: Gateway, profile: Profile, messages: list[StoredMessage]) -> str:
    """A draft reply for the agent to edit; never sent by itself."""
    return await write_with_model(gateway, profile, SUGGEST_PROMPT, transcript(messages))
