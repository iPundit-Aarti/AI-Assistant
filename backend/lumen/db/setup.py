"""One-time database set-up with a Postgres superuser (task 1.1, DESIGN §5.6).

Creates the four Lumen roles and the database, and turns on the extensions. Only
`lumen init --admin-url` uses it (and the tests). The superuser password is never
stored: each role gets its own random password, kept in the key store.
Security critical: role attributes and grants decide what each part of Lumen may do.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

import asyncpg

from lumen.errors import LumenError

# DESIGN §5.6. The migrator owns the tables; workers and admin endpoints bypass
# row-level security; user-facing requests (lumen_app) never do.
ROLES: dict[str, str] = {
    "lumen_migrator": "LOGIN",
    "lumen_app": "LOGIN",
    "lumen_worker": "LOGIN BYPASSRLS",
    "lumen_admin": "LOGIN BYPASSRLS",
}
RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")
CONFIG_KEYS = {
    "lumen_app": "url",
    "lumen_worker": "worker_url",
    "lumen_admin": "admin_url",
    "lumen_migrator": "migrator_url",
}
_DATABASE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class DatabaseSetupError(LumenError):
    code = "database_setup"


def password_secret(role: str) -> str:
    """The key-store name of a role's password."""
    return f"database-password-{role}"


def check_database_name(name: str) -> str:
    """Lower-case letters, digits and underscores only (it goes into SQL as a name)."""
    if not _DATABASE_NAME.match(name):
        from lumen.install import InitUsageError  # noqa: PLC0415 (avoid an import cycle)

        raise InitUsageError(
            f"--database-name {name!r}: use lower-case letters, digits and underscores"
        )
    return name


def _plain(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1).replace(
        "postgres://", "postgresql://", 1
    )


def role_urls(admin_url: str, database: str) -> dict[str, str]:
    """The four config URLs (database.url, worker_url, admin_url, migrator_url)."""
    parts = urlsplit(_plain(admin_url))
    host = parts.hostname or "localhost"
    netloc_host = f"{host}:{parts.port}" if parts.port else host
    return {
        key: urlunsplit(("postgresql+asyncpg", f"{role}@{netloc_host}", f"/{database}", "", ""))
        for role, key in CONFIG_KEYS.items()
    }


def _with_database(dsn: str, database: str) -> str:
    return urlunsplit(urlsplit(_plain(dsn))._replace(path=f"/{database}"))


async def create_database_and_roles(
    admin_dsn: str, database: str, passwords: dict[str, str | None]
) -> None:
    """Create or update the roles, create the database (owned by lumen_migrator), and turn on
    pgvector and citext. A password of None leaves an existing role's password alone."""
    admin_dsn = _plain(admin_dsn)
    conn = await asyncpg.connect(admin_dsn)
    try:
        for role, attributes in ROLES.items():
            exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role)
            sql = f'{"ALTER" if exists else "CREATE"} ROLE "{role}" WITH {attributes}'
            password = passwords.get(role)
            if password is not None:
                sql += " PASSWORD " + await conn.fetchval(
                    "SELECT quote_literal($1::text)", password
                )
            await conn.execute(sql)
        if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", database):
            await conn.execute(f'CREATE DATABASE "{database}" OWNER lumen_migrator')
    finally:
        await conn.close()

    conn = await asyncpg.connect(_with_database(admin_dsn, database))
    try:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        await conn.execute("CREATE EXTENSION IF NOT EXISTS citext")
        runtime = ", ".join(RUNTIME_ROLES)
        await conn.execute(f'GRANT CONNECT ON DATABASE "{database}" TO {runtime}')
        await conn.execute(f"GRANT USAGE ON SCHEMA public TO {runtime}")
        await conn.execute("GRANT USAGE, CREATE ON SCHEMA public TO lumen_migrator")
    finally:
        await conn.close()
