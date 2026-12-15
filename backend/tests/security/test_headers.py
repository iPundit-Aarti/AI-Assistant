"""Task 11.2 Check (DESIGN §19.1): security headers and Content-Security-Policy on every
response. No database: the app is used without its lifespan."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from lumen import app as app_module
from lumen.api.headers import API_CONTENT_SECURITY_POLICY, SecurityHeaders
from lumen.app import CONTENT_SECURITY_POLICY, create_app
from lumen.config import Settings

BASE_URL = "http://127.0.0.1:8600"
EVERY_RESPONSE = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
}


def client(public_url: str = BASE_URL) -> TestClient:
    settings = Settings.model_validate({"server": {"public_url": public_url}})
    return TestClient(create_app(settings, start_worker=False), base_url=BASE_URL)


def test_api_answers_carry_the_security_headers(lumen_home: Path) -> None:
    response = client().get("/api/no-such-thing")
    assert response.status_code == 404
    for name, value in EVERY_RESPONSE.items():
        assert response.headers[name] == value, name
    # JSON is never a page: it may load and run nothing, and nobody keeps a copy.
    assert response.headers["content-security-policy"] == API_CONTENT_SECURITY_POLICY
    assert response.headers["cache-control"] == "no-store"
    assert "strict-transport-security" not in response.headers  # plain HTTP here


def test_pages_keep_their_own_policy(
    lumen_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text(
        '<html><head><base href="/" /></head><body></body></html>', encoding="utf-8"
    )
    monkeypatch.setattr(app_module, "WEB_ROOT", web)
    response = client().get("/portal")
    assert response.status_code == 200
    assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert "frame-ancestors 'none'" in CONTENT_SECURITY_POLICY
    assert response.headers["cache-control"] == "no-cache"
    for name, value in EVERY_RESPONSE.items():
        assert response.headers[name] == value, name


def test_https_installs_ask_browsers_to_stay_on_https(lumen_home: Path) -> None:
    response = client("https://lumen.example.com").get("/api/no-such-thing")
    # One year; not the subdomains, which may be other people's sites.
    assert response.headers["strict-transport-security"] == "max-age=31536000"


def test_a_header_the_endpoint_set_is_never_replaced() -> None:
    async def stream(_: Request) -> Response:
        return Response("data: x\n\n", headers={"Cache-Control": "no-cache"})

    async def plain(_: Request) -> Response:
        return JSONResponse({})

    inner = Starlette(routes=[Route("/api/stream", stream), Route("/api/plain", plain)])
    test = TestClient(SecurityHeaders(inner, https=False))
    assert test.get("/api/stream").headers["cache-control"] == "no-cache"
    assert test.get("/api/plain").headers["cache-control"] == "no-store"
    assert test.get("/api/stream").headers.get_list("cache-control") == ["no-cache"]
