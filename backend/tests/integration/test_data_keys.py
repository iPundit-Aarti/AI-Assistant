"""Data keys kept wrapped in the database (task 1.3, decided 2026-12-01)."""

from __future__ import annotations

import asyncio
import base64
import json
import os

import asyncpg

from lumen.config import Settings
from lumen.crypto import box
from lumen.db.migrate import migrate


def settings_with_key(memory_keyring) -> Settings:  # type: ignore[no-untyped-def]
    memory_keyring.set_password(
        "lumen", "master-key", base64.urlsafe_b64encode(os.urandom(32)).decode()
    )
    return Settings()


def test_data_keys_are_created_once_and_reused(fresh_database: str, memory_keyring) -> None:  # type: ignore[no-untyped-def]
    migrate(fresh_database, "head", role="lumen_migrator")
    settings = settings_with_key(memory_keyring)

    async def scenario() -> tuple[bytes, bytes, str]:
        conn = await asyncpg.connect(fresh_database)
        try:
            first = await box.load_box(conn, settings)
            sealed = first.encrypt("secrets", b"jira token")
            second = await box.load_box(conn, settings)  # e.g. after a restart
            stored = await conn.fetchval(
                "SELECT value::text FROM settings WHERE key = 'crypto.data_keys'"
            )
            return sealed, second.decrypt("secrets", sealed), stored
        finally:
            await conn.close()

    sealed, opened, stored = asyncio.run(scenario())
    assert opened == b"jira token"
    assert set(box.PURPOSES) <= set(json.loads(stored)["keys"])


def test_two_processes_starting_together_get_the_same_keys(
    fresh_database: str, memory_keyring
) -> None:  # type: ignore[no-untyped-def]
    migrate(fresh_database, "head", role="lumen_migrator")
    settings = settings_with_key(memory_keyring)

    async def scenario() -> bytes:
        one, two = await asyncpg.connect(fresh_database), await asyncpg.connect(fresh_database)
        try:
            first, second = await asyncio.gather(
                box.load_box(one, settings), box.load_box(two, settings)
            )
            return second.decrypt("files", first.encrypt("files", b"same keys"))
        finally:
            await one.close()
            await two.close()

    assert asyncio.run(scenario()) == b"same keys"


def test_the_wrong_master_key_cannot_open_the_data_keys(
    fresh_database: str, memory_keyring
) -> None:  # type: ignore[no-untyped-def]
    migrate(fresh_database, "head", role="lumen_migrator")

    async def scenario() -> None:
        conn = await asyncpg.connect(fresh_database)
        try:
            await box.load_box(conn, settings_with_key(memory_keyring))
            try:
                await box.load_box(conn, settings_with_key(memory_keyring))  # a different key
            except box.CryptoError:
                return
            raise AssertionError("a different master key opened the data keys")
        finally:
            await conn.close()

    asyncio.run(scenario())
