"""The job queue in Postgres (DESIGN §7): enqueue, take, finish, retry, recover, clean up.

Written for Lumen (about the size §7 expects); ideas from Procrastinate's design
(SKIP LOCKED, backoff), no code taken (02-REUSE §2).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg

CHANNEL = "lumen_jobs"  # NOTIFY channel workers LISTEN on
ERROR_LIMIT = 2000  # characters of the last error kept on the job


@dataclass(frozen=True)
class Job:
    """A job a worker has taken."""

    id: int
    kind: str
    payload: dict[str, Any]
    priority: int
    status: str
    attempts: int
    max_attempts: int
    locked_by: str | None


async def enqueue(
    conn: asyncpg.Connection,
    kind: str,
    payload: dict[str, Any],
    *,
    priority: int = 0,
    unique_key: str | None = None,
    run_after: datetime | None = None,
) -> int | None:
    """Add a job; return its id, or None if a job with the same `unique_key` is already
    queued or running. Wakes listening workers."""
    job_id: int | None = await conn.fetchval(
        """
        INSERT INTO jobs (kind, payload, priority, unique_key, run_after)
        VALUES ($1, $2::jsonb, $3, $4, coalesce($5, now()))
        ON CONFLICT (unique_key) WHERE status IN ('queued','running') AND unique_key IS NOT NULL
        DO NOTHING
        RETURNING id
        """,
        kind,
        json.dumps(payload),
        priority,
        unique_key,
        run_after,
    )
    if job_id is not None:
        await conn.execute(f"NOTIFY {CHANNEL}")
    return job_id


async def enqueue_or_delay(
    conn: asyncpg.Connection,
    kind: str,
    payload: dict[str, Any],
    *,
    unique_key: str,
    run_after: datetime,
) -> None:
    """Add a job that runs at `run_after`; if one with `unique_key` is still waiting, move
    it to `run_after` instead (a job that runs some time after the last event). A job
    with the key that is already running is left alone."""
    moved = await conn.fetchval(
        "UPDATE jobs SET run_after = $2 WHERE unique_key = $1 AND status = 'queued' RETURNING id",
        unique_key,
        run_after,
    )
    if moved is None:
        await enqueue(conn, kind, payload, unique_key=unique_key, run_after=run_after)


async def take(conn: asyncpg.Connection, worker_id: str, kinds: list[str]) -> Job | None:
    """Take the next ready job of these kinds (highest priority, then oldest), or None."""
    row = await conn.fetchrow(
        """
        UPDATE jobs
        SET status = 'running', locked_by = $1, locked_at = now(), attempts = attempts + 1
        WHERE id = (
          SELECT id FROM jobs
          WHERE status = 'queued' AND run_after <= now() AND kind = ANY($2)
          ORDER BY priority DESC, id
          FOR UPDATE SKIP LOCKED
          LIMIT 1)
        RETURNING id, kind, payload, priority, status, attempts, max_attempts, locked_by
        """,
        worker_id,
        kinds,
    )
    if row is None:
        return None
    payload = row["payload"]
    return Job(
        id=row["id"],
        kind=row["kind"],
        payload=json.loads(payload) if isinstance(payload, str) else payload,
        priority=row["priority"],
        status=row["status"],
        attempts=row["attempts"],
        max_attempts=row["max_attempts"],
        locked_by=row["locked_by"],
    )


async def complete(conn: asyncpg.Connection, job_id: int) -> None:
    """Mark a job done."""
    await conn.execute(
        "UPDATE jobs SET status = 'done', finished_at = now(), locked_by = NULL WHERE id = $1",
        job_id,
    )


def backoff(attempt: int, base_seconds: float) -> float:
    """Seconds to wait after failed attempt number `attempt`: 15, 30, 60 s... (DESIGN §7)."""
    return float(base_seconds * 2 ** (attempt - 1))


async def fail(conn: asyncpg.Connection, job: Job, error: str, base_seconds: float = 15) -> None:
    """Retry the job later, or mark it failed after its last attempt."""
    error = error[:ERROR_LIMIT]
    if job.attempts < job.max_attempts:
        await conn.execute(
            """
            UPDATE jobs SET status = 'queued', locked_by = NULL, locked_at = NULL, last_error = $2,
                            run_after = now() + make_interval(secs => $3)
            WHERE id = $1
            """,
            job.id,
            error,
            backoff(job.attempts, base_seconds),
        )
    else:
        await conn.execute(
            "UPDATE jobs SET status = 'failed', finished_at = now(), last_error = $2 WHERE id = $1",
            job.id,
            error,
        )


async def recover_stale(conn: asyncpg.Connection, older_than_seconds: float) -> int:
    """Put `running` jobs locked longer than this back in the queue (a worker crashed)."""
    status: str = await conn.execute(
        """
        UPDATE jobs SET status = 'queued', locked_by = NULL, locked_at = NULL
        WHERE status = 'running' AND locked_at < now() - make_interval(secs => $1)
        """,
        older_than_seconds,
    )
    return int(status.split()[-1])


async def clean_up(conn: asyncpg.Connection) -> int:
    """Delete done jobs after 7 days and failed jobs after 30 days."""
    status: str = await conn.execute(
        """
        DELETE FROM jobs
        WHERE (status = 'done' AND finished_at < now() - interval '7 days')
           OR (status = 'failed' AND finished_at < now() - interval '30 days')
        """
    )
    return int(status.split()[-1])
