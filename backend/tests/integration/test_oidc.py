"""OIDC sign-in with groups (task 4.1 Check): a mock OIDC server signs a user in with
groups [eng, all-staff]; memberships match; removing a group from the claim removes the
membership on the next sign-in. Plus the security edges of the flow: state, nonce, PKCE,
email matching, suspended users, open redirects. Real Postgres, the real app; the login
provider is mocked with respx (recorded-response style, no real external service)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote_plus, urlsplit

import asyncpg
import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import KeySet, RSAKey

from lumen.app import create_app
from lumen.auth.passwords import hash_password
from lumen.config import Settings
from lumen.db.migrate import migrate
from lumen.ids import uuid7

from ..conftest import MemoryKeyring

ISSUER = "https://idp.test"
CLIENT_ID = "lumen-client"
CLIENT_SECRET = "idp client secret value"  # noqa: S105 (test login provider)
PASSWORD = "correct horse battery staple"  # noqa: S105 (test accounts)
CALLBACK = "http://127.0.0.1:8600/api/auth/oidc/callback"


def query(dsn: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return list(await conn.fetch(sql, *args))
        finally:
            await conn.close()

    return asyncio.run(run())


class FakeIdp:
    """A minimal OIDC provider: discovery, keys and a token endpoint that checks PKCE."""

    def __init__(self) -> None:
        self.key = RSAKey.generate_key(2048, parameters={"kid": "k1", "use": "sig"})
        self.codes: dict[str, dict[str, Any]] = {}
        self.token_requests: list[dict[str, list[str]]] = []

    def issue_code(self, location: str, claims: dict[str, Any]) -> tuple[str, str]:
        """Play the user signing in at the provider: returns (code, state) for the callback."""
        params = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
        assert location.startswith(f"{ISSUER}/authorize?")
        assert params["client_id"] == CLIENT_ID
        assert params["redirect_uri"] == CALLBACK
        assert params["response_type"] == "code"
        assert params["code_challenge_method"] == "S256"
        assert set(params["scope"].split()) >= {"openid", "email", "profile"}
        code = f"code-{len(self.codes)}"
        self.codes[code] = {
            "challenge": params["code_challenge"],
            "claims": {"nonce": params["nonce"], **claims},
        }
        return code, params["state"]

    def id_token(self, claims: dict[str, Any]) -> str:
        now = int(time.time())
        payload = {"iss": ISSUER, "aud": CLIENT_ID, "iat": now, "exp": now + 300, **claims}
        return jwt.encode({"alg": "RS256", "kid": "k1"}, payload, self.key)

    def token(self, request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        self.token_requests.append(form)
        entry = self.codes.pop(form["code"][0], None)
        if entry is None:
            return httpx.Response(400, json={"error": "invalid_grant"})
        verifier = form["code_verifier"][0].encode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier).digest()).rstrip(b"=")
        if challenge.decode() != entry["challenge"]:
            return httpx.Response(400, json={"error": "invalid_grant"})
        if self.client_credentials(request) != (CLIENT_ID, CLIENT_SECRET):
            return httpx.Response(401, json={"error": "invalid_client"})
        return httpx.Response(
            200,
            json={
                "access_token": "access",
                "token_type": "Bearer",
                "expires_in": 300,
                "id_token": self.id_token(entry["claims"]),
            },
        )

    @staticmethod
    def client_credentials(request: httpx.Request) -> tuple[str, str] | None:
        """client_secret_basic as RFC 6749 §2.3.1: both parts are form-encoded, then Basic."""
        header = request.headers.get("authorization", "")
        if not header.startswith("Basic "):
            return None
        client_id, _, secret = base64.b64decode(header[6:]).decode().partition(":")
        return unquote_plus(client_id), unquote_plus(secret)

    def routes(self, router: respx.MockRouter) -> None:
        router.get(f"{ISSUER}/.well-known/openid-configuration").respond(
            json={
                "issuer": ISSUER,
                "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token",
                "jwks_uri": f"{ISSUER}/keys",
                "id_token_signing_alg_values_supported": ["RS256"],
                "token_endpoint_auth_methods_supported": ["client_secret_basic"],
            }
        )
        router.get(f"{ISSUER}/keys").respond(json=KeySet([self.key]).as_dict(private=False))
        router.post(f"{ISSUER}/token").mock(side_effect=self.token)


@pytest.fixture
def idp() -> Iterator[FakeIdp]:
    fake = FakeIdp()
    with respx.mock(assert_all_called=False) as router:
        fake.routes(router)
        yield fake


@pytest.fixture
def env(
    fresh_database: str, lumen_home: Path, memory_keyring: MemoryKeyring
) -> Iterator[dict[str, Any]]:
    migrate(fresh_database, "head", role="lumen_migrator")
    memory_keyring.set_password(
        "lumen", "master-key", base64.urlsafe_b64encode(os.urandom(32)).decode()
    )
    admin_id = uuid7()
    query(
        fresh_database,
        "INSERT INTO users (id, email, password_hash, is_admin) VALUES ($1, $2, $3, true)",
        admin_id,
        "admin@example.com",
        hash_password(PASSWORD),
    )
    settings = Settings.model_validate(
        {
            "database": {
                "url": fresh_database,
                "worker_url": fresh_database,
                "admin_url": fresh_database,
            }
        }
    )
    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8600") as client:
        yield {"dsn": fresh_database, "client": client, "admin_id": admin_id}


def configure(client: TestClient, **changes: Any) -> httpx.Response:
    """Sign in as the local admin, save the OIDC settings, sign out again."""
    login = client.post(
        "/api/auth/login", json={"email": "admin@example.com", "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    body = {
        "enabled": True,
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "group_claim": "groups",
        **changes,
    }
    csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
    response = client.put("/api/admin/settings/oidc", json=body, headers=csrf)
    client.post("/api/auth/logout", headers=csrf)
    client.cookies.clear()
    return response


@pytest.fixture
def oidc(env: dict[str, Any], idp: FakeIdp) -> dict[str, Any]:
    response = configure(env["client"])
    assert response.status_code == 200, response.text
    return env


def sign_in(client: TestClient, idp: FakeIdp, claims: dict[str, Any], next_: str = "") -> Any:
    """The whole browser round trip: start -> provider -> callback."""
    start = client.get(
        "/api/auth/oidc/start", params={"next": next_} if next_ else None, follow_redirects=False
    )
    assert start.status_code == 302, start.text
    code, state = idp.issue_code(start.headers["location"], claims)
    return client.get(
        "/api/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )


def groups_of(dsn: str, email: str) -> set[str]:
    rows = query(
        dsn,
        "SELECT g.key FROM group_members m JOIN groups g ON g.id = m.group_id "
        "JOIN users u ON u.id = m.user_id WHERE u.email = $1 AND g.kind = 'group'",
        email,
    )
    return {row["key"] for row in rows}


def person(sub: str = "sub-ana", email: str = "ana@example.com", **extra: Any) -> dict[str, Any]:
    return {"sub": sub, "email": email, "name": "Ana Silva", **extra}


# --- The Check ----------------------------------------------------------------------------


def test_check_groups_from_the_claim_become_memberships(oidc: dict[str, Any], idp: FakeIdp) -> None:
    client, dsn = oidc["client"], oidc["dsn"]
    response = sign_in(client, idp, person(groups=["eng", "all-staff"]))
    assert response.status_code == 302, response.text
    assert response.headers["location"] == "/portal"
    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "ana@example.com"
    assert me.json()["user"]["is_admin"] is False
    assert groups_of(dsn, "ana@example.com") == {"eng", "all-staff"}
    (user,) = query(
        dsn,
        "SELECT external_id, display_name, password_hash FROM users "
        "WHERE email = 'ana@example.com'",
    )
    assert user["external_id"] == "sub-ana"
    assert user["display_name"] == "Ana Silva"
    assert user["password_hash"] is None
    rows = query(dsn, "SELECT kind, managed_by, display_name FROM groups ORDER BY key")
    assert [(r["kind"], r["managed_by"], r["display_name"]) for r in rows] == [
        ("group", "idp", "all-staff"),
        ("group", "idp", "eng"),
    ]


def test_check_a_group_removed_from_the_claim_is_removed_at_next_sign_in(
    oidc: dict[str, Any], idp: FakeIdp
) -> None:
    client, dsn = oidc["client"], oidc["dsn"]
    assert sign_in(client, idp, person(groups=["eng", "all-staff"])).status_code == 302
    client.cookies.clear()
    # A portal role membership is not the login provider's to remove.
    query(
        dsn,
        "INSERT INTO groups (id, kind, key, display_name, managed_by) "
        "VALUES ($1, 'role', 'finance', 'Finance', 'portal')",
        uuid7(),
    )
    query(
        dsn,
        "INSERT INTO group_members (group_id, user_id) SELECT g.id, u.id FROM groups g, users u "
        "WHERE g.key = 'finance' AND u.email = 'ana@example.com'",
    )
    assert sign_in(client, idp, person(groups=["eng"])).status_code == 302
    assert groups_of(dsn, "ana@example.com") == {"eng"}
    roles = query(
        dsn,
        "SELECT g.key FROM group_members m JOIN groups g ON g.id = m.group_id "
        "WHERE g.kind = 'role'",
    )
    assert [r["key"] for r in roles] == ["finance"]
    # The same person signing in again is the same account.
    assert len(query(dsn, "SELECT id FROM users WHERE email = 'ana@example.com'")) == 1
    audit = query(dsn, "SELECT details FROM audit_log WHERE action = 'auth.login' ORDER BY id")
    assert len(audit) >= 2


def test_a_missing_group_claim_leaves_no_login_provider_groups(
    oidc: dict[str, Any], idp: FakeIdp
) -> None:
    client, dsn = oidc["client"], oidc["dsn"]
    assert sign_in(client, idp, person(groups=["eng"])).status_code == 302
    client.cookies.clear()
    assert sign_in(client, idp, person()).status_code == 302
    assert groups_of(dsn, "ana@example.com") == set()


def test_the_group_claim_name_is_a_setting(env: dict[str, Any], idp: FakeIdp) -> None:
    assert configure(env["client"], group_claim="roles").status_code == 200
    response = sign_in(env["client"], idp, person(roles="eng", groups=["ignored"]))
    assert response.status_code == 302
    assert groups_of(env["dsn"], "ana@example.com") == {"eng"}


# --- Matching accounts ----------------------------------------------------------------------


def test_an_existing_account_is_matched_by_email_and_linked(
    oidc: dict[str, Any], idp: FakeIdp
) -> None:
    client, dsn = oidc["client"], oidc["dsn"]
    response = sign_in(client, idp, person(sub="sub-admin", email="ADMIN@example.com"))
    assert response.status_code == 302
    assert client.get("/api/me").json()["user"]["id"] == str(oidc["admin_id"])
    (row,) = query(dsn, "SELECT external_id, is_admin FROM users WHERE id = $1", oidc["admin_id"])
    assert row["external_id"] == "sub-admin" and row["is_admin"] is True


def test_an_email_linked_to_another_login_is_refused(oidc: dict[str, Any], idp: FakeIdp) -> None:
    client = oidc["client"]
    assert sign_in(client, idp, person(sub="sub-1")).status_code == 302
    client.cookies.clear()
    response = sign_in(client, idp, person(sub="sub-2"))
    assert response.headers["location"] == "/login?error=oidc_account_conflict"
    assert client.get("/api/me").status_code == 401


def test_suspended_users_and_unverified_emails_are_refused(
    oidc: dict[str, Any], idp: FakeIdp
) -> None:
    client, dsn = oidc["client"], oidc["dsn"]
    assert sign_in(client, idp, person()).status_code == 302
    client.cookies.clear()
    query(dsn, "UPDATE users SET status = 'suspended' WHERE email = 'ana@example.com'")
    response = sign_in(client, idp, person(groups=["eng"]))
    assert response.headers["location"] == "/login?error=oidc_account_inactive"
    assert groups_of(dsn, "ana@example.com") == set()  # nothing synced for a refused sign-in
    response = sign_in(
        client, idp, person(sub="sub-bo", email="bo@example.com", email_verified=False)
    )
    assert response.headers["location"] == "/login?error=oidc_email_missing"
    response = sign_in(client, idp, {"sub": "sub-x"})
    assert response.headers["location"] == "/login?error=oidc_email_missing"
    assert client.get("/api/me").status_code == 401


# --- The flow's protections -----------------------------------------------------------------


def test_a_wrong_state_or_a_replayed_code_is_refused(oidc: dict[str, Any], idp: FakeIdp) -> None:
    client = oidc["client"]
    start = client.get("/api/auth/oidc/start", follow_redirects=False)
    code, _ = idp.issue_code(start.headers["location"], person())
    response = client.get(
        "/api/auth/oidc/callback",
        params={"code": code, "state": "forged"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/login?error=oidc_failed"
    assert idp.token_requests == []  # refused before the code was used
    assert client.get("/api/me").status_code == 401
    # Without the browser's flow cookie (another browser), the callback is refused too.
    client.cookies.clear()
    response = client.get(
        "/api/auth/oidc/callback", params={"code": code, "state": "x"}, follow_redirects=False
    )
    assert response.headers["location"] == "/login?error=oidc_failed"


def test_an_id_token_with_the_wrong_nonce_or_audience_is_refused(
    oidc: dict[str, Any], idp: FakeIdp
) -> None:
    client = oidc["client"]
    for bad in (
        {"nonce": "other"},
        {"aud": "someone-else"},
        {"iss": "https://evil.test"},
        {"exp": int(time.time()) - 600},
    ):
        start = client.get("/api/auth/oidc/start", follow_redirects=False)
        code, state = idp.issue_code(start.headers["location"], person())
        idp.codes[code]["claims"].update(bad)
        response = client.get(
            "/api/auth/oidc/callback",
            params={"code": code, "state": state},
            follow_redirects=False,
        )
        assert response.headers["location"] == "/login?error=oidc_failed", bad
        assert client.get("/api/me").status_code == 401


def test_an_id_token_signed_by_another_key_is_refused(oidc: dict[str, Any], idp: FakeIdp) -> None:
    client = oidc["client"]
    start = client.get("/api/auth/oidc/start", follow_redirects=False)
    code, state = idp.issue_code(start.headers["location"], person())
    idp.key = RSAKey.generate_key(2048, parameters={"kid": "k1"})  # keys endpoint keeps the old
    response = client.get(
        "/api/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert response.headers["location"] == "/login?error=oidc_failed"


def test_after_sign_in_only_paths_inside_lumen_are_followed(
    oidc: dict[str, Any], idp: FakeIdp
) -> None:
    client = oidc["client"]
    response = sign_in(client, idp, person(), next_="/portal/sources")
    assert response.headers["location"] == "/portal/sources"
    client.cookies.clear()
    for target in ("https://evil.test/", "//evil.test", "/\\evil.test"):
        response = sign_in(client, idp, person(), next_=target)
        assert response.headers["location"] == "/portal"
        client.cookies.clear()


def test_the_provider_error_is_shown_without_details(oidc: dict[str, Any]) -> None:
    client = oidc["client"]
    client.get("/api/auth/oidc/start", follow_redirects=False)
    response = client.get(
        "/api/auth/oidc/callback",
        params={"error": "access_denied", "error_description": "secret stuff"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/login?error=oidc_denied"


def test_the_session_cookie_matches_a_password_sign_in(oidc: dict[str, Any], idp: FakeIdp) -> None:
    response = sign_in(oidc["client"], idp, person())
    cookie = next(
        c for c in response.headers.get_list("set-cookie") if c.startswith("lumen_session=")
    )
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=28800" in cookie
    (session,) = query(oidc["dsn"], "SELECT kind FROM sessions")
    assert session["kind"] == "web"


# --- Settings ---------------------------------------------------------------------------------


def test_sign_in_options_say_whether_oidc_is_on(env: dict[str, Any], idp: FakeIdp) -> None:
    client = env["client"]
    assert client.get("/api/auth/options").json() == {"oidc_enabled": False}
    start = client.get("/api/auth/oidc/start", follow_redirects=False)
    assert start.headers["location"] == "/login?error=oidc_disabled"
    assert configure(client).status_code == 200
    assert client.get("/api/auth/options").json() == {"oidc_enabled": True}


def test_oidc_settings_are_admin_only_audited_and_the_secret_is_encrypted(
    env: dict[str, Any],
) -> None:
    client, dsn = env["client"], env["dsn"]
    assert client.get("/api/admin/settings/oidc").status_code == 401
    assert configure(client).status_code == 200
    raw = query(dsn, "SELECT value::text AS v FROM settings WHERE key = 'auth.oidc'")[0]["v"]
    assert CLIENT_SECRET not in raw
    (audit,) = query(
        dsn,
        "SELECT details FROM audit_log WHERE action = 'settings.update' "
        "AND target = 'settings:oidc'",
    )
    assert CLIENT_SECRET not in str(audit["details"])
    login = client.post(
        "/api/auth/login", json={"email": "admin@example.com", "password": PASSWORD}
    )
    shown = client.get("/api/admin/settings/oidc").json()
    assert shown == {
        "enabled": True,
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "group_claim": "groups",
        "has_client_secret": True,
        "redirect_uri": CALLBACK,
    }
    # Saving without a new secret keeps the old one.
    csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
    body = {k: v for k, v in shown.items() if k not in ("has_client_secret", "redirect_uri")}
    response = client.put("/api/admin/settings/oidc", json=body, headers=csrf)
    assert response.status_code == 200 and response.json()["has_client_secret"] is True


def test_turning_oidc_on_needs_an_https_issuer_and_a_secret(env: dict[str, Any]) -> None:
    client = env["client"]
    assert configure(client, issuer="http://idp.example.com").status_code == 422
    assert configure(client, client_secret=None).status_code == 422
    assert configure(client, enabled=False, client_secret=None).status_code == 200
