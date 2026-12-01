"""`lumen init --admin-url` on a real Postgres: database, roles with passwords, migrations.

It sets passwords on the cluster-wide roles lumen_*, so it runs only where that is
harmless: CI sets LUMEN_TEST_ALLOW_ROLE_CHANGES=1. Never on a developer's server.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path

import asyncpg
import pytest
from typer.testing import CliRunner

from lumen.cli import app
from lumen.config import load_settings
from lumen.db.health import connection_dsn

pytestmark = pytest.mark.skipif(
    os.environ.get("LUMEN_TEST_ALLOW_ROLE_CHANGES") != "1",
    reason="changes role passwords: CI only (LUMEN_TEST_ALLOW_ROLE_CHANGES=1)",
)


def test_init_creates_database_roles_and_schema(admin_url: str, lumen_home: Path) -> None:
    name = f"lumen_init_{uuid.uuid4().hex[:8]}"
    result = CliRunner().invoke(
        app, ["init", "--skip-models", "--admin-url", admin_url, "--database-name", name]
    )
    try:
        assert result.exit_code == 0, result.output
        settings = load_settings(lumen_home / ".lumen" / "lumen.yaml")

        async def check() -> None:
            # lumen_app logs in with the password init stored in the key store
            conn = await asyncpg.connect(connection_dsn(settings))
            try:
                assert await conn.fetchval("SELECT current_user") == "lumen_app"
                await conn.execute("INSERT INTO audit_log (action) VALUES ('init.test')")
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute("DELETE FROM audit_log")
            finally:
                await conn.close()

        asyncio.run(check())
    finally:

        async def drop() -> None:
            conn = await asyncpg.connect(admin_url)
            try:
                await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            finally:
                await conn.close()

        asyncio.run(drop())
