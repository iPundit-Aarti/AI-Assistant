"""Integration tests against a real PostgreSQL with pgvector >= 0.8 (ADR 0001).

LUMEN_TEST_DATABASE_URL is a superuser login (CI: the Postgres service; a laptop:
for example postgresql://postgres@localhost:5432/postgres, with the password in
pgpass.conf). Each test gets its own new database, dropped afterwards. Roles are
created without passwords if missing, and existing roles are never changed.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest

from lumen.db import setup

ADMIN_URL = os.environ.get("LUMEN_TEST_DATABASE_URL", "")


def plain(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def with_database(url: str, database: str) -> str:
    return urlunsplit(urlsplit(plain(url))._replace(path=f"/{database}"))


@pytest.fixture
def admin_url() -> str:
    if not ADMIN_URL:
        pytest.skip("LUMEN_TEST_DATABASE_URL is not set")
    return plain(ADMIN_URL)


@pytest.fixture
def fresh_database(admin_url: str) -> Iterator[str]:
    """A new, empty database with the four roles; yields its admin URL."""
    name = f"lumen_test_{uuid.uuid4().hex[:10]}"
    passwords: dict[str, str | None] = dict.fromkeys(setup.ROLES)
    asyncio.run(setup.create_database_and_roles(admin_url, name, passwords))
    try:
        yield with_database(admin_url, name)
    finally:

        async def drop() -> None:
            conn = await asyncpg.connect(admin_url)
            try:
                await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            finally:
                await conn.close()

        asyncio.run(drop())
