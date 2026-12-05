"""`GET /api/live`: the live-updates WebSocket (task 10.1, DESIGN §15.4). Security critical.

Signed in by the session cookie (the widget token comes with task 7.2). A browser on
another site is refused (its `Origin` must be this server). While open, the session is
checked again every `SESSION_CHECK_SECONDS`; when it ends, the socket is closed.

The browser sends small JSON requests and gets a reply to each:

    subscribe, conversation_id    → subscribed, conversation_id
    unsubscribe, conversation_id  → unsubscribed, conversation_id
    subscribe, queue: true        → subscribed, queue: true (agents only)
    ping                          → pong

(`{"type": "subscribe", "conversation_id": "…"}` and so on.)

Refusals are `{"type": "error", "code": "not_found" | "agents_only" | "bad_request" |
"too_many" | "unavailable"}`; someone else's conversation is `not_found`, like in the
REST API. Events (`message.new`, `conversation.state`, `queue.changed`) come from the hub.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from typing import Any
from urllib.parse import urlsplit

import asyncpg
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from lumen.auth.sessions import COOKIE, SignedIn, load_session, session_is_valid
from lumen.config import Settings
from lumen.handover.live import (
    MAX_SUBSCRIPTIONS,
    Hub,
    Subscriber,
    conversation_access,
    may_follow,
)

router = APIRouter(prefix="/api", tags=["live"])

POLICY_VIOLATION = 1008  # WebSocket close code: not signed in, another site, session ended
SESSION_CHECK_SECONDS = 60.0
READY_SECONDS = 5.0  # how long a subscription waits for the hub to be listening
MAX_REQUEST_CHARACTERS = 1000


def origin_allowed(origin: str | None, host: str | None, settings: Settings) -> bool:
    """No `Origin` (not a browser), or this server: the request's own host or the public
    URL's. Blocks other sites from using a signed-in person's cookie."""
    if origin is None:
        return True
    netloc = urlsplit(origin).netloc.lower()
    allowed = {urlsplit(settings.server.public_url).netloc.lower()}
    if host:
        allowed.add(host.lower())
    return bool(netloc) and netloc in allowed


@router.websocket("/live")
async def live(websocket: WebSocket) -> None:
    """Live updates for the signed-in person (see the module docstring)."""
    settings: Settings = websocket.app.state.settings
    pool: asyncpg.Pool = websocket.app.state.db
    hub: Hub = websocket.app.state.live
    if not origin_allowed(websocket.headers.get("origin"), websocket.headers.get("host"), settings):
        await websocket.close(code=POLICY_VIOLATION)
        return
    token = websocket.cookies.get(COOKIE)
    user: SignedIn | None = None
    is_agent = False
    if token:
        async with pool.acquire() as conn:
            user = await load_session(conn, token, settings)
            if user is not None:
                is_agent = bool(
                    await conn.fetchval("SELECT is_agent FROM users WHERE id = $1", user.id)
                )
    if user is None:
        await websocket.close(code=POLICY_VIOLATION)
        return

    await websocket.accept()
    subscriber = Subscriber(user.id, is_agent, websocket.send_json)
    hub.add(subscriber)
    checker = asyncio.create_task(_close_when_session_ends(websocket, pool, user, settings))
    try:
        while True:
            text = await websocket.receive_text()
            reply = await _answer(text, subscriber, pool, hub)
            await subscriber.send(reply)
    except WebSocketDisconnect:
        pass
    except RuntimeError:  # the session check already closed the socket
        pass
    finally:
        hub.remove(subscriber)
        checker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await checker


async def _close_when_session_ends(
    websocket: WebSocket, pool: asyncpg.Pool, user: SignedIn, settings: Settings
) -> None:
    while True:
        await asyncio.sleep(SESSION_CHECK_SECONDS)
        async with pool.acquire() as conn:
            if not await session_is_valid(conn, user.session_id, settings):
                await websocket.close(code=POLICY_VIOLATION)
                return


def _error(code: str, **extra: Any) -> dict[str, Any]:
    return {"type": "error", "code": code, **extra}


async def _answer(
    text: str, subscriber: Subscriber, pool: asyncpg.Pool, hub: Hub
) -> dict[str, Any]:
    """The reply to one request from the browser."""
    try:
        request = json.loads(text) if len(text) <= MAX_REQUEST_CHARACTERS else None
    except json.JSONDecodeError:
        request = None
    if not isinstance(request, dict):
        return _error("bad_request")
    kind = request.get("type")
    if kind == "ping":
        return {"type": "pong"}
    if kind not in ("subscribe", "unsubscribe"):
        return _error("bad_request")
    if request.get("queue") is True:
        if not subscriber.is_agent:
            return _error("agents_only")
        if kind == "subscribe" and not await _listening(hub):
            return _error("unavailable")
        subscriber.queue = kind == "subscribe"
        return {"type": f"{kind}d", "queue": True}
    try:
        conversation_id = uuid.UUID(str(request.get("conversation_id")))
    except ValueError:
        return _error("bad_request")
    shown = str(conversation_id)
    if kind == "unsubscribe":
        subscriber.conversations.discard(conversation_id)
        return {"type": "unsubscribed", "conversation_id": shown}
    if len(subscriber.conversations) >= MAX_SUBSCRIPTIONS:
        return _error("too_many", conversation_id=shown)
    async with pool.acquire() as conn:
        access = await conversation_access(conn, conversation_id)
    if access is None or not may_follow(access, subscriber.user_id, subscriber.is_agent):
        return _error("not_found", conversation_id=shown)
    if not await _listening(hub):
        return _error("unavailable", conversation_id=shown)
    subscriber.conversations.add(conversation_id)
    return {"type": "subscribed", "conversation_id": shown}


async def _listening(hub: Hub) -> bool:
    """Wait until the hub listens, so "subscribed" means no later event is missed."""
    try:
        await asyncio.wait_for(hub.ready.wait(), READY_SECONDS)
    except TimeoutError:
        return False
    return True
