"""A process pool for CPU-heavy work (Docling, Presidio), so the event loop stays free
(DESIGN §7, AGENTS.md). Handlers call `await run_in_process(function, *args)`.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from typing import Any

_pool: ProcessPoolExecutor | None = None
_size: int = max(1, (os.cpu_count() or 2) - 1)


def configure(max_workers: int) -> None:
    """Set the pool size (`jobs.process_document_workers`) before first use."""
    global _size  # noqa: PLW0603 (one pool per process)
    _size = max(1, max_workers)


def _get() -> ProcessPoolExecutor:
    global _pool  # noqa: PLW0603
    if _pool is None:
        # "spawn" on every platform: the same behaviour as Windows, and no forked event loops.
        _pool = ProcessPoolExecutor(max_workers=_size, mp_context=get_context("spawn"))
    return _pool


async def run_in_process[T](function: Callable[..., T], *args: Any) -> T:
    """Run a module-level function in the pool and wait for its result."""
    return await asyncio.get_running_loop().run_in_executor(_get(), function, *args)


def shut_down() -> None:
    """Stop the pool's processes (the next call starts a new pool)."""
    global _pool  # noqa: PLW0603
    if _pool is not None:
        _pool.shutdown(wait=True, cancel_futures=True)
        _pool = None
