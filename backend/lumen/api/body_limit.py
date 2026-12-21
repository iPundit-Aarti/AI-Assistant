"""Request size limits (task 11.2, DESIGN §19.1 "Harmful uploads"). Security critical.

Without them a request body is received in full before any check runs: an upload is
spooled to disk by the form parser, so one huge request could fill the disk. Here every
HTTP request has a limit by its path:

- admin uploads (source files and folders, personal data set imports): `max_upload_mb`;
- chat attachments: the largest chat file (§11) plus room for the form around it;
- everything else (JSON): `max_request_mb`.

A request that says it is bigger (`Content-Length`) is refused with 413 before its body
is read. One that says nothing (chunked) is counted while it is read and refused as soon
as it passes the limit. WebSockets are not affected.
"""

from __future__ import annotations

import json
import re

from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from lumen.chat.files import MAX_DOCUMENT_BYTES

MB = 1024 * 1024
FORM_ROOM = MB  # the multipart headers and boundaries around the file
ADMIN_UPLOAD = re.compile(r"^/api/admin/(?:sources/[^/]+/upload|datasets/[^/]+/import)/?$")
CHAT_FILE = re.compile(r"^/api/conversations/[^/]+/files/?$")
CODE = "request_too_large"


def size_text(limit: int) -> str:
    """`2 MB`, `1024 MB`."""
    return f"{limit // MB} MB"


class RequestTooLarge(HTTPException):
    """A request body over its limit (413). An HTTPException, so FastAPI passes it on
    while it reads a form or JSON body instead of turning it into a 400."""

    def __init__(self, limit: int) -> None:
        super().__init__(413, f"The request is too large (limit {size_text(limit)}).")


class BodySizeLimit:
    """ASGI middleware refusing request bodies over their limit (module docstring)."""

    def __init__(self, app: ASGIApp, *, max_request_mb: int, max_upload_mb: int) -> None:
        self.app = app
        self.max_request = max_request_mb * MB
        self.max_upload = max_upload_mb * MB

    def limit_for(self, path: str) -> int:
        """The most bytes a request to `path` may send."""
        if ADMIN_UPLOAD.match(path):
            return self.max_upload
        if CHAT_FILE.match(path):
            return MAX_DOCUMENT_BYTES + FORM_ROOM
        return self.max_request

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.limit_for(scope["path"])
        declared = _content_length(scope)
        if declared is not None and declared > limit:
            await _refuse(send, limit)
            return
        received = 0
        started = False

        async def counted_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise RequestTooLarge(limit)
            return message

        async def watched_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, watched_send)
        except RequestTooLarge:
            # Read outside FastAPI's body parsing (which answers it itself): answer here.
            if started:
                raise
            await _refuse(send, limit)


def _content_length(scope: Scope) -> int | None:
    """The declared body size; a value that isn't a number counts as too big."""
    for key, value in scope.get("headers", []):
        if key.lower() == b"content-length":
            text = value.decode("latin-1").strip()
            return int(text) if text.isdigit() else 1 << 62
    return None


async def _refuse(send: Send, limit: int) -> None:
    """A 413 in the API's error shape (`{"code", "message", "details"}`)."""
    body = json.dumps(
        {
            "code": CODE,
            "message": f"The request is too large (limit {size_text(limit)}).",
            "details": {"limit_mb": limit // MB},
        }
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
