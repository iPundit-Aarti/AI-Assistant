"""Citation previews (task 6.1, DESIGN §17.2, §18): the passage behind a citation chip,
for the hover card and the source panel.

Access is checked again on every preview (§18 "access re-checked"): a knowledge-base
passage is read in the person's `user_session` with `visible_chunks` (AGENTS §2 rules 1
and 3) and checked once more in Python (lock 3); a chat file's passage only in one of the
person's own conversations (§11). Anything else is "not found", so a preview never tells
whether a passage exists.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg

from lumen.access.filters import check_visible, visible_chunks
from lumen.crypto.box import Box
from lumen.db.session import user_session
from lumen.errors import LumenError


class CitationNotFound(LumenError):
    """No passage with this ID that the person may read."""

    code = "not_found"
    status = 404


@dataclass(frozen=True)
class CitationPreview:
    """A cited passage, as the chat screen shows it."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID  # the chat file's ID for a chat file
    title: str
    heading: str | None
    page: int | None
    text: str  # the whole passage
    url: str | None  # "Open in source"
    updated_at: datetime | None  # when the source last changed it
    source_type: str | None  # connector type ("confluence", "upload"…); None for chat files
    source_name: str | None
    origin: str  # "knowledge" | "chat_file"


async def load_citation(
    conn: asyncpg.Connection,
    box: Box,
    chunk_id: uuid.UUID,
    principals: frozenset[str],
    user_id: uuid.UUID,
) -> CitationPreview:
    """The passage `chunk_id` if this person may read it now; CitationNotFound otherwise."""
    preview = await _knowledge_passage(conn, chunk_id, principals, user_id)
    if preview is None:
        preview = await _chat_file_passage(conn, box, chunk_id, user_id)
    if preview is None:
        raise CitationNotFound("This source isn't available to you.")
    return preview


async def _knowledge_passage(
    conn: asyncpg.Connection,
    chunk_id: uuid.UUID,
    principals: frozenset[str],
    user_id: uuid.UUID,
) -> CitationPreview | None:
    visible = visible_chunks(principals)
    async with user_session(conn, visible.principals, user_id):
        row = await conn.fetchrow(
            f"""
            SELECT c.id, c.document_id, c.heading, c.page, c.text, c.access,
                   d.title, d.url, d.source_updated_at, k.type, k.name
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            JOIN connectors k ON k.id = d.connector_id
            WHERE c.id = $1 AND {visible.sql("c.access", 2)}
              AND d.status <> 'deleted'
            """,  # noqa: S608 (the condition comes from visible_chunks)
            chunk_id,
            visible.param,
        )
        if row is None:
            return None
        check_visible([row["access"]], visible.principals)
    return CitationPreview(
        chunk_id=row["id"],
        document_id=row["document_id"],
        title=row["title"],
        heading=row["heading"],
        page=row["page"],
        text=row["text"],
        url=row["url"],
        updated_at=row["source_updated_at"],
        source_type=row["type"],
        source_name=row["name"],
        origin="knowledge",
    )


async def _chat_file_passage(
    conn: asyncpg.Connection, box: Box, chunk_id: uuid.UUID, user_id: uuid.UUID
) -> CitationPreview | None:
    row = await conn.fetchrow(
        """
        SELECT c.id, c.chat_file_id, c.text_enc, f.name, f.created_at
        FROM chat_file_chunks c
        JOIN chat_files f ON f.id = c.chat_file_id
        JOIN conversations v ON v.id = c.conversation_id AND v.id = f.conversation_id
        WHERE c.id = $1 AND v.user_id = $2 AND f.user_id = $2
          AND (f.status IS NULL OR f.status = 'ready')
          AND (f.expires_at IS NULL OR f.expires_at > now())
        """,
        chunk_id,
        user_id,
    )
    if row is None:
        return None
    return CitationPreview(
        chunk_id=row["id"],
        document_id=row["chat_file_id"],
        title=row["name"],
        heading=None,
        page=None,
        text=box.decrypt("messages", row["text_enc"]).decode("utf-8"),
        url=None,
        updated_at=row["created_at"],
        source_type=None,
        source_name=None,
        origin="chat_file",
    )
