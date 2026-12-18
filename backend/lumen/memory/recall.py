"""Using memories (task 9.2, DESIGN §14.3). Security critical.

At the start of each answer: up to `SIMILAR` memories most like the question, plus the
person's preferences, at most `MAX_RECALLED` in all. Only memories that are theirs
(row-level security `own_memories`, inside `user_session`), not expired, in a category
they still consent to, and whose `needs_access` they still hold a principal of
(`usable_memories`). Using a memory moves its expiry to `memory.expire_months` from now.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass

import asyncpg

from lumen.access.filters import usable_memories
from lumen.crypto.box import Box
from lumen.db.session import user_session
from lumen.plugins.types import Embedder

SIMILAR = 5
MAX_RECALLED = 10


@dataclass(frozen=True)
class Recalled:
    """A memory given to the model, decrypted."""

    id: uuid.UUID
    category: str
    text: str


async def recall(
    conn: asyncpg.Connection,
    box: Box,
    embedder: Embedder,
    *,
    user_id: uuid.UUID,
    principals: frozenset[str],
    categories: frozenset[str],
    question: str,
    expire_months: int,
) -> list[Recalled]:
    """The memories for this answer (see the module docstring); `categories` are the ones
    the person consents to now."""
    if not categories or not principals:
        return []
    vector = await asyncio.to_thread(embedder.embed_query, question)
    usable = usable_memories(principals)
    where = (
        f"user_id = $1 AND expires_at > now() AND category = ANY($2::text[]) "
        f"AND {usable.sql('needs_access', 3)}"
    )
    async with user_session(conn, list(principals), user_id) as session:
        similar = await session.fetch(
            f"SELECT id, category, content_enc FROM memories WHERE {where} "  # noqa: S608 (fixed text)
            "AND embedding IS NOT NULL ORDER BY embedding <=> $4::halfvec, id LIMIT $5",
            user_id,
            sorted(categories),
            usable.param,
            _vector_text(vector),
            SIMILAR,
        )
        preferences = await session.fetch(
            f"SELECT id, category, content_enc FROM memories WHERE {where} "  # noqa: S608 (fixed text)
            "AND category = 'preferences' "
            "ORDER BY last_used_at DESC NULLS LAST, created_at DESC, id LIMIT $4",
            user_id,
            sorted(categories),
            usable.param,
            MAX_RECALLED,
        )
        rows = list({row["id"]: row for row in [*similar, *preferences]}.values())
        rows = rows[:MAX_RECALLED]
        if rows:
            await session.execute(
                "UPDATE memories SET last_used_at = now(), "
                "expires_at = now() + make_interval(months => $3) "
                "WHERE user_id = $1 AND id = ANY($2::uuid[])",
                user_id,
                [row["id"] for row in rows],
                expire_months,
            )
    return [
        Recalled(
            row["id"], row["category"], box.decrypt("messages", row["content_enc"]).decode("utf-8")
        )
        for row in rows
    ]


def _vector_text(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.6g}" for value in vector) + "]"
