"""The database check against a real PostgreSQL + pgvector (CI's Postgres service).

Skipped unless LUMEN_TEST_DATABASE_URL is set (CI sets it on Linux).
"""

from __future__ import annotations

import asyncio
import os
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest

from lumen.db.health import check_database

URL = os.environ.get("LUMEN_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="LUMEN_TEST_DATABASE_URL is not set")


def dsn() -> str:
    return URL.replace("postgresql+asyncpg://", "postgresql://", 1)


def test_real_postgres_has_a_recent_pgvector() -> None:
    async def run() -> None:
        conn = await asyncpg.connect(dsn())
        try:
            await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        finally:
            await conn.close()
        status = await check_database(dsn())
        assert status.reachable, status.error
        assert status.postgres_version
        assert status.pgvector_ok, f"pgvector {status.pgvector_version} (ADR 0001 needs >= 0.8)"
        assert status.summary == "ok"

    asyncio.run(run())


def test_wrong_password_is_reported_without_the_password() -> None:
    parts = urlsplit(dsn())
    bad = urlunsplit(
        parts._replace(netloc=f"nobody:wrong-pw-123@{parts.hostname}:{parts.port or 5432}")
    )
    status = asyncio.run(check_database(bad))
    assert not status.reachable
    assert "wrong-pw-123" not in status.summary
