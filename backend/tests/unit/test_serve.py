"""The web app and `lumen serve` (task 0.6): /healthz, /readyz, the worker loop."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from lumen import app as app_module
from lumen.app import create_app
from lumen.config import Settings
from lumen.db.health import DatabaseStatus
from lumen.jobs import worker


def ready_db(**overrides: object) -> DatabaseStatus:
    values: dict[str, object] = {
        "reachable": True,
        "postgres_version": "16.4",
        "pgvector_version": "0.8.0",
        "error": None,
    }
    values.update(overrides)
    return DatabaseStatus(**values)  # type: ignore[arg-type]


def test_check_healthz_is_ok() -> None:
    """The Check: GET /healthz -> {"status": "ok"}."""
    with TestClient(create_app(Settings())) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_when_the_database_is_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(settings: Settings) -> DatabaseStatus:
        return ready_db()

    monkeypatch.setattr(app_module, "database_status", fake)
    with TestClient(create_app(Settings())) as client:
        response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok"}}


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (ready_db(reachable=False, error="connection refused"), "not reachable"),
        (ready_db(pgvector_version=None), "pgvector is not installed"),
        (ready_db(pgvector_version="0.6.2"), "pgvector 0.6.2 is too old"),
    ],
)
def test_readyz_says_why_it_is_not_ready(
    monkeypatch: pytest.MonkeyPatch, status: DatabaseStatus, message: str
) -> None:
    async def fake(settings: Settings) -> DatabaseStatus:
        return status

    monkeypatch.setattr(app_module, "database_status", fake)
    with TestClient(create_app(Settings())) as client:
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert message in response.json()["checks"]["database"]


def test_readyz_never_shows_a_password(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(settings: Settings) -> DatabaseStatus:
        return ready_db(reachable=False, error="could not connect to postgresql://u:hunter2@db/x")

    monkeypatch.setattr(app_module, "database_status", fake)
    with TestClient(create_app(Settings())) as client:
        body = client.get("/readyz").text
    assert "hunter2" not in body


def test_worker_loop_runs_while_the_app_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    real = worker.run_worker

    async def tracking(settings: Settings, stop: asyncio.Event, poll_seconds: float = 0.01) -> None:
        events.append("started")
        await real(settings, stop, poll_seconds=0.01)
        events.append("stopped")

    monkeypatch.setattr(app_module, "run_worker", tracking)
    with TestClient(create_app(Settings())) as client:
        client.get("/healthz")
        assert events == ["started"]
    assert events == ["started", "stopped"]


def test_database_status_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreachable database is a status, not a crash."""
    settings = Settings.model_validate(
        {"database": {"url": "postgresql+asyncpg://nobody@127.0.0.1:1/none"}}
    )
    status = asyncio.run(app_module.database_status(settings))
    assert status.reachable is False
    assert status.error
