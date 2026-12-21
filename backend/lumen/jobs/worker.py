"""The background worker loop (DESIGN §7). `lumen worker` runs it alone; `lumen serve`
runs it next to the web app.

Each round: take a ready job of a kind with a free slot and run its handler; when
there is nothing to do, wait for a NOTIFY or the poll interval. Regularly: put jobs
of crashed workers back in the queue, enqueue due schedules, delete old jobs.
Connects as `lumen_worker` (database.worker_url). Without a database it keeps
retrying quietly, so the web app still starts.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import os
import socket
import uuid
from dataclasses import dataclass, replace

import asyncpg
import structlog

from lumen import audit
from lumen.config import Settings
from lumen.db.health import dsn_for
from lumen.jobs import pool, queue, scheduler
from lumen.jobs.registry import HANDLERS, JobContext, default_concurrency
from lumen.log import redact_personal, redact_text

log = structlog.get_logger(__name__)

# Modules whose @job handlers the worker runs; importing one registers its handlers.
JOB_MODULES = (
    "lumen.ingest.process",
    "lumen.ingest.reembed",
    "lumen.ingest.delete",
    "lumen.ingest.reaccess",
    "lumen.ingest.sync",
    "lumen.chat.files",
    "lumen.jobs.source_archives",
    "lumen.llm.ollama",
    "lumen.memory.extract",
    "lumen.memory.expiry",
)


@dataclass(frozen=True)
class WorkerOptions:
    """Timings (DESIGN §7). Tests shorten them."""

    poll_seconds: float = 2.0  # fallback when no NOTIFY arrives
    backoff_seconds: float = 15.0  # first retry wait; doubles each time
    stale_after_seconds: float = 15 * 60  # a running job locked this long is put back
    housekeeping_seconds: float = 30.0  # stale recovery and schedules
    clean_up_seconds: float = 60 * 60  # deleting old jobs
    reconnect_seconds: float = 5.0  # waiting for the database


async def _wait(event: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(event.wait(), timeout=seconds)


async def run_worker(
    settings: Settings,
    stop: asyncio.Event,
    poll_seconds: float | None = None,
    *,
    options: WorkerOptions | None = None,
    dsn: str | None = None,
    worker_id: str | None = None,
) -> None:
    """Run jobs until `stop` is set."""
    options = options or WorkerOptions()
    if poll_seconds is not None:
        options = replace(options, poll_seconds=poll_seconds)
    dsn = dsn or dsn_for(settings.database.worker_url, settings)
    worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
    for name in JOB_MODULES:
        module = importlib.import_module(name)
        if hasattr(module, "on_worker_start"):  # tidy-up a job module needs first
            module.on_worker_start(settings)
    pool.configure(settings.jobs.process_document_workers, settings.jobs.process_memory_mb)
    log.info("worker_started", worker=worker_id)
    while not stop.is_set():
        try:
            await _serve(settings, stop, options, dsn, worker_id)
        except (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
            log.warning("worker_database_unavailable", error=type(error).__name__)
            await _wait(stop, options.reconnect_seconds)
    log.info("worker_stopped", worker=worker_id)


async def _wait_for_either(first: asyncio.Event, second: asyncio.Event, seconds: float) -> None:
    """Return when either event is set or after `seconds`, leaving no tasks behind."""
    waiters = [asyncio.create_task(first.wait()), asyncio.create_task(second.wait())]
    try:
        await asyncio.wait(waiters, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()


async def _serve(
    settings: Settings, stop: asyncio.Event, options: WorkerOptions, dsn: str, worker_id: str
) -> None:
    slots = {
        kind: handler.concurrency or default_concurrency(kind, settings)
        for kind, handler in HANDLERS.items()
    }
    semaphores = {kind: asyncio.Semaphore(count) for kind, count in slots.items()}
    size = sum(slots.values()) + 2  # one connection per running job, plus the loop's
    db = await asyncpg.create_pool(dsn, min_size=1, max_size=size, timeout=10)
    listener = await asyncpg.connect(dsn, timeout=10)
    wake = asyncio.Event()
    await listener.add_listener(queue.CHANNEL, lambda *_: wake.set())
    running: set[asyncio.Task[None]] = set()
    loop = asyncio.get_running_loop()
    next_housekeeping = next_clean_up = loop.time()
    try:
        while not stop.is_set():
            if loop.time() >= next_housekeeping:
                async with db.acquire() as conn:
                    await queue.recover_stale(conn, options.stale_after_seconds)
                    await scheduler.tick(conn)
                next_housekeeping = loop.time() + options.housekeeping_seconds
            if loop.time() >= next_clean_up:
                async with db.acquire() as conn:
                    await queue.clean_up(conn)
                    await _expire_source_imports(conn)
                next_clean_up = loop.time() + options.clean_up_seconds

            free = [kind for kind, slots in semaphores.items() if not slots.locked()]
            job = None
            if free:
                async with db.acquire() as conn:
                    job = await queue.take(conn, worker_id, free)
            if job is not None:
                await semaphores[job.kind].acquire()
                task = asyncio.create_task(_run(settings, db, job, semaphores[job.kind], options))
                running.add(task)
                task.add_done_callback(running.discard)
                continue
            wake.clear()
            await _wait_for_either(wake, stop, options.poll_seconds)
    finally:
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        await listener.close()
        await db.close()


async def _expire_source_imports(conn: asyncpg.Connection) -> None:
    """Expire abandoned admin imports and erase their encrypted pending files."""
    expired = await conn.fetch(
        "UPDATE source_import_actions SET status = 'expired', payload_enc = ''::bytea, "
        "file_enc = NULL, updated_at = now() WHERE expires_at <= now() "
        "AND status NOT IN ('complete','cancelled','expired') RETURNING id"
    )
    if expired:
        await conn.execute(
            "DELETE FROM source_import_files WHERE action_id = ANY($1::uuid[])",
            [row["id"] for row in expired],
        )
    for row in expired:
        await audit.write(
            conn,
            None,
            "source_import.expire",
            target=f"source-import-action:{row['id']}",
        )


async def _run(
    settings: Settings,
    db: asyncpg.Pool,
    job: queue.Job,
    slots: asyncio.Semaphore,
    options: WorkerOptions,
) -> None:
    """Run one job's handler and record the result."""
    try:
        if job.kind == "process_document":
            document_id = job.payload.get("document_id")
            if document_id:
                async with db.acquire() as conn:
                    await conn.execute(
                        "UPDATE source_import_files SET status = 'indexing' "
                        "WHERE document_id = $1 AND status = 'waiting'",
                        uuid.UUID(str(document_id)),
                    )
        try:
            await HANDLERS[job.kind].run(job.payload, JobContext(settings, db, job))
        except Exception as error:  # any handler failure is retried or recorded
            # Shown on the portal's Jobs page: no secrets, no personal data (task 11.2).
            message = redact_personal(redact_text(f"{type(error).__name__}: {error}"))
            log.warning(
                "job_failed",
                job=job.id,
                kind=job.kind,
                attempt=job.attempts,
                error=type(error).__name__,
            )
            async with db.acquire() as conn:
                await queue.fail(conn, job, message, options.backoff_seconds)
                if job.kind == "process_document":
                    await _sync_source_import_file_status(conn, job.payload)
        else:
            async with db.acquire() as conn:
                await queue.complete(conn, job.id)
                if job.kind == "process_document":
                    await _sync_source_import_file_status(conn, job.payload)
    finally:
        slots.release()


async def _sync_source_import_file_status(
    conn: asyncpg.Connection, payload: dict[str, object]
) -> None:
    document_id = payload.get("document_id")
    if not document_id:
        return
    await conn.execute(
        "UPDATE source_import_files AS f SET status = CASE d.status "
        "WHEN 'indexed' THEN 'indexed' WHEN 'failed' THEN 'failed' "
        "WHEN 'processing' THEN 'indexing' ELSE 'waiting' END "
        "FROM documents AS d WHERE f.document_id = d.id AND d.id = $1 "
        "AND f.status IN ('waiting','indexing')",
        uuid.UUID(str(document_id)),
    )
