"""A person's own memories (task 9.1, DESIGN §14.1): list, delete one, delete all.

Every query runs inside `user_session` with the person's id, so the row-level security
policy `own_memories` (§6.4) limits it to their rows; the `user_id` condition is the
extra check. Content is decrypted only here (`messages` key) and never logged. Task 9.2
creates memories and uses them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg

from lumen.crypto.box import Box
from lumen.db.session import user_session


@dataclass(frozen=True)
class StoredMemory:
    """A memory as its person sees it, decrypted."""

    id: uuid.UUID
    category: str
    text: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime


async def list_memories(
    conn: asyncpg.Connection, box: Box, user_id: uuid.UUID
) -> list[StoredMemory]:
    """The person's memories, newest first."""
    async with user_session(conn, [], user_id) as session:
        rows = await session.fetch(
            "SELECT id, category, content_enc, created_at, last_used_at, expires_at "
            "FROM memories WHERE user_id = $1 ORDER BY created_at DESC, id DESC",
            user_id,
        )
    return [
        StoredMemory(
            id=row["id"],
            category=row["category"],
            text=box.decrypt("messages", row["content_enc"]).decode("utf-8"),
            created_at=row["created_at"],
            last_used_at=row["last_used_at"],
            expires_at=row["expires_at"],
        )
        for row in rows
    ]


async def delete_memory(conn: asyncpg.Connection, user_id: uuid.UUID, memory_id: uuid.UUID) -> bool:
    """Delete one of the person's memories; False if they have none with this id."""
    async with user_session(conn, [], user_id) as session:
        deleted = await session.fetchval(
            "DELETE FROM memories WHERE id = $1 AND user_id = $2 RETURNING id", memory_id, user_id
        )
    return deleted is not None


async def delete_all_memories(conn: asyncpg.Connection, user_id: uuid.UUID) -> int:
    """Delete all the person's memories; how many there were."""
    async with user_session(conn, [], user_id) as session:
        rows = await session.fetch("DELETE FROM memories WHERE user_id = $1 RETURNING id", user_id)
    return len(rows)
