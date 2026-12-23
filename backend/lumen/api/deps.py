"""Request dependencies: a database connection, who is signed in, their principals
(`current_context`, DESIGN §6.2), admin-only routes and the CSRF check (DESIGN §19.1).
Security critical.

Routes that change something use `require_user` or `require_admin`: both refuse a
request whose `X-CSRF-Token` header doesn't match the session (GET, HEAD and OPTIONS
change nothing and need no header).

Widget sessions (task 7.2) come as `Authorization: Bearer …` instead of the cookie; they
need no CSRF header (browsers never add that header by themselves), work only from the
site that started them (when the request says where it comes from), and never reach
admin routes, even for an administrator.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

import asyncpg
from fastapi import Depends, Request

from lumen.access.principals import ANONYMOUS, principals_for
from lumen.auth.sessions import COOKIE, CSRF_HEADER, SignedIn, csrf_matches, load_session
from lumen.auth.widgets import normalise_origin
from lumen.config import Settings
from lumen.errors import LumenError

__all__ = [
    "AccessContext",
    "Conflict",
    "NotFound",
    "SignedIn",
    "admin_connection",
    "current_context",
    "db_connection",
    "require_admin",
    "require_user",
    "settings_of",
]

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class NotSignedIn(LumenError):
    code = "not_signed_in"
    status = 401


class AdminOnly(LumenError):
    code = "admin_only"
    status = 403


class CsrfFailed(LumenError):
    code = "csrf_failed"
    status = 403


def settings_of(request: Request) -> Settings:
    """The app's settings."""
    settings: Settings = request.app.state.settings
    return settings


async def db_connection(request: Request) -> AsyncIterator[asyncpg.Connection]:
    """A connection from the app's pool (as `lumen_app`), returned after the request."""
    pool: asyncpg.Pool = request.app.state.db
    async with pool.acquire() as conn:
        yield conn


async def admin_connection(request: Request) -> AsyncIterator[asyncpg.Connection]:
    """A connection as `lumen_admin` (DESIGN §5.6, §6.4): admin screens see every
    document. Only for routes behind `require_admin`."""
    pool: asyncpg.Pool = request.app.state.admin_db
    async with pool.acquire() as conn:
        yield conn


class NotFound(LumenError):
    code = "not_found"
    status = 404


class Conflict(LumenError):
    code = "conflict"
    status = 409


async def current_user(
    request: Request, conn: Annotated[asyncpg.Connection, Depends(db_connection)]
) -> SignedIn | None:
    """The signed-in user, or None (no cookie or bearer token, or the session ended). A
    bearer token is a widget session; a cookie is a web session."""
    bearer = bearer_token(request)
    if bearer is not None:
        user = await load_session(conn, bearer, settings_of(request), kind="widget")
        origin = request.headers.get("origin")
        if user is not None and origin is not None and normalise_origin(origin) != user.origin:
            return None  # a widget session is used only from its own site
        return user
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    return await load_session(conn, token, settings_of(request))


def bearer_token(request: Request) -> str | None:
    """The token of an `Authorization: Bearer …` header, or None."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    return token if scheme.lower() == "bearer" and token else None


async def require_user(
    request: Request, user: Annotated[SignedIn | None, Depends(current_user)]
) -> SignedIn:
    """A signed-in user (401 otherwise); changes also need the CSRF header (403)."""
    if user is None:
        raise NotSignedIn("Please sign in.")
    if (
        user.kind == "web"
        and request.method not in SAFE_METHODS
        and not csrf_matches(user, request.headers.get(CSRF_HEADER))
    ):
        raise CsrfFailed("The request is missing its security token. Reload the page.")
    return user


async def require_admin(user: Annotated[SignedIn, Depends(require_user)]) -> SignedIn:
    """A signed-in administrator in the web app (403 for everyone else, and for widget
    sessions)."""
    if not user.is_admin or user.kind != "web":
        raise AdminOnly("Only administrators can do this.")
    return user


async def require_chat_admin(user: Annotated[SignedIn, Depends(require_user)]) -> SignedIn:
    """An administrator managing sources from the chat: in the web app, or signed in
    through the portal (a widget session; pilot change 2026-12-23). `is_admin` comes from
    Lumen's database on every request, never from the portal's token. Anonymous widget
    visitors are refused. Only for the chat's source routes; the admin portal keeps
    `require_admin` (web only)."""
    if not user.is_admin or user.anonymous or user.kind not in ("web", "widget"):
        raise AdminOnly("Only administrators can do this.")
    return user


@dataclass(frozen=True)
class AccessContext:
    """Who is asking, for reading documents and chunks: pass `principals` and `user_id`
    to `user_session(...)`. Anonymous: no user id, principals `{public}`."""

    user_id: uuid.UUID | None
    principals: frozenset[str]


async def current_context(
    conn: Annotated[asyncpg.Connection, Depends(db_connection)],
    user: Annotated[SignedIn | None, Depends(current_user)],
) -> AccessContext:
    """The person's principals for this request (cached 60 s; empty if suspended or
    deleted, `{public}` if nobody is signed in)."""
    if user is None:
        return AccessContext(user_id=None, principals=ANONYMOUS)
    return AccessContext(user_id=user.id, principals=await principals_for(conn, user.id))
