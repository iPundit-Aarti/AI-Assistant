"""OIDC sign-in routes (DESIGN §18, §19.2, task 4.1). Security critical.

- `GET /api/auth/options`: what the sign-in page offers (public).
- `GET /api/auth/oidc/start?next=/portal/...`: sends the browser to the login provider.
- `GET /api/auth/oidc/callback`: the provider sends the browser back here; on success a
  normal session starts (same cookie as a password sign-in) and the browser goes to
  `next`; on failure it goes to `/login?error=<code>`, with no provider details.
- `GET` / `PUT /api/admin/settings/oidc`: the portal's OIDC settings (admins only).
"""

from __future__ import annotations

from typing import Annotated

import asyncpg
import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from lumen import audit
from lumen.api.deps import SignedIn, admin_connection, db_connection, require_admin, settings_of
from lumen.auth import oidc
from lumen.auth.idp_users import sign_in_person
from lumen.auth.sessions import COOKIE, cookie_is_secure, create_session
from lumen.config import Settings
from lumen.errors import LumenError

router = APIRouter(prefix="/api", tags=["auth"])
log = structlog.get_logger(__name__)

Conn = Annotated[asyncpg.Connection, Depends(db_connection)]


class InvalidOidcSettings(LumenError):
    code = "invalid_oidc_settings"
    status = 422


class AuthOptions(BaseModel):
    oidc_enabled: bool


class OidcSettingsOut(BaseModel):
    enabled: bool
    issuer: str
    client_id: str
    group_claim: str
    has_client_secret: bool
    redirect_uri: str  # register this address at the login provider


def _flow_cookie_path(settings: Settings) -> str:
    """The sign-in flow cookie's path as the browser sees it (with any base path)."""
    return settings.server.base_path + oidc.FLOW_COOKIE_PATH


def _to_login(settings: Settings, error: str) -> RedirectResponse:
    response = RedirectResponse(f"{settings.server.base_path}/login?error={error}", status_code=302)
    response.delete_cookie(oidc.FLOW_COOKIE, path=_flow_cookie_path(settings))
    return response


@router.get("/auth/options")
async def options(conn: Conn) -> AuthOptions:
    """What the sign-in page offers besides email and password."""
    return AuthOptions(oidc_enabled=await oidc.is_enabled(conn))


@router.get("/auth/oidc/start", response_class=RedirectResponse, status_code=302)
async def start(request: Request, conn: Conn, next: str | None = None) -> RedirectResponse:  # noqa: A002
    """Send the browser to the login provider."""
    settings = settings_of(request)
    config = await oidc.load_config(conn, settings)
    if not config.enabled:
        return _to_login(settings, "oidc_disabled")
    try:
        metadata = await oidc.discover(config.issuer)
        url, flow = oidc.start(config, metadata, oidc.callback_url(settings), next)
    except oidc.OidcFailed as failed:
        log.warning("oidc sign-in could not start", reason=failed.code)
        return _to_login(settings, failed.code)
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        oidc.FLOW_COOKIE,
        flow.to_cookie(),
        max_age=oidc.FLOW_SECONDS,
        httponly=True,
        secure=cookie_is_secure(settings),
        samesite="lax",  # sent on the provider's top-level redirect back to us
        path=_flow_cookie_path(settings),
    )
    return response


@router.get("/auth/oidc/callback", response_class=RedirectResponse, status_code=302)
async def callback(
    request: Request,
    conn: Conn,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Finish signing in: check everything, then start a session."""
    settings = settings_of(request)
    try:
        if error:
            raise oidc.OidcFailed("oidc_denied")
        flow = oidc.Flow.from_cookie(request.cookies.get(oidc.FLOW_COOKIE))
        if not code or not state:
            raise oidc.OidcFailed()
        config = await oidc.load_config(conn, settings)
        if not config.enabled:
            raise oidc.OidcFailed("oidc_disabled")
        metadata = await oidc.discover(config.issuer)
        claims = await oidc.finish(config, metadata, oidc.callback_url(settings), flow, code, state)
        identity = oidc.identity_from_claims(claims, config.group_claim)
        person = await sign_in_person(conn, identity)
    except oidc.OidcFailed as failed:
        log.warning("oidc sign-in refused", reason=failed.code)
        await audit.write(
            conn, None, "auth.login_failed", details={"method": "oidc", "reason": failed.code}
        )
        return _to_login(settings, failed.code)

    async with conn.transaction():
        token, _ = await create_session(conn, person.user_id, settings)
        await audit.write(
            conn,
            person.user_id,
            "auth.login",
            target=f"user:{person.user_id}",
            details={
                "method": "oidc",
                "groups_added": person.groups_added,
                "groups_removed": person.groups_removed,
            },
        )
    # `next` is a page of the app; the browser needs it with the base path in front.
    response = RedirectResponse(
        settings.server.base_path + oidc.safe_next(flow.next), status_code=302
    )
    response.delete_cookie(oidc.FLOW_COOKIE, path=_flow_cookie_path(settings))
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings.security.session_hours * 3600,
        httponly=True,
        secure=cookie_is_secure(settings),
        samesite="lax",
        path="/",
    )
    return response


# --- Portal settings -------------------------------------------------------------------------


async def _settings_out(conn: asyncpg.Connection, request: Request) -> OidcSettingsOut:
    settings = settings_of(request)
    config = await oidc.load_config(conn, settings)
    return OidcSettingsOut(
        enabled=config.enabled,
        issuer=config.issuer,
        client_id=config.client_id,
        group_claim=config.group_claim,
        has_client_secret=config.client_secret is not None,
        redirect_uri=oidc.callback_url(settings),
    )


@router.get("/admin/settings/oidc", tags=["admin: settings"])
async def get_oidc_settings(
    _: Annotated[SignedIn, Depends(require_admin)],
    conn: Annotated[asyncpg.Connection, Depends(admin_connection)],
    request: Request,
) -> OidcSettingsOut:
    """The saved OIDC settings (the client secret is never shown)."""
    return await _settings_out(conn, request)


@router.put("/admin/settings/oidc", tags=["admin: settings"])
async def update_oidc_settings(
    body: oidc.OidcSettingsIn,
    admin: Annotated[SignedIn, Depends(require_admin)],
    conn: Annotated[asyncpg.Connection, Depends(admin_connection)],
    request: Request,
) -> OidcSettingsOut:
    """Save the OIDC settings; leave `client_secret` out to keep the saved one."""
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", oidc.SETTINGS_KEY)
        try:
            changed = await oidc.save_config(conn, settings_of(request), body, admin.id)
        except ValueError as problem:
            raise InvalidOidcSettings(str(problem)) from None
        await audit.write(
            conn,
            admin.id,
            "settings.update",
            target="settings:oidc",
            details={"fields": sorted(changed)},
        )
    return await _settings_out(conn, request)
