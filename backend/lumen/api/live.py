"""`GET /api/live`: the live-updates WebSocket (task 10.1, DESIGN §15.4). Security critical.

Two ways to sign in:
- the session cookie, only from this server's own pages (`Origin` must be this server, so
  another site can't use a signed-in person's cookie);
- a widget session (task 7.2; added in task 10.3): browsers can't send an
  `Authorization` header on a WebSocket, and a token in the URL could end up in logs, so
  the first request is `{"type": "auth", "token": "…"}` within `AUTH_SECONDS`; the
  socket's `Origin` must be the site that started the widget session. A cookie never
  counts on a socket from another site.
Anything else closes the socket (1008). While open, the session is checked again every
`SESSION_CHECK_SECONDS`; when it ends, the socket is closed.

The browser sends small JSON requests and gets a reply to each:

    auth, token                   → signed_in (only as the first request, widget only)

    subscribe, conversation_id    → subscribed, conversation_id
    unsubscribe, conversation_id  → unsubscribed, conversation_id
    subscribe, queue: true        → subscribed, queue: true (agents only)
    ping                          → pong

(`{"type": "subscribe", "conversation_id": "…"}` and so on.)

Refusals are `{"type": "error", "code": "not_found" | "agents_only" | "bad_request" |
"too_many" | "unavailable" | "slow_down"}`; someone else's conversation is `not_found`,
like in the REST API. Events (`message.new`, `conversation.state`, `queue.changed`) come
from the hub.

Limits (task 11.2): one person may have `security.live_sockets_per_person` sockets open in
this process; one more is closed at once (1013, try again later; the browser reconnects
later by itself). A socket may send `security.live_requests_per_minute` requests; beyond
that each one gets `slow_down` and is not carried out.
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

from lumen.auth.limits import RateLimit, take
from lumen.auth.sessions import COOKIE, SignedIn, load_session, session_is_valid
from lumen.auth.widgets import normalise_origin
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
TRY_AGAIN_LATER = 1013  # WebSocket close code: this person has too many sockets open
SESSION_CHECK_SECONDS = 60.0
AUTH_SECONDS = 5.0  # how long a socket without a cookie session may take to send `auth`
MAX_TOKEN_CHARACTERS = 200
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
    origin = websocket.headers.get("origin")
    same_site = origin_allowed(origin, websocket.headers.get("host"), settings)
    token = websocket.cookies.get(COOKIE) if same_site else None
    user: SignedIn | None = None
    if token:
        async with pool.acquire() as conn:
            user = await load_session(conn, token, settings)
    await websocket.accept()
    if user is None:
        user = await _widget_sign_in(websocket, pool, settings, origin)
        if user is None:
            with contextlib.suppress(RuntimeError):  # unless the browser already left
                await websocket.close(code=POLICY_VIOLATION)
            return
        await websocket.send_json({"type": "signed_in"})

    most: int = websocket.app.state.live_sockets_per_person
    if most and hub.sockets_of(user.id) >= most:
        with contextlib.suppress(RuntimeError):
            await websocket.close(code=TRY_AGAIN_LATER)
        return
    # Agents use only the web app (a widget session never reaches the agent queue).
    is_agent = user.is_agent and user.kind == "web"
    subscriber = Subscriber(user.id, is_agent, websocket.send_json)
    hub.add(subscriber)
    checker = asyncio.create_task(_close_when_session_ends(websocket, pool, user, settings))
    requests = RateLimit(websocket.app.state.live_requests_per_minute, 60)
    try:
        while True:
            text = await websocket.receive_text()
            if take([requests], "socket"):
                await subscriber.send(_error("slow_down"))
                continue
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


async def _widget_sign_in(
    websocket: WebSocket, pool: asyncpg.Pool, settings: Settings, origin: str | None
) -> SignedIn | None:
    """The widget session named by the first request (`auth`), or None: no such request
    in time, not a valid widget session, or a socket from another site than the one that
    started the session."""
    try:
        text = await asyncio.wait_for(websocket.receive_text(), AUTH_SECONDS)
        request = json.loads(text) if len(text) <= MAX_REQUEST_CHARACTERS else None
    except (TimeoutError, json.JSONDecodeError, WebSocketDisconnect, RuntimeError, KeyError):
        return None
    if not isinstance(request, dict) or request.get("type") != "auth":
        return None
    token = request.get("token")
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_CHARACTERS:
        return None
    async with pool.acquire() as conn:
        user = await load_session(conn, token, settings, kind="widget")
    if user is None or (origin is not None and normalise_origin(origin) != user.origin):
        return None
    return user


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
