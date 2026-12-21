"""Conversations, messages and answer traces in the database (task 5.2, DESIGN §5.4).

Message text is encrypted with the `messages` data key (§19.3). A person reads only their
own conversations: every read here takes the user's ID (§6.4, checked in application code;
the access leak suite tests it, task 5.6). Answer traces hold no message text.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg

from lumen.crypto.box import Box
from lumen.errors import LumenError
from lumen.handover.events import MESSAGE_NEW, publish
from lumen.ids import uuid7
from lumen.source_import import action_card_from_row

HISTORY_MESSAGES = 20  # ten recent user/assistant exchanges


class ConversationNotFound(LumenError):
    """No such conversation for this person (also when it belongs to someone else)."""

    code = "not_found"
    status = 404


class NothingToRegenerate(LumenError):
    """The conversation has no question to answer again."""

    code = "conflict"
    status = 409


class CannotEdit(LumenError):
    """The last question can't be edited now (a person is asked for or answering, or a
    person's reply came after it)."""

    code = "conflict"
    status = 409


@dataclass(frozen=True)
class ConversationRow:
    """A conversation as the person's list shows it."""

    id: uuid.UUID
    title: str | None
    channel: str
    state: str
    remember: bool
    started_at: datetime
    last_message_at: datetime


@dataclass(frozen=True)
class StoredMessage:
    """A message as the person sees it, decrypted."""

    id: uuid.UUID
    role: str
    text: str
    citations: list[dict[str, Any]]
    confidence: float | None
    feedback: int | None
    created_at: datetime
    attachments: list[dict[str, Any]]
    author_name: str | None = None  # an agent's message: the agent's name (task 10.3)
    source_action_id: uuid.UUID | None = None
    source_action: dict[str, Any] | None = None


@dataclass(frozen=True)
class Conversation:
    """The parts of a `conversations` row a turn needs."""

    id: uuid.UUID
    user_id: uuid.UUID
    channel: str
    state: str
    remember: bool


@dataclass(frozen=True)
class Answer:
    """An assistant message to save."""

    text: str
    citations: list[dict[str, Any]]
    tool_calls: list[dict[str, Any]]
    confidence: float
    model: str | None
    tokens_in: int
    tokens_out: int
    latency_ms: int


async def create_conversation(
    conn: asyncpg.Connection,
    user_id: uuid.UUID,
    *,
    channel: str,
    widget_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Start a conversation for `user_id`; returns its ID."""
    conversation_id = uuid7()
    await conn.execute(
        "INSERT INTO conversations (id, user_id, channel, widget_id) VALUES ($1, $2, $3, $4)",
        conversation_id,
        user_id,
        channel,
        widget_id,
    )
    return conversation_id


async def load_conversation(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> Conversation:
    """The person's own conversation, or ConversationNotFound."""
    row = await conn.fetchrow(
        "SELECT id, user_id, channel, state, remember FROM conversations "
        "WHERE id = $1 AND user_id = $2",
        conversation_id,
        user_id,
    )
    if row is None:
        raise ConversationNotFound("Conversation not found.")
    return Conversation(
        id=row["id"],
        user_id=row["user_id"],
        channel=row["channel"],
        state=row["state"],
        remember=row["remember"],
    )


async def recent_history(
    conn: asyncpg.Connection, box: Box, conversation_id: uuid.UUID, limit: int = HISTORY_MESSAGES
) -> list[dict[str, str]]:
    """The last `limit` user and assistant messages, oldest first, decrypted. A person
    (agent) answering counts as the assistant; system notes are left out."""
    rows = await conn.fetch(
        "SELECT role, content_enc FROM messages "
        "WHERE conversation_id = $1 AND role IN ('user', 'assistant', 'agent') "
        "ORDER BY created_at DESC, id DESC LIMIT $2",
        conversation_id,
        limit,
    )
    return [
        {
            "role": "user" if row["role"] == "user" else "assistant",
            "content": box.decrypt("messages", row["content_enc"]).decode("utf-8"),
        }
        for row in reversed(rows)
    ]


async def conversation_summary(
    conn: asyncpg.Connection, box: Box, conversation_id: uuid.UUID
) -> str | None:
    """The encrypted rolling summary for this conversation, if memory is enabled."""
    encrypted = await conn.fetchval(
        "SELECT summary_enc FROM conversations WHERE id = $1", conversation_id
    )
    return box.decrypt("messages", encrypted).decode("utf-8") if encrypted else None


async def save_conversation_summary(
    conn: asyncpg.Connection, box: Box, conversation_id: uuid.UUID, summary: str
) -> None:
    """Replace the encrypted rolling summary; no plaintext is written to the database."""
    await conn.execute(
        "UPDATE conversations SET summary_enc = $2 WHERE id = $1 AND remember",
        conversation_id,
        box.encrypt("messages", summary.encode("utf-8")),
    )


async def save_user_message(
    conn: asyncpg.Connection,
    box: Box,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    text: str,
    attachments: list[dict[str, Any]] | None = None,
) -> uuid.UUID:
    """Save the person's message (encrypted) with its attachments' names (§5.4: no
    content); returns its ID."""
    message_id = uuid7()
    await conn.execute(
        "INSERT INTO messages (id, conversation_id, role, author_id, content_enc, attachments) "
        "VALUES ($1, $2, 'user', $3, $4, $5::jsonb)",
        message_id,
        conversation_id,
        user_id,
        box.encrypt("messages", text.encode("utf-8")),
        json.dumps(attachments or []),
    )
    await _touch(conn, conversation_id)
    await publish(conn, MESSAGE_NEW, conversation_id, message_id)  # live updates (§15.4)
    return message_id


async def save_answer(
    conn: asyncpg.Connection,
    box: Box,
    conversation_id: uuid.UUID,
    answer: Answer,
    *,
    message_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Save the assistant's answer (encrypted); returns its ID (`message_id` if given,
    so the stream can announce it before the answer is written)."""
    message_id = message_id or uuid7()
    await conn.execute(
        """
        INSERT INTO messages (id, conversation_id, role, content_enc, citations, tool_calls,
                              confidence, model, tokens_in, tokens_out, latency_ms)
        VALUES ($1, $2, 'assistant', $3, $4::jsonb, $5::jsonb, $6, $7, $8, $9, $10)
        """,
        message_id,
        conversation_id,
        box.encrypt("messages", answer.text.encode("utf-8")),
        json.dumps(answer.citations),
        json.dumps(answer.tool_calls),
        answer.confidence,
        answer.model,
        answer.tokens_in,
        answer.tokens_out,
        answer.latency_ms,
    )
    await _touch(conn, conversation_id)
    await publish(conn, MESSAGE_NEW, conversation_id, message_id)  # live updates (§15.4)
    return message_id


async def save_agent_message(
    conn: asyncpg.Connection,
    box: Box,
    conversation_id: uuid.UUID,
    agent_id: uuid.UUID,
    text: str,
) -> uuid.UUID:
    """Save an agent's reply (encrypted, role `agent`, task 10.3); returns its ID."""
    message_id = uuid7()
    await conn.execute(
        "INSERT INTO messages (id, conversation_id, role, author_id, content_enc) "
        "VALUES ($1, $2, 'agent', $3, $4)",
        message_id,
        conversation_id,
        agent_id,
        box.encrypt("messages", text.encode("utf-8")),
    )
    await _touch(conn, conversation_id)
    await publish(conn, MESSAGE_NEW, conversation_id, message_id)  # live updates (§15.4)
    return message_id


async def save_trace(
    conn: asyncpg.Connection,
    message_id: uuid.UUID,
    *,
    search_query_hash: str | None,
    results: list[dict[str, Any]],
    tool_names: list[str],
    timings: dict[str, int],
    memory_ids: Sequence[uuid.UUID] = (),
) -> None:
    """How the answer was found, for the quality pages (no message text): the memories
    given to the model by ID only."""
    await conn.execute(
        """
        INSERT INTO answer_traces (message_id, search_query_hash, results, memory_ids,
                                   tool_names, timings)
        VALUES ($1, $2, $3::jsonb, $6::uuid[], $4, $5::jsonb)
        """,
        message_id,
        search_query_hash,
        json.dumps(results),
        tool_names,
        json.dumps(timings),
        list(memory_ids),
    )


async def _touch(conn: asyncpg.Connection, conversation_id: uuid.UUID) -> None:
    await conn.execute(
        "UPDATE conversations SET last_message_at = now() WHERE id = $1", conversation_id
    )


# --- For the conversations API (task 5.3) ---------------------------------------------------


def _conversation(row: asyncpg.Record) -> ConversationRow:
    return ConversationRow(
        id=row["id"],
        title=row["title"],
        channel=row["channel"],
        state=row["state"],
        remember=row["remember"],
        started_at=row["started_at"],
        last_message_at=row["last_message_at"],
    )


def _json_list(value: Any) -> list[dict[str, Any]]:
    data = json.loads(value) if isinstance(value, str) else value
    return list(data or [])


async def list_conversations(
    conn: asyncpg.Connection, user_id: uuid.UUID, *, limit: int = 50
) -> list[ConversationRow]:
    """The person's own conversations, the most recent message first."""
    rows = await conn.fetch(
        "SELECT id, title, channel, state, remember, started_at, last_message_at "
        "FROM conversations WHERE user_id = $1 "
        "ORDER BY last_message_at DESC, id DESC LIMIT $2",
        user_id,
        limit,
    )
    return [_conversation(row) for row in rows]


async def get_conversation(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> ConversationRow:
    """The person's own conversation, or ConversationNotFound."""
    row = await conn.fetchrow(
        "SELECT id, title, channel, state, remember, started_at, last_message_at "
        "FROM conversations WHERE id = $1 AND user_id = $2",
        conversation_id,
        user_id,
    )
    if row is None:
        raise ConversationNotFound("Conversation not found.")
    return _conversation(row)


async def list_messages(
    conn: asyncpg.Connection, box: Box, conversation_id: uuid.UUID
) -> list[StoredMessage]:
    """Every message of a conversation, oldest first, decrypted. Check the conversation
    belongs to the person first (`get_conversation`)."""
    rows = await conn.fetch(
        f"{MESSAGE_SELECT} WHERE m.conversation_id = $1 ORDER BY m.created_at, m.id",
        conversation_id,
    )
    return [_stored(box, row) for row in rows]


async def get_message(
    conn: asyncpg.Connection, box: Box, conversation_id: uuid.UUID, message_id: uuid.UUID
) -> StoredMessage | None:
    """One message of a conversation, decrypted, or None. Check who may see the
    conversation first."""
    row = await conn.fetchrow(
        f"{MESSAGE_SELECT} WHERE m.id = $1 AND m.conversation_id = $2",
        message_id,
        conversation_id,
    )
    return None if row is None else _stored(box, row)


# An agent's messages carry the agent's name (task 10.3): the display name, else a
# neutral word, never their email address (the person may be outside the company).
AGENT_FALLBACK_NAME = "Support"
MESSAGE_SELECT = """
    SELECT m.id, m.role, m.content_enc, m.citations, m.confidence, m.feedback,
           m.created_at, m.attachments, m.source_action_id,
           a.status AS action_status, a.payload_enc AS action_payload,
           a.expires_at AS action_expires, a.user_id AS action_user_id,
           COALESCE((
               SELECT jsonb_agg(jsonb_build_object('id', f.id, 'status', f.status)
                                ORDER BY f.position)
               FROM source_import_files f WHERE f.action_id = a.id
           ), '[]'::jsonb) AS action_files,
           u.display_name AS author_display_name
    FROM messages m LEFT JOIN users u ON u.id = m.author_id
    LEFT JOIN source_import_actions a ON a.id = m.source_action_id
"""


def agent_name(display_name: str | None) -> str:
    """How an agent is named to the person: their display name, else "Support"."""
    return (display_name or "").strip() or AGENT_FALLBACK_NAME


def _stored(box: Box, row: asyncpg.Record) -> StoredMessage:
    author = agent_name(row["author_display_name"]) if row["role"] == "agent" else None
    return StoredMessage(
        id=row["id"],
        role=row["role"],
        text=box.decrypt("messages", row["content_enc"]).decode("utf-8"),
        citations=_json_list(row["citations"]),
        confidence=row["confidence"],
        feedback=row["feedback"],
        created_at=row["created_at"],
        attachments=_json_list(row["attachments"]),
        author_name=author,
        source_action_id=row["source_action_id"],
        source_action=action_card_from_row(box, row),
    )


async def update_conversation(
    conn: asyncpg.Connection,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    title: str | None = None,
    remember: bool | None = None,
) -> ConversationRow:
    """Rename the person's conversation or switch its memory on or off."""
    row = await conn.fetchrow(
        """
        UPDATE conversations SET title = coalesce($3, title),
                                 remember = coalesce($4, remember),
                                 summary_enc = CASE WHEN $4 IS FALSE THEN NULL ELSE summary_enc END
        WHERE id = $1 AND user_id = $2
        RETURNING id, title, channel, state, remember, started_at, last_message_at
        """,
        conversation_id,
        user_id,
        title,
        remember,
    )
    if row is None:
        raise ConversationNotFound("Conversation not found.")
    return _conversation(row)


async def delete_conversation(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """Delete the person's conversation with its messages and traces."""
    deleted = await conn.fetchval(
        "DELETE FROM conversations WHERE id = $1 AND user_id = $2 RETURNING id",
        conversation_id,
        user_id,
    )
    if deleted is None:
        raise ConversationNotFound("Conversation not found.")


async def set_feedback(
    conn: asyncpg.Connection,
    message_id: uuid.UUID,
    user_id: uuid.UUID,
    value: int,
    note: str | None,
) -> uuid.UUID:
    """Thumbs up (1) or down (-1) on an answer in the person's own conversation; returns
    the conversation's ID. ConversationNotFound for anything else."""
    conversation_id = await conn.fetchval(
        """
        UPDATE messages m SET feedback = $3, feedback_note = $4
        FROM conversations c
        WHERE m.id = $1 AND m.role = 'assistant'
          AND c.id = m.conversation_id AND c.user_id = $2
        RETURNING c.id
        """,
        message_id,
        user_id,
        value,
        note,
    )
    if conversation_id is None:
        raise ConversationNotFound("Message not found.")
    result: uuid.UUID = conversation_id
    return result


async def set_title_if_missing(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, title: str
) -> None:
    """The automatic title, unless the conversation already has one."""
    await conn.execute(
        "UPDATE conversations SET title = $2 WHERE id = $1 AND title IS NULL",
        conversation_id,
        title,
    )


async def needs_title(conn: asyncpg.Connection, conversation_id: uuid.UUID) -> bool:
    """True while the conversation has no title."""
    return bool(
        await conn.fetchval(
            "SELECT title IS NULL FROM conversations WHERE id = $1", conversation_id
        )
    )


async def has_question(conn: asyncpg.Connection, conversation_id: uuid.UUID) -> bool:
    """True if the conversation has a message from the person to answer again."""
    return bool(
        await conn.fetchval(
            "SELECT EXISTS (SELECT FROM messages WHERE conversation_id = $1 AND role = 'user')",
            conversation_id,
        )
    )


async def prepare_regenerate(
    conn: asyncpg.Connection, box: Box, conversation_id: uuid.UUID
) -> tuple[str, list[uuid.UUID]]:
    """Delete the answers after the last question and return that question's text and the
    IDs of the files attached to it."""
    row = await conn.fetchrow(
        "SELECT id, created_at, content_enc, attachments FROM messages "
        "WHERE conversation_id = $1 AND role = 'user' "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        conversation_id,
    )
    if row is None:
        raise NothingToRegenerate("There is no question to answer again.")
    await conn.execute(
        "DELETE FROM messages WHERE conversation_id = $1 AND role = 'assistant' "
        "AND (created_at, id) > ($2, $3)",
        conversation_id,
        row["created_at"],
        row["id"],
    )
    file_ids = [uuid.UUID(str(a["file_id"])) for a in _json_list(row["attachments"])]
    return box.decrypt("messages", row["content_enc"]).decode("utf-8"), file_ids


# --- Editing the last question (pilot request 2026-12-14) -----------------------------------

HANDOVER_STATES = ("waiting_for_agent", "with_agent")


async def check_editable(conn: asyncpg.Connection, conversation: ConversationRow) -> None:
    """Raise unless the person's last question may be edited: there is one, nobody from
    support is asked for or answering, and only answers from the assistant follow it."""
    if conversation.state in HANDOVER_STATES:
        raise CannotEdit("You can't edit a question while a person from support is involved.")
    row = await conn.fetchrow(
        "SELECT id, created_at FROM messages WHERE conversation_id = $1 AND role = 'user' "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        conversation.id,
    )
    if row is None:
        raise NothingToRegenerate("There is no question to edit.")
    others_after = await conn.fetchval(
        "SELECT EXISTS (SELECT FROM messages WHERE conversation_id = $1 "
        "AND role <> 'assistant' AND (created_at, id) > ($2, $3))",
        conversation.id,
        row["created_at"],
        row["id"],
    )
    if others_after:
        raise CannotEdit("Only your last question can be edited.")


async def edit_last_question(
    conn: asyncpg.Connection, box: Box, conversation_id: uuid.UUID, text: str
) -> uuid.UUID:
    """Replace the text of the person's last question (encrypted, its files kept) and
    return its ID. The answers after it are removed by `prepare_regenerate`."""
    message_id: uuid.UUID | None = await conn.fetchval(
        "SELECT id FROM messages WHERE conversation_id = $1 AND role = 'user' "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        conversation_id,
    )
    if message_id is None:
        raise NothingToRegenerate("There is no question to edit.")
    await conn.execute(
        "UPDATE messages SET content_enc = $2 WHERE id = $1",
        message_id,
        box.encrypt("messages", text.encode("utf-8")),
    )
    return message_id
