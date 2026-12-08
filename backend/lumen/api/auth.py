"""Sign-in with local accounts (DESIGN §18, §19.2): `POST /api/auth/login`,
`POST /api/auth/logout`, `GET /api/me`. Security critical.

Wrong email and wrong password give the same answer in the same time. After 5 failed
tries a minute (per address and per account), sign-in is refused for the rest of that
minute. Every sign-in, sign-out, failure and block is audited (no passwords, no emails
in the details).
"""

from __future__ import annotations

from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from lumen import audit
from lumen.api.deps import current_user, db_connection, require_user, settings_of
from lumen.auth.limits import LoginLimiter
from lumen.auth.passwords import hash_password, needs_rehash, verify_password
from lumen.auth.sessions import (
    COOKIE,
    SignedIn,
    cookie_is_secure,
    create_session,
    delete_session,
)
from lumen.errors import LumenError

router = APIRouter(prefix="/api", tags=["auth"])


class WrongCredentials(LumenError):
    code = "wrong_credentials"
    status = 401


class TooManyAttempts(LumenError):
    code = "too_many_attempts"
    status = 429

    def __init__(self, seconds: int) -> None:
        super().__init__(
            f"Too many sign-in attempts. Try again in {seconds} seconds.", {"retry_after": seconds}
        )
        self.headers = {"Retry-After": str(seconds)}


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class UserOut(BaseModel):
    id: str
    email: str
    display_name: str | None
    is_admin: bool
    is_agent: bool = False  # the agent console is theirs (task 10.3)


class SessionOut(BaseModel):
    """The signed-in user and the token to send as `X-CSRF-Token` with every change."""

    user: UserOut
    csrf_token: str


def _limiter(request: Request) -> LoginLimiter:
    limiter: LoginLimiter = request.app.state.login_limiter
    return limiter


def _address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/auth/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    conn: Annotated[asyncpg.Connection, Depends(db_connection)],
) -> SessionOut:
    """Sign in with email and password; sets the session cookie."""
    settings, limiter, address = settings_of(request), _limiter(request), _address(request)
    row = await conn.fetchrow(
        "SELECT id, email, display_name, is_admin, is_agent, password_hash, status FROM users "
        "WHERE email = $1",
        body.email.strip(),
    )
    user_id = row["id"] if row else None
    target = f"user:{user_id}" if user_id else None
    if seconds := limiter.blocked_for(address, body.email):
        await audit.write(conn, None, "auth.login_blocked", target=target)
        raise TooManyAttempts(seconds)
    stored = row["password_hash"] if row else None
    if not verify_password(stored, body.password) or row is None or row["status"] != "active":
        limiter.failed(address, body.email)
        await audit.write(conn, None, "auth.login_failed", target=target)
        raise WrongCredentials("Wrong email or password.")
    limiter.succeeded(body.email)
    async with conn.transaction():
        if needs_rehash(row["password_hash"]):
            await conn.execute(
                "UPDATE users SET password_hash = $2 WHERE id = $1",
                row["id"],
                hash_password(body.password),
            )
        await conn.execute("UPDATE users SET last_login_at = now() WHERE id = $1", row["id"])
        token, csrf = await create_session(conn, row["id"], settings)
        await audit.write(conn, row["id"], "auth.login", target=f"user:{row['id']}")
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings.security.session_hours * 3600,
        httponly=True,
        secure=cookie_is_secure(settings),
        samesite="lax",
        path="/",
    )
    user = UserOut(
        id=str(row["id"]),
        email=row["email"],
        display_name=row["display_name"],
        is_admin=row["is_admin"],
        is_agent=row["is_agent"],
    )
    return SessionOut(user=user, csrf_token=csrf)


@router.post("/auth/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    conn: Annotated[asyncpg.Connection, Depends(db_connection)],
    signed_in: Annotated[SignedIn | None, Depends(current_user)],
) -> Response:
    """Sign out: ends the session (with the CSRF header) and clears the cookie."""
    if signed_in is not None:
        user = await require_user(request, signed_in)  # checks the CSRF header
        await delete_session(conn, user.session_id)
        await audit.write(conn, user.id, "auth.logout", target=f"user:{user.id}")
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, path="/")
    return response


@router.get("/me")
async def me(user: Annotated[SignedIn, Depends(require_user)]) -> SessionOut:
    """Who is signed in, and the session's CSRF token (after a page reload)."""
    return SessionOut(
        user=UserOut(
            id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            is_admin=user.is_admin,
            is_agent=user.is_agent,
        ),
        csrf_token=user.csrf_token,
    )
