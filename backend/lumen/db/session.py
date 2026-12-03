"""Database sessions: the transactions code reads documents and chunks in (DESIGN §6.4,
§5.6, AGENTS §2 rule 1). Security critical.

- `user_session(conn, principals, user_id)`: every read for a person. It tells Postgres
  who is asking (`lumen.principals`, `lumen.user_id`), only for this transaction, so
  row-level security (lock 2) double-checks the query's own access condition (lock 1).
  Use it on a `lumen_app` connection; without it `lumen_app` sees no rows at all.
- `worker_session(conn)`: background jobs, on a `lumen_worker` connection.
- `admin_session(conn)`: admin screens that list every document, on a `lumen_admin`
  connection, only from code that has checked `is_admin`.

Worker and admin sessions refuse a login that can't bypass row-level security: with it
they would silently see nothing (and the worker couldn't write).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

import asyncpg

from lumen.errors import LumenError


class RlsBypassMissing(LumenError):
    """A worker or admin session on a database login without BYPASSRLS."""

    code = "rls_bypass_missing"


async def bypasses_rls(conn: asyncpg.Connection) -> bool:
    """True if the connection's current role skips row-level security (superuser or
    BYPASSRLS). Note: table owners are still checked, because the tables FORCE it."""
    return bool(
        await conn.fetchval(
            "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
        )
    )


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


async def _bypassing(conn: asyncpg.Connection, who: str) -> None:
    if not await bypasses_rls(conn):
        raise RlsBypassMissing(
            f"The {who} database login can't bypass row-level security. Use the "
            f"lumen_{who} role (`lumen init --admin-url`) or give the login BYPASSRLS."
        )


@asynccontextmanager
async def worker_session(conn: asyncpg.Connection) -> AsyncIterator[asyncpg.Connection]:
    """A transaction for background jobs (`lumen_worker`: reads and writes every row).
    Never used to answer a person."""
    async with conn.transaction():
        await _bypassing(conn, "worker")
        yield conn


@asynccontextmanager
async def admin_session(conn: asyncpg.Connection) -> AsyncIterator[asyncpg.Connection]:
    """A transaction for admin screens (`lumen_admin`: sees every row). Only for code
    that has checked the caller is an admin."""
    async with conn.transaction():
        await _bypassing(conn, "admin")
        yield conn
