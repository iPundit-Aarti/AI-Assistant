"""Sign-in sessions (DESIGN §5.1, §19.1). Security critical.

The browser holds a random 256-bit token in an `HttpOnly; SameSite=Lax` cookie (also
`Secure`, except for plain http on this machine). The database holds only its sha256.
A session ends after `security.session_hours` (8 h) or `security.idle_minutes` (30 min)
without use, or when its user is no longer active. Each session has its own CSRF token,
which the web app sends in the `X-CSRF-Token` header with every change.

Widget sessions (`kind = 'widget'`, task 7.2, DESIGN §16.2) last 30 minutes and are sent as
`Authorization: Bearer …` instead of a cookie (decided by the developer, 2026-12-05), so
they need no CSRF token: browsers never add that header on their own. Each remembers its
widget and the site that started it. A cookie only ever opens a web session and a bearer
token only a widget session.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import asyncpg

from lumen.config import Settings

COOKIE = "lumen_session"
CSRF_HEADER = "X-CSRF-Token"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
TOUCH_EVERY = timedelta(seconds=60)  # how often last_seen_at is written
WIDGET_SESSION = timedelta(minutes=30)  # §16.2


@dataclass(frozen=True)
class SignedIn:
    """The person behind a valid session."""

    id: uuid.UUID
    email: str
    display_name: str | None
    is_admin: bool
    session_id: str  # the token's hash
    csrf_token: str
    kind: str = "web"  # web | widget
    widget_id: uuid.UUID | None = None  # widget sessions: the widget
    origin: str | None = None  # widget sessions: the site that started it
    anonymous: bool = False  # a widget's anonymous visitor (users.kind)
    is_agent: bool = False  # may answer handovers in the agent console (task 10.3)


def new_token() -> str:
    """A random 256-bit token, URL-safe."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """What the database stores instead of the token."""
    return hashlib.sha256(token.encode()).hexdigest()


def cookie_is_secure(settings: Settings) -> bool:
    """`Secure` cookies everywhere except plain http on this machine (§19.1)."""
    url = urlsplit(settings.server.public_url)
    return not (url.scheme == "http" and (url.hostname or "") in LOCAL_HOSTS)


async def create_session(
    conn: asyncpg.Connection, user_id: uuid.UUID, settings: Settings, kind: str = "web"
) -> tuple[str, str]:
    """Start a session; returns (token for the cookie, CSRF token)."""
    token, csrf = new_token(), new_token()
    await conn.execute(
        "INSERT INTO sessions (id, user_id, kind, expires_at, data) "
        "VALUES ($1, $2, $3, now() + $4::interval, $5::jsonb)",
        hash_token(token),
        user_id,
        kind,
        timedelta(hours=settings.security.session_hours),
        json.dumps({"csrf": csrf}),
    )
    return token, csrf


async def create_widget_session(
    conn: asyncpg.Connection, user_id: uuid.UUID, widget_id: uuid.UUID, origin: str
) -> str:
    """Start a 30-minute widget session for `widget_id` on the site `origin`; returns the
    bearer token (only its hash is stored). Removes widget sessions that have ended: a
    server-side bridge signs in for every question, and nothing else would remove the
    sessions it doesn't use again (pilot fix 2026-12-09; full clean-up is task 11.3)."""
    token = new_token()
    await conn.execute("DELETE FROM sessions WHERE kind = 'widget' AND expires_at < now()")
    await conn.execute(
        "INSERT INTO sessions (id, user_id, kind, expires_at, data) "
        "VALUES ($1, $2, 'widget', now() + $3::interval, $4::jsonb)",
        hash_token(token),
        user_id,
        WIDGET_SESSION,
        json.dumps({"widget_id": str(widget_id), "origin": origin}),
    )
    return token


async def load_session(
    conn: asyncpg.Connection, token: str, settings: Settings, kind: str = "web"
) -> SignedIn | None:
    """The signed-in user for a cookie token (`kind` web) or a widget's bearer token
    (`kind` widget), or None. Expired, idle and orphaned sessions (user suspended or
    deleted, widget deleted) are removed."""
    session_id = hash_token(token)
    row = await conn.fetchrow(
        """
        SELECT s.user_id, s.data, s.last_seen_at, s.expires_at, now() AS now,
               u.email, u.display_name, u.is_admin, u.is_agent, u.status,
               u.kind AS user_kind,
               s.kind <> 'widget' OR EXISTS (
                 SELECT FROM widgets w WHERE w.id::text = s.data->>'widget_id'
               ) AS widget_exists
        FROM sessions s JOIN users u ON u.id = s.user_id
        WHERE s.id = $1 AND s.kind = $2
        """,
        session_id,
        kind,
    )
    if row is None:
        return None
    idle_limit = timedelta(minutes=settings.security.idle_minutes)
    if (
        row["now"] >= row["expires_at"]
        or row["now"] - row["last_seen_at"] > idle_limit
        or row["status"] != "active"
        or not row["widget_exists"]
        or (kind == "web" and row["user_kind"] != "person")
    ):
        await delete_session(conn, session_id)
        return None
    if row["now"] - row["last_seen_at"] > TOUCH_EVERY:
        await conn.execute("UPDATE sessions SET last_seen_at = now() WHERE id = $1", session_id)
    data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
    widget_id = data.get("widget_id")
    return SignedIn(
        id=row["user_id"],
        email=row["email"],
        display_name=row["display_name"],
        is_admin=row["is_admin"],
        session_id=session_id,
        csrf_token=data.get("csrf", ""),
        kind=kind,
        widget_id=uuid.UUID(widget_id) if widget_id else None,
        origin=data.get("origin"),
        anonymous=row["user_kind"] != "person",
        is_agent=row["is_agent"],
    )


async def session_is_valid(conn: asyncpg.Connection, session_id: str, settings: Settings) -> bool:
    """True while the session (by the token's hash) is still in force: not signed out,
    expired or idle, and its user still active. Unlike `load_session` it doesn't count as
    activity, so an open live-updates socket doesn't keep an idle session alive."""
    valid = await conn.fetchval(
        """
        SELECT true FROM sessions s JOIN users u ON u.id = s.user_id
        WHERE s.id = $1 AND u.status = 'active' AND now() < s.expires_at
          AND now() - s.last_seen_at <= $2
        """,
        session_id,
        timedelta(minutes=settings.security.idle_minutes),
    )
    return bool(valid)


async def delete_session(conn: asyncpg.Connection, session_id: str) -> None:
    """End a session (by the token's hash)."""
    await conn.execute("DELETE FROM sessions WHERE id = $1", session_id)


def csrf_matches(signed_in: SignedIn, header: str | None) -> bool:
    """True if the request's CSRF header is this session's token (compared in constant time)."""
    return bool(header) and secrets.compare_digest(signed_in.csrf_token, header or "")


def now_utc() -> datetime:
    """The current time in UTC."""
    return datetime.now(UTC)
