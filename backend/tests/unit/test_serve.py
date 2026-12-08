"""The web app and `lumen serve` (task 0.6): /healthz, /readyz, the worker loop."""

from __future__ import annotations

import asyncio
from pathlib import Path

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


def test_frontend_is_served_with_spa_fallback_and_safe_cache_headers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assets = tmp_path / "assets"
    assets.mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>Lumen</title>")
    (assets / "app-abc123.js").write_text("console.log('portal')")
    monkeypatch.setattr(app_module, "WEB_ROOT", tmp_path, raising=False)

    with TestClient(create_app(Settings(), start_worker=False)) as client:
        root = client.get("/")
        deep_link = client.get("/portal/sources")
        asset = client.get("/assets/app-abc123.js")
        missing_asset = client.get("/assets/missing.js")
        missing_api = client.get("/api/not-a-route")

    assert root.status_code == 200
    assert deep_link.status_code == 200
    assert deep_link.text == root.text
    assert root.headers["cache-control"] == "no-cache"
    assert asset.status_code == 200
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert asset.text == "console.log('portal')"
    assert missing_asset.status_code == 404
    assert missing_api.status_code == 404
    csp = root.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp


def test_the_page_gets_the_base_path_of_the_public_url(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Lumen under the company portal's `/chatbot` (pilot, 2026-12-08): every page of the
    app gets `<base href="/chatbot/">`, so `./assets/...`, the router and the API calls
    stay under the path. At a site's root it stays `/`."""
    page = '<!doctype html><html><head><base href="/" /><script src="./assets/a.js"></script>'
    (tmp_path / "index.html").write_text(page)
    monkeypatch.setattr(app_module, "WEB_ROOT", tmp_path, raising=False)

    prefixed = Settings.model_validate(
        {"server": {"public_url": "https://portal.example/chatbot/"}}
    )
    with TestClient(create_app(prefixed, start_worker=False)) as client:
        deep_link = client.get("/portal/sources")
        index = client.get("/index.html")
    assert '<base href="/chatbot/" />' in deep_link.text
    assert '<base href="/" />' not in deep_link.text
    assert index.text == deep_link.text
    assert deep_link.headers["cache-control"] == "no-cache"
    assert "base-uri 'self'" in deep_link.headers["content-security-policy"]

    with TestClient(create_app(Settings(), start_worker=False)) as client:
        assert '<base href="/" />' in client.get("/chat").text


def test_a_page_without_a_base_tag_gets_one() -> None:
    page = "<!doctype html><html><head><title>Lumen</title></head></html>"
    assert '<head>\n    <base href="/chatbot/" />' in app_module.page_with_base(page, "/chatbot")
    # The path is escaped, never trusted as HTML.
    assert '<base href="/a&quot;b/" />' in app_module.page_with_base(page, '/a"b')
