"""Cross-site requests from widgets (task 7.2, DESIGN §16.2). Security critical.

A widget runs on another site and calls Lumen from there, which browsers allow only when
Lumen says so (CORS). Lumen says so only:
- for the sites listed in some widget's `allowed_origins` (read from the database, kept
  for 30 seconds, and re-read at once in this process after a widget changes), and
- only for the API the widget uses: widget sign-in, conversations, messages, citations,
  the assistant's names and `/api/me`. The portal, sign-in and everything else stay
  closed to other sites.

No credentials are allowed: widget sessions are bearer tokens, never cookies, so another
site can't use a signed-in person's Lumen cookie. If the database can't be read, no site
is allowed (fail closed).
"""

from __future__ import annotations

import time
from typing import Any

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from lumen.auth.widgets import normalise_origin

log = structlog.get_logger(__name__)

CACHE_SECONDS = 30.0
WIDGET_PREFIXES = (
    "/api/widget/",
    "/api/conversations",
    "/api/messages/",
    "/api/citations/",
)
WIDGET_PATHS = {"/api/assistant", "/api/me"}
ALLOW_METHODS = "GET, POST, PATCH, DELETE"
ALLOW_HEADERS = "Authorization, Content-Type"
MAX_AGE = "600"


def is_widget_path(path: str) -> bool:
    """True for the endpoints a widget may call from another site."""
    return path in WIDGET_PATHS or path.startswith(WIDGET_PREFIXES)


def forget_widget_origins(app: Any) -> None:
    """Read the allowed sites again on the next request (call after a widget changes)."""
    app.state.widget_origins = None


async def allowed_origins(app: Any) -> frozenset[str]:
    """Every widget's allowed sites (cached 30 s; empty if the database can't be read)."""
    cached = getattr(app.state, "widget_origins", None)
    now = time.monotonic()
    if cached is not None and cached[0] > now:
        return frozenset(cached[1])
    try:
        async with app.state.db.acquire() as conn:
            rows = await conn.fetch("SELECT DISTINCT unnest(allowed_origins) AS o FROM widgets")
    except Exception as error:  # noqa: BLE001 (fail closed: no site is allowed)
        log.warning("widget_origins_unreadable", error=type(error).__name__)
        return frozenset()
    origins = frozenset(row["o"] for row in rows)
    app.state.widget_origins = (now + CACHE_SECONDS, origins)
    return origins


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key == name:
            return str(value.decode("latin-1"))
    return None


class WidgetCors:
    """ASGI middleware adding CORS headers for allowed widget sites (see module docs)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_widget_path(scope["path"]):
            await self.app(scope, receive, send)
            return
        origin = _header(scope, b"origin")
        site = normalise_origin(origin)
        if origin is None or site is None or site not in await allowed_origins(scope["app"]):
            await self.app(scope, receive, send)
            return
        cors = [
            (b"access-control-allow-origin", origin.encode("latin-1")),
            (b"vary", b"Origin"),
        ]
        if scope["method"] == "OPTIONS" and _header(scope, b"access-control-request-method"):
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [
                        *cors,
                        (b"access-control-allow-methods", ALLOW_METHODS.encode()),
                        (b"access-control-allow-headers", ALLOW_HEADERS.encode()),
                        (b"access-control-max-age", MAX_AGE.encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() not in (b"access-control-allow-origin", b"vary")
                ]
                message = {**message, "headers": [*headers, *cors]}
            await send(message)

        await self.app(scope, receive, send_with_cors)
