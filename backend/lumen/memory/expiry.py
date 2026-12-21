"""Memory expiry (task 9.2, DESIGN §14.2): a daily job deletes memories past `expires_at`
(`memory.expire_months` after they were made or last used)."""

from __future__ import annotations

from typing import Any

import asyncpg
import structlog

from lumen.jobs.registry import JobContext, job

log = structlog.get_logger(__name__)


async def delete_expired(conn: asyncpg.Connection) -> int:
    """Delete every expired memory; how many there were."""
    rows = await conn.fetch("DELETE FROM memories WHERE expires_at <= now() RETURNING id")
    return len(rows)


@job("clean_memories")
async def clean_memories(payload: dict[str, Any], ctx: JobContext) -> None:
    """The daily clean-up (schedule `clean_memories`, migration 0017)."""
    async with ctx.db.acquire() as conn:
        deleted = await delete_expired(conn)
    log.info("memories_cleaned", deleted=deleted)
