"""A real Lumen backend for the browser tests (task 2.4), on a throwaway database.

Started by playwright.config.ts (only when LUMEN_TEST_DATABASE_URL is set):

    uv run --project ../../backend python e2e/backend.py

Creates a new database from LUMEN_TEST_DATABASE_URL (a Postgres superuser login, as for
the backend's integration tests), runs the migrations, adds an admin and a non-admin
account and a support agent ("Alex Agent", task 10.3), and serves the API on
127.0.0.1:8699 with the worker (task 2.5: uploads are processed with the real Docling and
Presidio; the fake embedder avoids loading the embedding model). Files and the master
key live in a temporary folder. The database is dropped when the server stops; leftovers
of killed runs are dropped at the next start.
"""

from __future__ import annotations

import asyncio
import base64
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import uvicorn

from lumen.app import create_app
from lumen.auth.passwords import hash_password
from lumen.config import Settings
from lumen.db import setup
from lumen.db.migrate import migrate
from lumen.ids import uuid7

ADMIN_URL = os.environ["LUMEN_TEST_DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
PORT = int(os.environ.get("LUMEN_E2E_PORT", "8699"))
PASSWORD = "e2e password 1234"  # noqa: S105 (test accounts on a throwaway database)
ACCOUNTS = {"e2e-admin@example.com": True, "e2e-user@example.com": False}
AGENT = ("e2e-agent@example.com", "Alex Agent")  # the agent console's account (task 10.3)
PREFIX = "lumen_e2e_"


def with_database(name: str) -> str:
    return urlunsplit(urlsplit(ADMIN_URL)._replace(path=f"/{name}"))


async def drop(names: list[str]) -> None:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        for name in names:
            await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await conn.close()


async def leftovers() -> list[str]:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        rows = await conn.fetch(
            "SELECT datname FROM pg_database WHERE datname LIKE $1", PREFIX + "%"
        )
        return [row["datname"] for row in rows]
    finally:
        await conn.close()


async def add_accounts(dsn: str) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        for email, admin in ACCOUNTS.items():
            await conn.execute(
                "INSERT INTO users (id, email, password_hash, is_admin) VALUES ($1, $2, $3, $4)",
                uuid7(),
                email,
                hash_password(PASSWORD),
                admin,
            )
        await conn.execute(
            "INSERT INTO users (id, email, display_name, password_hash, is_agent) "
            "VALUES ($1, $2, $3, $4, true)",
            uuid7(),
            AGENT[0],
            AGENT[1],
            hash_password(PASSWORD),
        )
    finally:
        await conn.close()


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="lumen-e2e-"))
    (work / "secrets").mkdir()
    master_key = base64.urlsafe_b64encode(os.urandom(32)).decode()
    (work / "secrets" / "master-key").write_text(master_key, encoding="utf-8")
    asyncio.run(drop(asyncio.run(leftovers())))
    name = f"{PREFIX}{uuid.uuid4().hex[:8]}"
    asyncio.run(setup.create_database_and_roles(ADMIN_URL, name, dict.fromkeys(setup.ROLES)))
    dsn = with_database(name)
    try:
        migrate(dsn, "head", role="lumen_migrator")
        asyncio.run(add_accounts(dsn))
        settings = Settings.model_validate(
            {
                "database": {"url": dsn, "worker_url": dsn, "admin_url": dsn},
                "server": {"public_url": f"http://127.0.0.1:{PORT}"},
                "storage": {"files_path": str(work / "files")},
                "security": {
                    "key_provider": "file",
                    "secrets_path": str(work / "secrets"),
                    # One backend for every browser test: no rate limits (task 11.2).
                    "chat_per_minute": 0,
                    "chat_per_hour": 0,
                    "live_sockets_per_person": 0,
                    "live_requests_per_minute": 0,
                    "widget_sign_ins_per_minute": 0,
                },
                "search": {"embedder": "fake"},
                "jobs": {"process_document_workers": 1},
            }
        )
        uvicorn.run(create_app(settings), host="127.0.0.1", port=PORT)
    finally:
        asyncio.run(drop([name]))
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
