"""A process pool for CPU-heavy work (Docling, Presidio), so the event loop stays free
(DESIGN §7, AGENTS.md). Handlers call `await run_in_process(function, *args)`.

Harmful files must not stop the worker (DESIGN §19.1: parsing in a separate process with
memory and time limits):
- a call that runs longer than its time limit stops the pool's processes
  (`ProcessingTimeout`); the next call starts a new pool;
- a pool process that dies (out of memory, a crash in a parser) is replaced
  (`WorkerProcessCrashed`) instead of leaving a broken pool behind;
- on Linux each pool process may use at most `memory_mb` of memory; past that the
  call raises MemoryError instead of the system killing processes.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from typing import Any

import structlog

from lumen.errors import LumenError

log = structlog.get_logger(__name__)

_pool: ProcessPoolExecutor | None = None
_size: int = max(1, (os.cpu_count() or 2) - 1)
_memory_mb: int = 0  # 0: no limit


class WorkerProcessCrashed(LumenError):
    """A pool process stopped unexpectedly; the pool was replaced. Worth trying again."""

    code = "worker_process_crashed"


class ProcessingTimeout(LumenError):
    """A call ran past its time limit; its process was stopped. Trying again won't help."""

    code = "processing_timeout"


def configure(max_workers: int, memory_mb: int = 0) -> None:
    """Set the pool size (`jobs.process_document_workers`) and the memory limit per
    process in MB (`jobs.process_memory_mb`, Linux only, 0 = none) before first use."""
    global _size, _memory_mb  # noqa: PLW0603 (one pool per process)
    _size = max(1, max_workers)
    _memory_mb = max(0, memory_mb)


def _limit_memory(memory_mb: int) -> None:
    """Pool process start-up: cap this process's data memory (Linux)."""
    if memory_mb and sys.platform == "linux":
        import resource  # noqa: PLC0415 (Unix only)

        limit = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_DATA, (limit, limit))


def _get() -> ProcessPoolExecutor:
    global _pool  # noqa: PLW0603
    if _pool is None:
        # "spawn" on every platform: the same behaviour as Windows, and no forked event loops.
        _pool = ProcessPoolExecutor(
            max_workers=_size,
            mp_context=get_context("spawn"),
            initializer=_limit_memory,
            initargs=(_memory_mb,),
        )
    return _pool


def _discard(executor: ProcessPoolExecutor, *, stop_processes: bool) -> None:
    """Forget `executor` (the next call starts a new pool) and, if asked, stop its
    processes: a stuck call can't be cancelled any other way."""
    global _pool  # noqa: PLW0603
    if _pool is executor:
        _pool = None
    if stop_processes:
        # ProcessPoolExecutor has no public way to stop a running call.
        for process in list(getattr(executor, "_processes", {}).values()):
            process.terminate()
    executor.shutdown(wait=False, cancel_futures=True)


async def run_in_process[T](
    function: Callable[..., T], *args: Any, time_limit: float | None = None
) -> T:
    """Run a module-level function in the pool and wait for its result, at most
    `time_limit` seconds."""
    executor = _get()
    future = asyncio.get_running_loop().run_in_executor(executor, function, *args)
    try:
        return await asyncio.wait_for(future, time_limit)
    except TimeoutError:
        log.warning("pool_call_timed_out", function=function.__name__, seconds=time_limit)
        _discard(executor, stop_processes=True)
        raise ProcessingTimeout(f"took longer than {time_limit:.0f} seconds") from None
    except BrokenProcessPool:
        log.warning("pool_process_crashed", function=function.__name__)
        _discard(executor, stop_processes=False)
        raise WorkerProcessCrashed(
            "the process reading the file stopped unexpectedly (out of memory?)"
        ) from None


def shut_down() -> None:
    """Stop the pool's processes (the next call starts a new pool)."""
    global _pool  # noqa: PLW0603
    if _pool is not None:
        _pool.shutdown(wait=True, cancel_futures=True)
        _pool = None
