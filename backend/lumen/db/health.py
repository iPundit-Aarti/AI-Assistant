"""Is the database ready? Postgres reachable, and pgvector 0.8 or later installed.

Used by /readyz and `lumen doctor`. ADR 0001 (D3): every install uses PostgreSQL 16+
with pgvector >= 0.8 (iterative scan for filtered vector search, DESIGN §10.2).
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote, urlsplit, urlunsplit

import asyncpg

from lumen.config import Settings
from lumen.crypto.secrets import DATABASE_PASSWORD, read_secret
from lumen.log import redact_text

MIN_PGVECTOR = (0, 8)


@dataclass(frozen=True)
class DatabaseStatus:
    """What we found when connecting. `error` never contains a password."""

    reachable: bool
    postgres_version: str | None
    pgvector_version: str | None  # installed in this database
    error: str | None
    pgvector_available: str | None = None  # can be installed (CREATE EXTENSION vector)

    @property
    def pgvector_ok(self) -> bool:
        """True if pgvector is installed and recent enough."""
        if not self.pgvector_version:
            return False
        major, minor = (int(part) for part in self.pgvector_version.split(".")[:2])
        return (major, minor) >= MIN_PGVECTOR

    @property
    def summary(self) -> str:
        """One line for /readyz: "ok" or why not."""
        if not self.reachable:
            return f"not reachable: {redact_text(self.error or 'unknown error')}"
        if not self.pgvector_version:
            return "pgvector is not installed in this database"
        if not self.pgvector_ok:
            return f"pgvector {self.pgvector_version} is too old (needs 0.8 or later)"
        return "ok"


def dsn_for(url: str, settings: Settings) -> str:
    """An asyncpg connection string for `url`, with that user's password from the key store
    (`database-password-<user>`, or the single `database-password` that 0.6 stored)."""
    url = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    parts = urlsplit(url)
    if parts.password is None and parts.username:
        password = read_secret(f"{DATABASE_PASSWORD}-{parts.username}", settings) or read_secret(
            DATABASE_PASSWORD, settings
        )
        if password:
            host = parts.netloc.split("@", 1)[1]
            netloc = f"{quote(parts.username)}:{quote(password, safe='')}@{host}"
            url = urlunsplit(parts._replace(netloc=netloc))
    return url


def connection_dsn(settings: Settings) -> str:
    """lumen_app's connection string (`database.url`), with its password from the key store."""
    return dsn_for(settings.database.url, settings)


async def check_database(dsn: str, connect_seconds: float = 5.0) -> DatabaseStatus:
    """Connect and read the Postgres and pgvector versions."""
    try:
        conn = await asyncpg.connect(dsn, timeout=connect_seconds)
    except Exception as error:  # any connection failure is a status, not a crash
        return DatabaseStatus(False, None, None, redact_text(f"{type(error).__name__}: {error}"))
    try:
        postgres = await conn.fetchval("SHOW server_version")
        installed = await conn.fetchval(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        )
        available = await conn.fetchval(
            "SELECT default_version FROM pg_available_extensions WHERE name = 'vector'"
        )
    finally:
        await conn.close()
    return DatabaseStatus(True, str(postgres), installed, None, available)


async def database_status(settings: Settings) -> DatabaseStatus:
    """The database status for these settings (never raises)."""
    try:
        return await check_database(connection_dsn(settings))
    except Exception as error:  # a bad URL, for example
        return DatabaseStatus(False, None, None, redact_text(f"{type(error).__name__}: {error}"))
