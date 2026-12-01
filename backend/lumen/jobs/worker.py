"""The background worker loop. `lumen serve` runs it next to the web app (DESIGN §2).

For now it only stays alive until it is told to stop: the job queue arrives in
task 1.2, which fills in the loop body.
"""

from __future__ import annotations

import asyncio
import contextlib

import structlog

from lumen.config import Settings

log = structlog.get_logger(__name__)


async def run_worker(settings: Settings, stop: asyncio.Event, poll_seconds: float = 5.0) -> None:
    """Run until `stop` is set, waking every `poll_seconds` (where jobs will be picked up)."""
    log.info("worker_started", workers=settings.jobs.process_document_workers)
    while not stop.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
    log.info("worker_stopped")
