"""Admin sign-in with local accounts (task 2.1 Check): wrong password; lock-out after 5
tries a minute; idle expiry; missing CSRF -> 403; non-admin -> 403 on admin endpoints;
each admin change writes an audit row. Real Postgres, the real app, the real command."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

import asyncpg
import pytest
import structlog
from fastapi import Depends
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from lumen import audit
from lumen.api.deps import SignedIn, db_connection, require_admin
from lumen.app import create_app
from lumen.auth.passwords import hash_password
from lumen.config import Settings
from lumen.db.migrate import migrate
from lumen.ids import uuid7

PASSWORD = "correct horse battery staple"  # noqa: S105 (test accounts)
NEW_PASSWORD = "a whole new password"  # noqa: S105
SHORT_PASSWORD = "short"  # noqa: S105
runner = CliRunner()


def query(dsn: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return list(await conn.fetch(sql, *args))
        finally:
            await conn.close()

    return asyncio.run(run())


def add_user(dsn: str, email: str, *, admin: bool, status: str = "active") -> str:
    user_id = uuid7()
    query(
        dsn,
        "INSERT INTO users (id, email, password_hash, is_admin, status) VALUES ($1,$2,$3,$4,$5)",
        user_id,
        email,
        hash_password(PASSWORD),
        admin,
        status,
    )
    return str(user_id)


@pytest.fixture
def dsn(fresh_database: str) -> str:
    migrate(fresh_database, "head", role="lumen_migrator")
    return fresh_database


def settings_for(dsn: str, public_url: str = "http://127.0.0.1:8600") -> Settings:
    return Settings.model_validate(
        {
            "database": {"url": dsn, "worker_url": dsn, "admin_url": dsn},
            "server": {"public_url": public_url},
        }
    )


@pytest.fixture
def client(dsn: str) -> Iterator[TestClient]:
    app = create_app(settings_for(dsn), start_worker=False)

    # A stand-in admin endpoint: the real ones come in task 2.2.
    @app.post("/api/admin/test-change")
    async def change(
        user: Annotated[SignedIn, Depends(require_admin)],
        conn: Annotated[asyncpg.Connection, Depends(db_connection)],
    ) -> dict[str, bool]:
        await audit.write(conn, user.id, "test.change", target="thing:1", details={"field": "x"})
        return {"ok": True}

    with TestClient(app, base_url="http://127.0.0.1:8600") as test_client:
        yield test_client


def login(client: TestClient, email: str, password: str = PASSWORD) -> Any:
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_check_wrong_password_is_refused_without_saying_which_part(
    client: TestClient, dsn: str
) -> None:
    add_user(dsn, "admin@example.com", admin=True)
    wrong = login(client, "admin@example.com", "not the password")
    unknown = login(client, "nobody@example.com")
    for response in (wrong, unknown):
        assert response.status_code == 401
        assert response.json() == {
            "code": "wrong_credentials",
            "message": "Wrong email or password.",
            "details": {},
        }
        assert "lumen_session" not in response.cookies
    assert client.get("/api/me").status_code == 401


def test_signing_in_sets_a_safe_cookie_and_me_shows_the_user(client: TestClient, dsn: str) -> None:
    user_id = add_user(dsn, "Admin@Example.com", admin=True)
    response = login(client, "admin@example.com")  # emails are case-insensitive
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"] == {
        "id": user_id,
        "email": "Admin@Example.com",
        "display_name": None,
        "is_admin": True,
        "is_agent": False,  # task 10.3
    }
    assert len(body["csrf_token"]) >= 40
    cookie = response.headers["set-cookie"]
    assert "lumen_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "Max-Age=28800" in cookie  # 8 hours
    assert "Secure" not in cookie  # plain http on 127.0.0.1 only
    me = client.get("/api/me")
    assert me.status_code == 200 and me.json()["user"]["id"] == user_id
    # The token is stored hashed: the database never holds the cookie's value.
    token = response.cookies["lumen_session"]
    (session,) = query(dsn, "SELECT id, kind, expires_at - created_at AS life FROM sessions")
    assert session["id"] == hashlib.sha256(token.encode()).hexdigest() != token
    assert session["kind"] == "web" and session["life"].total_seconds() == 8 * 3600
    assert query(dsn, "SELECT last_login_at FROM users")[0]["last_login_at"] is not None


def test_cookie_is_secure_when_lumen_runs_on_https(dsn: str) -> None:
    add_user(dsn, "admin@example.com", admin=True)
    app = create_app(settings_for(dsn, "https://lumen.example.com"), start_worker=False)
    with TestClient(app, base_url="https://lumen.example.com") as client:
        cookie = login(client, "admin@example.com").headers["set-cookie"]
    assert "Secure" in cookie


def test_check_lock_out_after_5_tries_a_minute(client: TestClient, dsn: str) -> None:
    add_user(dsn, "admin@example.com", admin=True)
    for _ in range(5):
        assert login(client, "admin@example.com", "guess").status_code == 401
    blocked = login(client, "admin@example.com")  # even the right password
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "too_many_attempts"
    assert 0 < int(blocked.headers["Retry-After"]) <= 60
    actions = [r["action"] for r in query(dsn, "SELECT action FROM audit_log ORDER BY id")]
    assert actions == ["auth.login_failed"] * 5 + ["auth.login_blocked"]


def test_lock_out_is_per_account_too(client: TestClient, dsn: str) -> None:
    """Five wrong passwords for one account do not block another account's sign-in from
    a different address, but the same account stays blocked from anywhere."""
    add_user(dsn, "a@example.com", admin=True)
    add_user(dsn, "b@example.com", admin=True)
    limiter = client.app.state.login_limiter  # type: ignore[attr-defined]
    for _ in range(5):
        limiter.failed("10.0.0.1", "a@example.com")
    assert limiter.blocked_for("10.0.0.2", "a@example.com") > 0
    assert limiter.blocked_for("10.0.0.2", "b@example.com") == 0


def test_check_idle_sessions_expire(client: TestClient, dsn: str) -> None:
    add_user(dsn, "admin@example.com", admin=True)
    login(client, "admin@example.com")
    assert client.get("/api/me").status_code == 200
    query(dsn, "UPDATE sessions SET last_seen_at = now() - interval '31 minutes'")
    response = client.get("/api/me")
    assert response.status_code == 401
    assert response.json()["code"] == "not_signed_in"
    assert query(dsn, "SELECT id FROM sessions") == []  # removed, not just refused


def test_sessions_end_after_8_hours_even_when_used(client: TestClient, dsn: str) -> None:
    add_user(dsn, "admin@example.com", admin=True)
    login(client, "admin@example.com")
    query(dsn, "UPDATE sessions SET expires_at = now() - interval '1 second'")
    assert client.get("/api/me").status_code == 401


def test_a_suspended_users_session_stops_working(client: TestClient, dsn: str) -> None:
    add_user(dsn, "admin@example.com", admin=True)
    login(client, "admin@example.com")
    query(dsn, "UPDATE users SET status = 'suspended'")
    assert client.get("/api/me").status_code == 401
    assert login(client, "admin@example.com").status_code == 401


def test_check_missing_csrf_header_is_refused(client: TestClient, dsn: str) -> None:
    add_user(dsn, "admin@example.com", admin=True)
    csrf = login(client, "admin@example.com").json()["csrf_token"]
    for headers in ({}, {"X-CSRF-Token": "wrong"}):
        response = client.post("/api/admin/test-change", headers=headers)
        assert response.status_code == 403
        assert response.json()["code"] == "csrf_failed"
    ok = client.post("/api/admin/test-change", headers={"X-CSRF-Token": csrf})
    assert ok.status_code == 200
    assert client.get("/api/me").json()["csrf_token"] == csrf  # the app can fetch it again


def test_check_non_admins_get_403_on_admin_endpoints(client: TestClient, dsn: str) -> None:
    add_user(dsn, "user@example.com", admin=False)
    csrf = login(client, "user@example.com").json()["csrf_token"]
    response = client.post("/api/admin/test-change", headers={"X-CSRF-Token": csrf})
    assert response.status_code == 403
    assert response.json()["code"] == "admin_only"
    assert client.get("/api/me").status_code == 200  # signed in, just not an admin
    client.cookies.clear()  # signed out
    assert client.post("/api/admin/test-change").status_code == 401


def test_check_each_admin_change_writes_an_audit_row(client: TestClient, dsn: str) -> None:
    user_id = add_user(dsn, "admin@example.com", admin=True)
    csrf = login(client, "admin@example.com").json()["csrf_token"]
    client.post("/api/admin/test-change", headers={"X-CSRF-Token": csrf})
    client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    rows = query(dsn, "SELECT actor_id, action, target, details FROM audit_log ORDER BY id")
    assert [(str(r["actor_id"]), r["action"]) for r in rows] == [
        (user_id, "auth.login"),
        (user_id, "test.change"),
        (user_id, "auth.logout"),
    ]
    assert rows[1]["target"] == "thing:1" and json.loads(rows[1]["details"]) == {"field": "x"}


def test_logout_ends_the_session(client: TestClient, dsn: str) -> None:
    add_user(dsn, "admin@example.com", admin=True)
    csrf = login(client, "admin@example.com").json()["csrf_token"]
    assert client.post("/api/auth/logout").status_code == 403  # needs the CSRF header too
    response = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert response.status_code == 204
    assert query(dsn, "SELECT id FROM sessions") == []
    assert client.get("/api/me").status_code == 401


def test_audit_log_rows_cannot_be_changed_by_the_app(dsn: str) -> None:
    """The app's login may add audit rows but never change or delete them (§5.5)."""
    add_user(dsn, "admin@example.com", admin=True)

    async def scenario() -> str:
        conn = await asyncpg.connect(dsn)
        try:
            await audit.write(conn, None, "test.event")
            await conn.execute("SET ROLE lumen_app")
            try:
                await conn.execute("DELETE FROM audit_log")
            except asyncpg.InsufficientPrivilegeError:
                return "refused"
            return "allowed"
        finally:
            await conn.close()

    assert asyncio.run(scenario()) == "refused"


# lumen create-admin


@pytest.fixture
def cli_config(dsn: str, lumen_home: Path, tmp_path: Path) -> Path:
    config = tmp_path / "lumen.yaml"
    config.write_text(json.dumps({"database": {"admin_url": dsn}}), encoding="utf-8")
    return config


def create_admin(config: Path, *args: str, password: str = PASSWORD) -> Any:
    from lumen.cli import app  # noqa: PLC0415

    try:
        return runner.invoke(
            app,
            ["--config", str(config), "create-admin", *args],
            input=f"{password}\n{password}\n",
        )
    finally:
        structlog.reset_defaults()


def test_create_admin_makes_an_admin_who_can_sign_in(cli_config: Path, dsn: str) -> None:
    result = create_admin(cli_config, "--email", "boss@example.com", "--name", "The Boss")
    assert result.exit_code == 0, result.output
    assert "Admin boss@example.com created" in result.output
    (user,) = query(dsn, "SELECT id, password_hash, is_admin, display_name FROM users")
    assert user["is_admin"] and user["display_name"] == "The Boss"
    assert user["password_hash"].startswith("$argon2id$")
    (row,) = query(dsn, "SELECT actor_id, action, target FROM audit_log")
    assert (row["actor_id"], row["action"], row["target"]) == (
        None,
        "user.create_admin",
        f"user:{user['id']}",
    )
    app = create_app(settings_for(dsn), start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8600") as client:
        assert login(client, "boss@example.com").status_code == 200


def test_create_admin_refuses_an_existing_email_unless_asked_to_reset(
    cli_config: Path, dsn: str
) -> None:
    assert create_admin(cli_config, "--email", "boss@example.com").exit_code == 0
    again = create_admin(cli_config, "--email", "boss@example.com")
    assert again.exit_code == 1
    assert "already exists" in again.output and "--reset" in again.output
    reset = create_admin(
        cli_config, "--email", "boss@example.com", "--reset", password=NEW_PASSWORD
    )
    assert reset.exit_code == 0, reset.output
    assert "password reset" in reset.output
    actions = [r["action"] for r in query(dsn, "SELECT action FROM audit_log ORDER BY id")]
    assert actions == ["user.create_admin", "user.reset_admin_password"]


def test_create_admin_refuses_short_passwords(cli_config: Path) -> None:
    result = create_admin(cli_config, "--email", "boss@example.com", password=SHORT_PASSWORD)
    assert result.exit_code == 2
    assert "at least 12 characters" in result.output
