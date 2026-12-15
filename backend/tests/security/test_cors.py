"""Task 11.2 Check (DESIGN §16.2, §19.1 "Stolen widget token", "Session theft"): other
sites may call only the widget's part of the API, only from a widget's allowed site, and
never with cookies. No database: the allowed sites are put in the app's cache."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from lumen.app import create_app
from lumen.config import Settings

SITE = "https://portal.example.com"
OTHER_SITE = "https://other.example.net"


def client(allowed: frozenset[str] | None = frozenset({SITE})) -> TestClient:
    app = create_app(Settings(), start_worker=False)
    if allowed is not None:
        app.state.widget_origins = (time.monotonic() + 3600, allowed)
    return TestClient(app, base_url="http://127.0.0.1:8600")


def preflight(test: TestClient, path: str, origin: str) -> Any:
    return test.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )


def test_a_widget_site_may_call_the_widget_api_without_cookies(lumen_home: Path) -> None:
    response = preflight(client(), "/api/conversations", SITE)
    assert response.status_code == 204
    assert response.headers["access-control-allow-origin"] == SITE
    # Widget sessions are bearer tokens: a person's Lumen cookie never goes cross-site.
    assert "access-control-allow-credentials" not in response.headers
    assert response.headers["access-control-allow-headers"] == "Authorization, Content-Type"
    assert response.headers["x-content-type-options"] == "nosniff"  # headers on preflights too


def test_other_sites_get_no_cors(lumen_home: Path) -> None:
    response = preflight(client(), "/api/conversations", OTHER_SITE)
    assert "access-control-allow-origin" not in response.headers


def test_the_portal_and_sign_in_stay_closed_to_widget_sites(lumen_home: Path) -> None:
    test = client()
    for path in ("/api/auth/login", "/api/admin/sources", "/api/agent/queue"):
        response = preflight(test, path, SITE)
        assert "access-control-allow-origin" not in response.headers, path


def test_no_site_is_allowed_when_the_database_cant_be_read(lumen_home: Path) -> None:
    class Unreadable:
        def acquire(self) -> Any:
            raise OSError("database down")

    test = client(allowed=None)
    test.app.state.db = Unreadable()  # type: ignore[attr-defined]
    response = preflight(test, "/api/conversations", SITE)
    assert "access-control-allow-origin" not in response.headers
