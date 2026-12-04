"""Conversations, messages and answer traces in the database (task 5.2, DESIGN §5.4).

Message text is encrypted with the `messages` data key (§19.3). A person reads only their
own conversations: every read here takes the user's ID (§6.4, checked in application code;
the access leak suite tests it, task 5.6). Answer traces hold no message text.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg

from lumen.crypto.box import Box
from lumen.errors import LumenError
from lumen.ids import uuid7

HISTORY_MESSAGES = 10  # the most recent messages sent with a question


class ConversationNotFound(LumenError):
    """No such conversation for this person (also when it belongs to someone else)."""

    code = "conversation_not_found"
    status = 404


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


async def save_user_message(
    conn: asyncpg.Connection,
    box: Box,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    text: str,
) -> uuid.UUID:
    """Save the person's message (encrypted); returns its ID."""
    message_id = uuid7()
    await conn.execute(
        "INSERT INTO messages (id, conversation_id, role, author_id, content_enc) "
        "VALUES ($1, $2, 'user', $3, $4)",
        message_id,
        conversation_id,
        user_id,
        box.encrypt("messages", text.encode("utf-8")),
    )
    await _touch(conn, conversation_id)
    return message_id


async def save_answer(
    conn: asyncpg.Connection, box: Box, conversation_id: uuid.UUID, answer: Answer
) -> uuid.UUID:
    """Save the assistant's answer (encrypted); returns its ID."""
    message_id = uuid7()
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
    return message_id


async def save_trace(
    conn: asyncpg.Connection,
    message_id: uuid.UUID,
    *,
    search_query_hash: str | None,
    results: list[dict[str, Any]],
    tool_names: list[str],
    timings: dict[str, int],
) -> None:
    """How the answer was found, for the quality pages (no message text)."""
    await conn.execute(
        """
        INSERT INTO answer_traces (message_id, search_query_hash, results, memory_ids,
                                   tool_names, timings)
        VALUES ($1, $2, $3::jsonb, '{}', $4, $5::jsonb)
        """,
        message_id,
        search_query_hash,
        json.dumps(results),
        tool_names,
        json.dumps(timings),
    )


async def _touch(conn: asyncpg.Connection, conversation_id: uuid.UUID) -> None:
    await conn.execute(
        "UPDATE conversations SET last_message_at = now() WHERE id = $1", conversation_id
    )
