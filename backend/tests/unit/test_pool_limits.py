"""Harmful files must not stop the worker (task 1.10 fixes; DESIGN §19.1): a stuck call
is stopped at its time limit, a crashed process is replaced, memory is capped on Linux,
and decrypted copies left by a killed worker are removed."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from lumen.config import Settings
from lumen.ingest.process import WORK_FOLDER, on_worker_start
from lumen.jobs import pool


def crash() -> None:
    """Dies like a parser killed for using too much memory."""
    os._exit(1)


def sleep_for(seconds: float) -> str:
    time.sleep(seconds)
    return "woke"


def allocate(megabytes: int) -> int:
    return len(bytearray(megabytes * 1024 * 1024))


def square(number: int) -> int:
    return number * number


@pytest.fixture(autouse=True)
def fresh_pool() -> Iterator[None]:
    pool.shut_down()
    pool.configure(1)
    yield
    pool.shut_down()
    pool.configure(1)


def test_a_crashed_process_is_replaced() -> None:
    async def scenario() -> int:
        with pytest.raises(pool.WorkerProcessCrashed, match="stopped unexpectedly"):
            await pool.run_in_process(crash)
        return await pool.run_in_process(square, 7)  # a new pool works

    assert asyncio.run(scenario()) == 49


def test_a_stuck_call_is_stopped_at_its_time_limit() -> None:
    async def scenario() -> tuple[float, int]:
        start = time.monotonic()
        with pytest.raises(pool.ProcessingTimeout, match="longer than 1 seconds"):
            await pool.run_in_process(sleep_for, 60, time_limit=1)
        waited = time.monotonic() - start
        return waited, await pool.run_in_process(square, 6)

    waited, result = asyncio.run(scenario())
    assert waited < 30  # did not wait for the 60 s call
    assert result == 36


def test_calls_within_the_time_limit_return_normally() -> None:
    assert asyncio.run(pool.run_in_process(sleep_for, 0.1, time_limit=30)) == "woke"


@pytest.mark.skipif(sys.platform != "linux", reason="the memory cap is Linux only")
def test_memory_is_capped_per_process_on_linux() -> None:
    pool.configure(1, memory_mb=500)

    async def scenario() -> int:
        with pytest.raises(MemoryError):
            await pool.run_in_process(allocate, 1500)
        return await pool.run_in_process(allocate, 50)  # small work still runs

    assert asyncio.run(scenario()) == 50 * 1024 * 1024


def test_old_decrypted_copies_are_removed_when_the_worker_starts(tmp_path: Path) -> None:
    settings = Settings.model_validate({"storage": {"files_path": str(tmp_path)}})
    work = tmp_path / WORK_FOLDER
    old, recent = work / "tmpold", work / "tmprecent"
    for folder in (old, recent):
        folder.mkdir(parents=True)
        (folder / "original.pdf").write_bytes(b"plain text of a secret file")
    two_hours_ago = time.time() - 2 * 3600
    os.utime(old, (two_hours_ago, two_hours_ago))
    on_worker_start(settings)
    assert not old.exists()
    assert recent.exists()  # may belong to a worker that is reading it right now


def test_starting_without_a_work_folder_is_fine(tmp_path: Path) -> None:
    on_worker_start(Settings.model_validate({"storage": {"files_path": str(tmp_path)}}))
