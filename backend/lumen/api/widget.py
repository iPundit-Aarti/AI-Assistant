"""`POST /api/widget/session` (task 7.2, DESIGN §16.2, §18). Security critical.

The widget sends the host app's token (or nothing, for an anonymous visitor) and gets a
30-minute widget session token, which it sends as `Authorization: Bearer …` on every call
(decided by the developer, 2026-12-05). The widget renews it by signing in again before
it ends; an anonymous visitor's renewal sends its current session token too, so it keeps
its conversations. The checks are in `lumen.auth.widgets`.

Sign-ins are limited (task 11.2, `security.widget_sign_ins_per_minute`): per person and
widget for host tokens (behind the company portal's bridge every employee comes from one
address), per address and widget for anonymous visitors (each one gets a new hidden
account). Over the limit: 429 `too_many_sign_ins` with `Retry-After`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from lumen import audit
from lumen.api.deps import db_connection, settings_of
from lumen.auth.limits import take
from lumen.auth.sessions import WIDGET_SESSION, create_widget_session, load_session
from lumen.auth.widgets import (
    WidgetSignInRefused,
    apply_designation,
    check_origin,
    load_widget,
    new_visitor,
    person_for,
    read_host_token,
    use_jti,
)
from lumen.crypto.box import load_box
from lumen.errors import LumenError

router = APIRouter(prefix="/api/widget", tags=["widget"])
Conn = Annotated[asyncpg.Connection, Depends(db_connection)]
MAX_TOKEN = 4096


class TooManySignIns(LumenError):
    """More widget sign-ins than `security.widget_sign_ins_per_minute` allows."""

    code = "too_many_sign_ins"
    status = 429

    def __init__(self, seconds: int) -> None:
        super().__init__(
            f"Too many sign-ins. Please try again in {seconds} seconds.", {"retry_after": seconds}
        )
        self.headers = {"Retry-After": str(seconds)}


class WidgetSessionIn(BaseModel):
    # Any text: a host page with a mistyped ID gets "this widget doesn't exist", not a
    # validation error the widget can't explain.
    widget_id: str = Field(max_length=64)
    # The host app's signed token; left out for an anonymous visitor.
    token: str | None = Field(default=None, min_length=1, max_length=MAX_TOKEN)


class WidgetSessionOut(BaseModel):
    """The session token (send as `Authorization: Bearer …`) and how long it lasts."""

    token: str
    expires_in: int  # seconds
    anonymous: bool
    display_name: str | None


@router.post("/session", status_code=201, response_model=WidgetSessionOut)
async def start_session(body: WidgetSessionIn, request: Request, conn: Conn) -> WidgetSessionOut:
    """Sign in to a widget with the host app's token, or as an anonymous visitor."""
    settings = settings_of(request)
    async with conn.transaction():
        widget_id = _uuid_or_none(body.widget_id)
        widget = await load_widget(conn, widget_id) if widget_id else None
        if widget is None:
            raise WidgetSignInRefused("This widget doesn't exist.", {"reason": "widget"})
        site = check_origin(widget, request.headers.get("origin"))
        created = False
        if body.token is not None:
            box = await load_box(conn, settings)
            secret = box.decrypt("secrets", widget.signing_secret_enc).decode("utf-8")
            claims = read_host_token(body.token, widget, secret)
            _limit(request, f"{widget.id}:person:{claims.email.lower()}")
            await use_jti(conn, widget.id, claims.jti)
            user_id, display_name, created = await person_for(conn, widget, claims)
            await apply_designation(conn, widget, claims, user_id)
            anonymous = False
        elif widget.allow_anonymous:
            _limit(request, f"{widget.id}:address:{_address(request)}")
            user_id = await _earlier_visitor(request, conn, widget.id, site) or await new_visitor(
                conn
            )
            display_name, anonymous = None, True
        else:
            raise WidgetSignInRefused(
                "This widget needs the host app to sign you in.", {"reason": "anonymous_off"}
            )
        token = await create_widget_session(conn, user_id, widget.id, site)
        await audit.write(
            conn,
            user_id,
            "widget.session",
            target=f"widget:{widget.id}",
            details={"anonymous": anonymous, "created_user": created},
        )
    return WidgetSessionOut(
        token=token,
        expires_in=int(WIDGET_SESSION.total_seconds()),
        anonymous=anonymous,
        display_name=display_name,
    )


async def _earlier_visitor(
    request: Request, conn: asyncpg.Connection, widget_id: uuid.UUID, site: str
) -> uuid.UUID | None:
    """The visitor account of the anonymous session being renewed (same widget and site),
    or None."""
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    earlier = await load_session(conn, token.strip(), settings_of(request), kind="widget")
    if earlier and earlier.anonymous and earlier.widget_id == widget_id and earlier.origin == site:
        return earlier.id
    return None


def _limit(request: Request, key: str) -> None:
    """Count one sign-in for `key`; TooManySignIns when over the limit."""
    if seconds := take(request.app.state.widget_sign_in_limits, key):
        raise TooManySignIns(seconds)


def _address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _uuid_or_none(text: str) -> uuid.UUID | None:
    """The widget ID as a UUID, or None when it isn't one (no widget has that ID)."""
    try:
        return uuid.UUID(text)
    except ValueError:
        return None
