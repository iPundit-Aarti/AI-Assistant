"""Admin jobs API (DESIGN §7, §18 `/api/admin/jobs…`, task 2.2): what is waiting, what
failed (with its error), and Retry for failed jobs."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from lumen import audit
from lumen.api.deps import Conflict, NotFound, SignedIn, admin_connection, require_admin
from lumen.jobs.queue import CHANNEL

router = APIRouter(prefix="/api/admin/jobs", tags=["admin: jobs"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]

COLUMNS = (
    "id, kind, status, payload, priority, attempts, max_attempts, last_error, run_after, "
    "created_at, finished_at"
)


class JobOut(BaseModel):
    id: int
    kind: str
    status: Literal["queued", "running", "done", "failed"]
    payload: dict[str, Any]  # IDs only (documents, sources); never content
    priority: int
    attempts: int
    max_attempts: int
    last_error: str | None
    run_after: datetime
    created_at: datetime
    finished_at: datetime | None


def _out(row: asyncpg.Record) -> JobOut:
    data = dict(row)
    data["payload"] = (
        json.loads(data["payload"]) if isinstance(data["payload"], str) else data["payload"]
    )
    return JobOut(**data)


@router.get("")
async def list_jobs(
    _: Admin,
    conn: Conn,
    status: Literal["waiting", "failed", "recent"] = "waiting",
    source_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[JobOut]:
    """Waiting jobs (queued or running, next first), failed ones, or the most recent of
    any status (newest first; finished jobs are kept 7 days, failed ones 30). With
    `source_id`: only that source's jobs (its sync history, task 2.5)."""
    where = {
        "waiting": "status IN ('queued', 'running')",
        "failed": "status = 'failed'",
        "recent": "true",
    }[status]
    order = "priority DESC, id" if status == "waiting" else "id DESC"
    # Fixed SQL text; the source and the limit are query parameters.
    sql = (
        f"SELECT {COLUMNS} FROM jobs WHERE {where} "  # noqa: S608
        f"AND ($2::text IS NULL OR payload ->> 'source_id' = $2) ORDER BY {order} LIMIT $1"
    )
    rows = await conn.fetch(sql, limit, str(source_id) if source_id else None)
    return [_out(row) for row in rows]


@router.post("/{job_id}/retry")
async def retry_job(job_id: int, admin: Admin, conn: Conn) -> JobOut:
    """Run a failed job again (attempts start from 0)."""
    async with conn.transaction():
        row = await conn.fetchrow("SELECT status FROM jobs WHERE id = $1 FOR UPDATE", job_id)
        if row is None:
            raise NotFound("Job not found.")
        if row["status"] != "failed":
            raise Conflict("Only a failed job can be retried.")
        try:
            async with conn.transaction():
                await conn.execute(
                    "UPDATE jobs SET status = 'queued', attempts = 0, run_after = now(), "
                    "finished_at = NULL, locked_by = NULL, locked_at = NULL WHERE id = $1",
                    job_id,
                )
        except asyncpg.UniqueViolationError:
            raise Conflict("The same job is already waiting or running.") from None
        await conn.execute(f"NOTIFY {CHANNEL}")
        await audit.write(conn, admin.id, "job.retry", target=f"job:{job_id}")
        updated = await conn.fetchrow(f"SELECT {COLUMNS} FROM jobs WHERE id = $1", job_id)  # noqa: S608
    return _out(updated)
