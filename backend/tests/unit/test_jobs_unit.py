"""Job queue pieces that need no database (task 1.2)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from typer.testing import CliRunner

from lumen.cli import app
from lumen.config import Settings
from lumen.jobs import pool, queue, registry


def square(number: int) -> int:
    """Runs in a worker process (must be importable, so it lives at module level)."""
    return number * number


def test_backoff_doubles_from_15_seconds() -> None:
    """DESIGN §7: 15 s, 30 s, 60 s... after the 1st, 2nd, 3rd failed attempt."""
    assert [queue.backoff(attempt, 15) for attempt in (1, 2, 3, 4)] == [15, 30, 60, 120]
    assert queue.backoff(3, 0) == 0


def test_handler_registry() -> None:
    @registry.job("unit_test_kind", concurrency=3)
    async def handler(payload: dict[str, Any], ctx: Any) -> None:
        return None

    try:
        assert registry.HANDLERS["unit_test_kind"].run is handler
        assert registry.HANDLERS["unit_test_kind"].concurrency == 3
        with pytest.raises(ValueError, match="already"):

            @registry.job("unit_test_kind")
            async def other(payload: dict[str, Any], ctx: Any) -> None:
                return None

    finally:
        registry.HANDLERS.pop("unit_test_kind")


def test_default_concurrency_per_kind() -> None:
    """DESIGN §7: process_document follows the settings; embed 4; others 2."""
    settings = Settings.model_validate({"jobs": {"process_document_workers": 3}})
    assert registry.default_concurrency("process_document", settings) == 3
    assert registry.default_concurrency("embed", settings) == 4
    assert registry.default_concurrency("sync_connector", settings) == 2
    assert registry.default_concurrency("anything_else", settings) == 2


def test_cpu_work_runs_in_a_process_pool() -> None:
    async def scenario() -> list[int]:
        try:
            return list(await asyncio.gather(*(pool.run_in_process(square, n) for n in range(4))))
        finally:
            pool.shut_down()

    assert asyncio.run(scenario()) == [0, 1, 4, 9]


def test_worker_command_exists() -> None:
    result = CliRunner().invoke(app, ["worker", "--help"])
    assert result.exit_code == 0
    assert "background worker" in result.output.lower()
