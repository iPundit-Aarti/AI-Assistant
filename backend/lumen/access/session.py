"""`user_session`: the transaction every read for a person runs in (AGENTS §2 rule 1).

It tells Postgres who is asking (`lumen.principals`, `lumen.user_id`), only for this
transaction, so row-level security (DESIGN §6.4 lock 2, policies added with the API
in phase 2) can double-check the query's own access condition.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

import asyncpg


@asynccontextmanager
async def user_session(
    conn: asyncpg.Connection, principals: Sequence[str], user_id: uuid.UUID | None = None
) -> AsyncIterator[asyncpg.Connection]:
    """A transaction on `conn` that knows the person's principals."""
    async with conn.transaction():
        await conn.execute(
            "SELECT set_config('lumen.principals', $1::text[]::text, true), "
            "set_config('lumen.user_id', $2, true)",
            list(principals),
            str(user_id) if user_id else "",
        )
        yield conn
