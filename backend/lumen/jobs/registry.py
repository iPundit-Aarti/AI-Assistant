"""Job handlers by kind: `@job("process_document")` (DESIGN §7)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import asyncpg

from lumen.config import Settings
from lumen.jobs.queue import Job


@dataclass(frozen=True)
class JobContext:
    """What a handler gets besides the payload: the settings, the worker's connection pool
    (as `lumen_worker`) and the job itself (for its attempt count)."""

    settings: Settings
    db: asyncpg.Pool
    job: Job

    @property
    def last_attempt(self) -> bool:
        """True if a failure now ends the job as `failed`."""
        return self.job.attempts >= self.job.max_attempts


Handler = Callable[[dict[str, Any], JobContext], Awaitable[None]]

# DESIGN §7: concurrency per kind; process_document follows the settings.
DEFAULT_CONCURRENCY = {"sync_connector": 2, "embed": 4}
OTHER_CONCURRENCY = 2


@dataclass(frozen=True)
class JobHandler:
    """The function that runs one kind of job, and how many may run at once."""

    kind: str
    run: Handler
    concurrency: int | None  # None: the default for this kind


HANDLERS: dict[str, JobHandler] = {}


def job(kind: str, concurrency: int | None = None) -> Callable[[Handler], Handler]:
    """Register an async function as the handler for `kind`."""

    def wrap(function: Handler) -> Handler:
        if kind in HANDLERS:
            raise ValueError(f"a handler for job kind {kind!r} is already registered")
        HANDLERS[kind] = JobHandler(kind, function, concurrency)
        return function

    return wrap


def default_concurrency(kind: str, settings: Settings) -> int:
    """How many jobs of this kind one worker runs at once."""
    if kind == "process_document":
        return settings.jobs.process_document_workers
    return DEFAULT_CONCURRENCY.get(kind, OTHER_CONCURRENCY)
