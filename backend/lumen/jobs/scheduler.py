"""Schedules: enqueue jobs that are due (DESIGN §7).

Every worker calls `tick` regularly; a transaction-level advisory lock lets only one
of them do it at a time. `next_run_at` comes from the cron expression (croniter).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import asyncpg
from croniter import croniter

from lumen.jobs import queue

LOCK_ID = 42  # pg_try_advisory_xact_lock(42), as in DESIGN §7


def next_run(cron: str, after: datetime) -> datetime:
    """The next time the cron expression fires after `after`."""
    result: datetime = croniter(cron, after).get_next(datetime)
    return result


async def tick(conn: asyncpg.Connection) -> int:
    """Enqueue every due, enabled schedule; return how many (0 if another worker is on it)."""
    async with conn.transaction():
        if not await conn.fetchval("SELECT pg_try_advisory_xact_lock($1)", LOCK_ID):
            return 0
        due = await conn.fetch(
            "SELECT name, cron, kind, payload FROM schedules "
            "WHERE enabled AND next_run_at <= now() FOR UPDATE"
        )
        now = datetime.now(UTC)
        for row in due:
            payload = row["payload"]
            await queue.enqueue(
                conn,
                row["kind"],
                json.loads(payload) if isinstance(payload, str) else payload,
                unique_key=f"schedule:{row['name']}",  # don't pile up while one is waiting
            )
            await conn.execute(
                "UPDATE schedules SET next_run_at = $2 WHERE name = $1",
                row["name"],
                next_run(row["cron"], now),
            )
        return len(due)
