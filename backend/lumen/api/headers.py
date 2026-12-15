"""Security headers on every HTTP response (task 11.2, DESIGN §19.1). Security critical.

- Every response: browsers don't guess content types (`nosniff`), no other site may frame
  Lumen (`X-Frame-Options`; pages also have CSP `frame-ancestors 'none'`), no address is
  sent to other sites as the referrer, and no page may use the camera, microphone or
  location.
- API responses (`/api/...`): a Content-Security-Policy that allows nothing (JSON is never
  a page) and `Cache-Control: no-store` (answers and documents are personal: browsers and
  proxies keep no copy).
- Pages and the widget's files keep the policy `serve_frontend` gives them
  (`CONTENT_SECURITY_POLICY` in `lumen.app`).
- With an `https://` public URL, `Strict-Transport-Security` for one year (not for
  subdomains, which may be other people's sites).

A header the response already has is never replaced (the answer stream says
`Cache-Control: no-cache`). Responses to cross-site preflights (`WidgetCors`) get the
headers too, as this middleware is added last (it runs first).
"""

from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

API_CONTENT_SECURITY_POLICY = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
EVERY_RESPONSE = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)
API_RESPONSE = (
    (b"content-security-policy", API_CONTENT_SECURITY_POLICY.encode()),
    (b"cache-control", b"no-store"),
)
HTTPS_ONLY = (b"strict-transport-security", b"max-age=31536000")


def is_api_path(path: str) -> bool:
    """True for the JSON API (and its streams), as opposed to pages and files."""
    return path == "/api" or path.startswith("/api/")


class SecurityHeaders:
    """ASGI middleware adding the security headers (see the module docstring)."""

    def __init__(self, app: ASGIApp, *, https: bool) -> None:
        self.app = app
        self.https = https

    def headers_for(self, path: str) -> list[tuple[bytes, bytes]]:
        """The headers a response to `path` gets, unless it has them already."""
        headers = list(EVERY_RESPONSE)
        if self.https:
            headers.append(HTTPS_ONLY)
        if is_api_path(path):
            headers.extend(API_RESPONSE)
        return headers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        extra = self.headers_for(scope["path"])

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {key.lower() for key, _ in headers}
                headers.extend((key, value) for key, value in extra if key not in present)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
