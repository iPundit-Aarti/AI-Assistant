"""Widget sign-in (task 7.2, DESIGN §16.2, §19.1). Security critical.

The host app's server signs a short-lived token for its user (HS256, the widget's signing
secret): `{"iss": <widget id>, "sub": <email>, "name": …, "exp": now+300, "jti": …}`. Lumen
checks, in this order: the widget exists; the page's site (`Origin`) is one of the
widget's allowed sites; the signature, issuer and expiry (tokens live at most 5 minutes);
the `jti` hasn't been used (kept 10 minutes); the person exists, is a person and is active
(or is created, without any roles, when `behaviour.auto_create_users` is on).

**Roles and groups never come from the token**: only `sub`, `name` and `designation` are
read; the person's access comes from Lumen's own data.

Admin by designation (pilot, decided by the user on 2026-12-24): when the widget lists
admin designations (`behaviour.admin_designations`, set by a Lumen admin), a token whose
`designation` is in that list (exact, case ignored) makes the person an admin at sign-in,
marked `users.admin_by_designation`. A later sign-in with another designation takes that
admin away again; admins made by hand (`admin_by_designation = false`) are never changed.
A token without `designation`, or an empty list, changes nothing. Every change is audited
(without the designation itself).

Anonymous visitors (`allow_anonymous`) need no token. Each gets a hidden visitor account
(`users.kind = 'anonymous'`, principals `{public}` only; decided by the developer on
2026-12-05), kept when the widget renews its session.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

import asyncpg
import jwt

from lumen import audit
from lumen.errors import LumenError
from lumen.ids import uuid7

HOST_TOKEN_SECONDS = 300  # host tokens live at most 5 minutes (§19.1)
CLOCK_SKEW_SECONDS = 30  # allowed difference between the host's clock and ours
JTI_KEPT = timedelta(minutes=10)  # §16.2 step 3
MAX_EMAIL = 320
MAX_NAME = 200
MAX_JTI = 200
MAX_DESIGNATION = 100
MAX_ADMIN_DESIGNATIONS = 50
VISITOR_DOMAIN = "visitors.invalid"  # a reserved name: no real mailbox can match it
DEFAULT_PORTS = {"http": 80, "https": 443}


class WidgetSignInRefused(LumenError):
    """The widget's sign-in was refused; `details.reason` says why (never a secret)."""

    code = "widget_sign_in_refused"
    status = 401


class WidgetSiteRefused(LumenError):
    """The page isn't on one of the widget's allowed sites."""

    code = "widget_site_refused"
    status = 403


@dataclass(frozen=True)
class Widget:
    """What sign-in needs to know about a widget."""

    id: uuid.UUID
    allowed_origins: tuple[str, ...]
    allow_anonymous: bool
    auto_create_users: bool
    signing_secret_enc: bytes
    admin_designations: frozenset[str] = frozenset()  # case-folded


@dataclass(frozen=True)
class HostClaims:
    """The parts of a host token Lumen uses."""

    email: str
    name: str | None
    jti: str
    designation: str | None = None


def normalise_origin(value: str | None) -> str | None:
    """`scheme://host[:port]` in lower case, or None if `value` isn't a plain http(s)
    site (no path, user, query or wildcard). The default port is left out."""
    if not value or value == "null":
        return None
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if (
        scheme not in DEFAULT_PORTS
        or not host
        or "*" in host
        or parts.username is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        return None
    if port is not None and port != DEFAULT_PORTS[scheme]:
        return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


async def load_widget(conn: asyncpg.Connection, widget_id: uuid.UUID) -> Widget | None:
    """The widget, or None."""
    row = await conn.fetchrow(
        "SELECT id, allowed_origins, allow_anonymous, behaviour, signing_secret_enc "
        "FROM widgets WHERE id = $1",
        widget_id,
    )
    if row is None:
        return None
    behaviour = row["behaviour"]
    if isinstance(behaviour, str):
        behaviour = json.loads(behaviour)
    return Widget(
        id=row["id"],
        allowed_origins=tuple(row["allowed_origins"]),
        allow_anonymous=row["allow_anonymous"],
        auto_create_users=bool(behaviour.get("auto_create_users", False)),
        signing_secret_enc=bytes(row["signing_secret_enc"]),
        admin_designations=fold_designations(behaviour.get("admin_designations")),
    )


def clean_designation(value: Any) -> str | None:
    """A designation with spaces tidied, or None if it isn't a usable text."""
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text if text and len(text) <= MAX_DESIGNATION else None


def fold_designations(values: Any) -> frozenset[str]:
    """The stored admin designations, tidied and case-folded for matching."""
    if not isinstance(values, list):
        return frozenset()
    return frozenset(d.casefold() for v in values if (d := clean_designation(v)) is not None)


def check_origin(widget: Widget, origin: str | None) -> str:
    """The page's site if the widget allows it, else WidgetSiteRefused."""
    site = normalise_origin(origin)
    if site is None or site not in widget.allowed_origins:
        raise WidgetSiteRefused("This site isn't allowed to use this widget.", {"reason": "origin"})
    return site


def read_host_token(
    token: str, widget: Widget, secret: str, now: float | None = None
) -> HostClaims:
    """The checked claims of a host token: HS256 with the widget's secret, issued for this
    widget, not expired and valid for at most 5 minutes, with `sub` and `jti`."""
    now = time.time() if now is None else now
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer=str(widget.id),
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": ["iss", "sub", "exp", "jti"]},
        )
    except jwt.ExpiredSignatureError:
        raise WidgetSignInRefused(
            "The sign-in token has expired. The host app must send a new one.",
            {"reason": "expired"},
        ) from None
    except jwt.InvalidTokenError:
        raise _invalid() from None
    email, name, jti = claims.get("sub"), claims.get("name"), claims.get("jti")
    exp = claims.get("exp")
    if (
        not isinstance(email, str)
        or "@" not in email
        or len(email) > MAX_EMAIL
        or not isinstance(jti, str)
        or not jti
        or len(jti) > MAX_JTI
        or not isinstance(exp, int | float)
        or exp - now > HOST_TOKEN_SECONDS + CLOCK_SKEW_SECONDS
    ):
        raise _invalid()
    clean_name = name.strip()[:MAX_NAME] if isinstance(name, str) and name.strip() else None
    return HostClaims(
        email=email.strip(),
        name=clean_name,
        jti=jti,
        designation=clean_designation(claims.get("designation")),
    )


def _invalid() -> WidgetSignInRefused:
    return WidgetSignInRefused(
        "The sign-in token isn't valid for this widget.", {"reason": "invalid"}
    )


async def use_jti(conn: asyncpg.Connection, widget_id: uuid.UUID, jti: str) -> None:
    """Record the token's `jti`; WidgetSignInRefused if it was used before."""
    await conn.execute(
        "DELETE FROM widget_token_uses WHERE used_at < now() - $1::interval", JTI_KEPT
    )
    recorded = await conn.fetchval(
        "INSERT INTO widget_token_uses (widget_id, jti) VALUES ($1, $2) "
        "ON CONFLICT DO NOTHING RETURNING jti",
        widget_id,
        jti,
    )
    if recorded is None:
        raise WidgetSignInRefused(
            "This sign-in token was already used. The host app must send a new one.",
            {"reason": "reused"},
        )


async def person_for(
    conn: asyncpg.Connection, widget: Widget, claims: HostClaims
) -> tuple[uuid.UUID, str | None, bool]:
    """The active person the token names: (user id, display name, created now). Created
    without roles or groups if the widget allows it; anything else is refused."""
    row = await conn.fetchrow(
        "SELECT id, display_name, status, kind FROM users WHERE email = $1::citext",
        claims.email,
    )
    if row is None and widget.auto_create_users:
        created = await conn.fetchval(
            "INSERT INTO users (id, email, display_name) VALUES ($1, lower($2), $3) "
            "ON CONFLICT (email) DO NOTHING RETURNING id",
            uuid7(),
            claims.email,
            claims.name,
        )
        if created is not None:
            return created, claims.name, True
        row = await conn.fetchrow(
            "SELECT id, display_name, status, kind FROM users WHERE email = $1::citext",
            claims.email,
        )
    if row is None or row["status"] != "active" or row["kind"] != "person":
        raise WidgetSignInRefused(
            "This person can't use the assistant. Ask your administrator.", {"reason": "user"}
        )
    return row["id"], row["display_name"] or claims.name, False


async def apply_designation(
    conn: asyncpg.Connection, widget: Widget, claims: HostClaims, user_id: uuid.UUID
) -> bool | None:
    """Make the person an admin, or take designation-given admin away, from the token's
    designation. Returns the new `is_admin` when it changed, else None. Call inside the
    sign-in transaction, after `person_for`."""
    if not widget.admin_designations or claims.designation is None:
        return None
    should_be_admin = claims.designation.casefold() in widget.admin_designations
    row = await conn.fetchrow(
        "SELECT is_admin, admin_by_designation FROM users WHERE id = $1 FOR UPDATE", user_id
    )
    if row is None:
        return None
    if should_be_admin and not row["is_admin"]:
        await conn.execute(
            "UPDATE users SET is_admin = true, admin_by_designation = true WHERE id = $1",
            user_id,
        )
        action = "user.admin_by_designation"
    elif not should_be_admin and row["is_admin"] and row["admin_by_designation"]:
        await conn.execute(
            "UPDATE users SET is_admin = false, admin_by_designation = false WHERE id = $1",
            user_id,
        )
        action = "user.admin_removed_by_designation"
    else:
        return None
    await audit.write(
        conn,
        None,
        action,
        target=f"user:{user_id}",
        details={"widget": str(widget.id)},  # no designation: personal data (AGENTS §2.6)
    )
    return should_be_admin


async def new_visitor(conn: asyncpg.Connection) -> uuid.UUID:
    """A hidden account for one anonymous visitor: no password, principals `{public}`."""
    visitor = uuid7()
    await conn.execute(
        "INSERT INTO users (id, email, kind) VALUES ($1, $2, 'anonymous')",
        visitor,
        f"visitor-{visitor}@{VISITOR_DOMAIN}",
    )
    return visitor
