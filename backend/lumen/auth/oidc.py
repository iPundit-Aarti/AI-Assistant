"""Signing in through the company's login provider with OIDC (DESIGN §19.2, task 4.1).
Security critical.

Authorization Code flow with PKCE (S256), a random `state` against forged callbacks and a
random `nonce` against replayed ID tokens. The three values travel in a short-lived
`HttpOnly` cookie limited to `/api/auth/oidc`, so only the browser that started the
sign-in can finish it. The ID token is checked here: signature against the provider's
published keys (asymmetric algorithms only), issuer, audience, expiry and nonce.

Settings are edited in the portal and stored in `settings` under `auth.oidc`; the client
secret is encrypted with the `secrets` data key (DESIGN §19.3) and never shown again.
"""

from __future__ import annotations

import base64
import json
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import asyncpg
import httpx
import structlog
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from joserfc import jwt
from joserfc.jwk import KeySet
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from lumen.auth.sessions import LOCAL_HOSTS
from lumen.config import Settings
from lumen.crypto.box import load_box
from lumen.errors import LumenError

log = structlog.get_logger(__name__)

SETTINGS_KEY = "auth.oidc"
FLOW_COOKIE = "lumen_oidc"
FLOW_COOKIE_PATH = "/api/auth/oidc"
FLOW_SECONDS = 600  # the person has 10 minutes to sign in at the provider
SCOPES = "openid email profile"
DEFAULT_NEXT = "/portal"
TIMEOUT_SECONDS = 10.0
# Asymmetric signatures only: never "none", never HS* (that would make the client secret
# a signing key).
SIGNING_ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384",
                      "ES512", "EdDSA")  # fmt: skip
CLOCK_LEEWAY_SECONDS = 60
MAX_GROUPS = 500
MAX_GROUP_LENGTH = 256
MAX_NEXT_LENGTH = 2000


class OidcFailed(LumenError):
    """Sign-in through the login provider didn't work. `code` is what the sign-in page
    shows (`/login?error=<code>`); no provider details reach the browser."""

    status = 400

    def __init__(self, code: str = "oidc_failed") -> None:
        super().__init__("Signing in with the company account failed.")
        self.code = code


# --- Settings ---------------------------------------------------------------------------------


class OidcSettingsIn(BaseModel):
    """What an admin saves. `client_secret`: a new secret, or None to keep the saved one."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    issuer: str = Field(default="", max_length=500)
    client_id: str = Field(default="", max_length=500)
    client_secret: str | None = Field(default=None, max_length=2000)
    # The claim holding the person's groups; dots reach into nested claims
    # (`realm_access.roles` for Keycloak). Entra ID sends group object IDs in `groups`.
    group_claim: str = Field(default="groups", min_length=1, max_length=200)

    @field_validator("issuer")
    @classmethod
    def _issuer_is_https(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value:
            return value
        url = urlsplit(value)
        local = url.scheme == "http" and (url.hostname or "") in LOCAL_HOSTS
        if not (url.scheme == "https" or local) or not url.hostname:
            raise ValueError("the issuer must be an https:// address")
        return value

    @field_validator("client_id", "group_claim")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _complete_when_on(self) -> OidcSettingsIn:
        if self.enabled and not (self.issuer and self.client_id):
            raise ValueError("turning OIDC on needs the issuer and the client ID")
        return self


@dataclass(frozen=True)
class OidcConfig:
    """The saved settings, with the client secret decrypted."""

    enabled: bool = False
    issuer: str = ""
    client_id: str = ""
    client_secret: str | None = None
    group_claim: str = "groups"


async def _stored(conn: asyncpg.Connection) -> dict[str, Any]:
    raw = await conn.fetchval("SELECT value FROM settings WHERE key = $1", SETTINGS_KEY)
    value = json.loads(raw) if isinstance(raw, str) else raw
    return value if isinstance(value, dict) else {}


async def is_enabled(conn: asyncpg.Connection) -> bool:
    """True when an admin has switched OIDC sign-in on (no decryption needed)."""
    return (await _stored(conn)).get("enabled") is True


async def load_config(conn: asyncpg.Connection, settings: Settings) -> OidcConfig:
    """The saved settings; switched off if nothing is saved."""
    stored = await _stored(conn)
    if not stored:
        return OidcConfig()
    secret = None
    if encrypted := stored.get("client_secret_enc"):
        box = await load_box(conn, settings)
        secret = box.decrypt("secrets", base64.b64decode(encrypted)).decode("utf-8")
    return OidcConfig(
        enabled=stored.get("enabled") is True,
        issuer=str(stored.get("issuer", "")),
        client_id=str(stored.get("client_id", "")),
        client_secret=secret,
        group_claim=str(stored.get("group_claim", "groups")),
    )


async def save_config(
    conn: asyncpg.Connection, settings: Settings, body: OidcSettingsIn, admin_id: Any
) -> list[str]:
    """Save the settings (the secret encrypted); returns the names of changed fields.
    Raises ValueError if OIDC would be on without a client secret."""
    stored = await _stored(conn)
    new: dict[str, Any] = {
        "enabled": body.enabled,
        "issuer": body.issuer,
        "client_id": body.client_id,
        "group_claim": body.group_claim,
    }
    changed = [key for key, value in new.items() if stored.get(key) != value]
    if body.client_secret:
        box = await load_box(conn, settings)
        encrypted = box.encrypt("secrets", body.client_secret.encode("utf-8"))
        new["client_secret_enc"] = base64.b64encode(encrypted).decode("ascii")
        changed.append("client_secret")
    elif stored.get("client_secret_enc"):
        new["client_secret_enc"] = stored["client_secret_enc"]
    if body.enabled and not new.get("client_secret_enc"):
        raise ValueError("turning OIDC on needs the client secret")
    await conn.execute(
        """
        INSERT INTO settings (key, value, updated_by) VALUES ($1, $2::jsonb, $3)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
            updated_by = EXCLUDED.updated_by, updated_at = now()
        """,
        SETTINGS_KEY,
        json.dumps(new),
        admin_id,
    )
    return changed


def callback_url(settings: Settings) -> str:
    """The redirect URI to register at the login provider."""
    return settings.server.public_url.rstrip("/") + "/api/auth/oidc/callback"


# --- Small helpers -------------------------------------------------------------------------


def safe_next(target: str | None) -> str:
    """Where to go after signing in: only a path inside Lumen (never another site)."""
    if (
        not target
        or len(target) > MAX_NEXT_LENGTH
        or not target.startswith("/")
        or target.startswith("//")
        or target.startswith("/\\")
    ):
        return DEFAULT_NEXT
    return target


def groups_from_claims(claims: dict[str, Any], claim: str) -> list[str]:
    """The person's groups from the claim (a list or one value), sorted, without
    duplicates, blanks, non-text values or overlong names. Missing claim: no groups."""
    value: Any = claims
    for part in claim.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    names = {
        item.strip()
        for item in value
        if isinstance(item, str) and item.strip() and len(item.strip()) <= MAX_GROUP_LENGTH
    }
    return sorted(names)[:MAX_GROUPS]


@dataclass(frozen=True)
class Identity:
    """Who the login provider says signed in."""

    subject: str
    email: str
    display_name: str | None
    groups: list[str]


def identity_from_claims(claims: dict[str, Any], group_claim: str) -> Identity:
    """The person from verified ID token claims. Without a usable email (or with one the
    provider marks as not verified) nobody can be matched, so sign-in is refused."""
    email = claims.get("email")
    if (
        not isinstance(email, str)
        or "@" not in email
        or len(email) > 320
        or claims.get("email_verified") is False
    ):
        raise OidcFailed("oidc_email_missing")
    name = claims.get("name")
    if not isinstance(name, str) or not name.strip():
        parts = [claims.get("given_name"), claims.get("family_name")]
        name = " ".join(p for p in parts if isinstance(p, str) and p.strip()) or None
    return Identity(
        subject=str(claims["sub"]),
        email=email.strip(),
        display_name=name.strip()[:200] if name else None,
        groups=groups_from_claims(claims, group_claim),
    )


# --- The flow ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Flow:
    """What the browser keeps between start and callback (in the flow cookie)."""

    state: str
    nonce: str
    verifier: str
    next: str

    def to_cookie(self) -> str:
        data = json.dumps(self.__dict__).encode()
        return base64.urlsafe_b64encode(data).decode("ascii")

    @classmethod
    def from_cookie(cls, value: str | None) -> Flow:
        if not value:
            raise OidcFailed()
        try:
            data = json.loads(base64.urlsafe_b64decode(value.encode("ascii")))
            return cls(**{key: str(data[key]) for key in ("state", "nonce", "verifier", "next")})
        except (ValueError, TypeError, KeyError):
            raise OidcFailed() from None


async def discover(issuer: str) -> dict[str, Any]:
    """The provider's OpenID configuration; its issuer must be the configured one."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            response = await client.get(f"{issuer}/.well-known/openid-configuration")
            response.raise_for_status()
            metadata = response.json()
    except (httpx.HTTPError, ValueError):
        raise OidcFailed("oidc_unavailable") from None
    if not isinstance(metadata, dict) or str(metadata.get("issuer", "")).rstrip("/") != issuer:
        raise OidcFailed("oidc_unavailable")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not isinstance(metadata.get(key), str):
            raise OidcFailed("oidc_unavailable")
    return metadata


def start(
    config: OidcConfig, metadata: dict[str, Any], redirect_uri: str, next_: str | None
) -> tuple[str, Flow]:
    """The provider's sign-in address, and the flow to keep in the browser's cookie."""
    flow = Flow(
        state=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        verifier=secrets.token_urlsafe(48),  # 64 characters (RFC 7636: 43-128)
        next=safe_next(next_),
    )
    params = {
        "response_type": "code",
        "client_id": config.client_id,
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": create_s256_code_challenge(flow.verifier),
        "code_challenge_method": "S256",
    }
    endpoint = metadata["authorization_endpoint"]
    separator = "&" if "?" in endpoint else "?"
    return f"{endpoint}{separator}{urlencode(params)}", flow


async def finish(
    config: OidcConfig,
    metadata: dict[str, Any],
    redirect_uri: str,
    flow: Flow,
    code: str,
    state: str,
) -> dict[str, Any]:
    """Exchange the code (with the PKCE verifier) and return the checked ID token claims."""
    if not secrets.compare_digest(flow.state, state):
        raise OidcFailed()
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": flow.verifier,
    }
    methods = metadata.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    auth: httpx.BasicAuth | None = None
    if "client_secret_basic" in methods:
        # RFC 6749 §2.3.1: both parts are form-encoded before Basic encoding.
        auth = httpx.BasicAuth(
            quote(config.client_id, safe=""), quote(config.client_secret or "", safe="")
        )
    else:
        form |= {"client_id": config.client_id, "client_secret": config.client_secret or ""}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            response = await client.post(
                metadata["token_endpoint"],
                data=form,
                auth=auth if auth is not None else httpx.USE_CLIENT_DEFAULT,
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            token = response.json()
            keys_response = await client.get(metadata["jwks_uri"])
            keys_response.raise_for_status()
            keys = KeySet.import_key_set(keys_response.json())
    except Exception as error:  # noqa: BLE001 (any provider or network error refuses sign-in)
        log.warning("oidc code exchange failed", error=type(error).__name__)
        raise OidcFailed() from None
    id_token = token.get("id_token") if isinstance(token, dict) else None
    if not isinstance(id_token, str):
        raise OidcFailed()
    return check_id_token(id_token, keys, metadata, config.client_id, flow.nonce)


def check_id_token(
    id_token: str, keys: KeySet, metadata: dict[str, Any], client_id: str, nonce: str
) -> dict[str, Any]:
    """Verify signature, issuer, audience, expiry and nonce; returns the claims."""
    offered = metadata.get("id_token_signing_alg_values_supported") or ["RS256"]
    algorithms = [alg for alg in offered if alg in SIGNING_ALGORITHMS]
    registry = jwt.JWTClaimsRegistry(
        leeway=CLOCK_LEEWAY_SECONDS,
        iss={"essential": True, "value": metadata["issuer"]},
        aud={"essential": True, "value": client_id},
        sub={"essential": True},
        exp={"essential": True},
        nonce={"essential": True, "value": nonce},
    )
    try:
        decoded = jwt.decode(id_token, keys, algorithms=algorithms)
        claims = dict(decoded.claims)
        registry.validate(claims)
    except Exception as error:  # noqa: BLE001 (any invalid token refuses the sign-in)
        log.warning("oidc id token rejected", error=type(error).__name__)
        raise OidcFailed() from None
    audience = claims.get("aud")
    if isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != client_id:
        raise OidcFailed()
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise OidcFailed()
    return claims
