"""Deciding access again after the rules change (DESIGN §6.3): access rules, a source's
default access or access mode, or a document's override. Each document's `access` and
its chunks' `access` change in ONE transaction (§6.3: never one without the other).

Security critical: until this runs, existing chunks keep the old access, so every
change to rules or defaults queues it at once (task 2.2).
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import structlog

from lumen.access.decide import decide_access
from lumen.jobs import queue
from lumen.jobs.registry import JobContext, job

log = structlog.get_logger(__name__)

PRIORITY = 20  # before document processing: access changes must not wait behind a big import


async def update_document_access(conn: asyncpg.Connection, document_id: uuid.UUID) -> list[str]:
    """Decide one document's access again and write it to the document and its chunks."""
    async with conn.transaction():
        await conn.execute("SELECT 1 FROM documents WHERE id = $1 FOR UPDATE", document_id)
        access = await decide_access(conn, document_id)
        await conn.execute("UPDATE documents SET access = $2 WHERE id = $1", document_id, access)
        await conn.execute(
            "UPDATE chunks SET access = $2 WHERE document_id = $1", document_id, access
        )
    return access


async def queue_source_access(conn: asyncpg.Connection, source_id: uuid.UUID) -> None:
    """Ask the worker to decide the access of every document in a source again. If a run
    is already going, a second one is queued, so a change made meanwhile is never missed."""
    key = f"update_access:{source_id}"
    payload = {"source_id": str(source_id)}
    if await queue.enqueue(conn, "update_access", payload, priority=PRIORITY, unique_key=key):
        return
    running = await conn.fetchval(
        "SELECT EXISTS (SELECT FROM jobs WHERE unique_key = $1 AND status = 'running')", key
    )
    if running:
        await queue.enqueue(
            conn, "update_access", payload, priority=PRIORITY, unique_key=f"{key}:again"
        )


@job("update_access")
async def update_access(payload: dict[str, Any], ctx: JobContext) -> None:
    """Every document of the source, one transaction per document."""
    source_id = uuid.UUID(payload["source_id"])
    async with ctx.db.acquire() as conn:
        ids = [
            row["id"]
            for row in await conn.fetch(
                "SELECT id FROM documents WHERE connector_id = $1 AND status <> 'deleted'",
                source_id,
            )
        ]
        for document_id in ids:
            await update_document_access(conn, document_id)
    log.info("access_updated", source=str(source_id), documents=len(ids))
