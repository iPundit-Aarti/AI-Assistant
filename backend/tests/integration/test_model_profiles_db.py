"""Model providers, profiles and usage in the database (task 5.1, DESIGN §5.5, §12)."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import uuid
from datetime import UTC, datetime

import asyncpg
import pytest

from lumen.config import Settings
from lumen.crypto.box import load_box
from lumen.db.migrate import migrate
from lumen.ids import uuid7
from lumen.llm.store import (
    call_arguments,
    load_profile,
    load_providers,
    record_usage,
    save_capabilities,
)
from lumen.llm.types import ModelConfigError, Usage


def settings_with_key(memory_keyring) -> Settings:  # type: ignore[no-untyped-def]
    memory_keyring.set_password(
        "lumen", "master-key", base64.urlsafe_b64encode(os.urandom(32)).decode()
    )
    return Settings()


async def add_profile(conn: asyncpg.Connection, name: str, *, is_default: bool) -> uuid.UUID:
    profile_id = uuid7()
    await conn.execute(
        """
        INSERT INTO model_profiles (id, name, chat_model, fallback_models, helper_model,
                                    is_default)
        VALUES ($1, $2, 'Azure prod:azure/gpt-4o', '{"OpenAI:openai/gpt-4o-mini"}',
                'Azure prod:azure/gpt-4o-mini', $3)
        """,
        profile_id,
        name,
        is_default,
    )
    return profile_id


def test_providers_and_profiles_load_with_secrets_decrypted_only_on_use(
    fresh_database: str, memory_keyring
) -> None:  # type: ignore[no-untyped-def]
    migrate(fresh_database, "head", role="lumen_migrator")
    settings = settings_with_key(memory_keyring)

    async def scenario() -> None:
        conn = await asyncpg.connect(fresh_database)
        try:
            box = await load_box(conn, settings)
            sealed = box.encrypt("secrets", json.dumps({"api_key": "sk-test"}).encode())
            await conn.execute(
                "INSERT INTO model_providers (id, kind, name, config, secrets_enc) "
                "VALUES ($1, 'azure', 'Azure prod', $2::jsonb, $3)",
                uuid7(),
                json.dumps({"endpoint": "https://example.openai.azure.com"}),
                sealed,
            )
            profile_id = await add_profile(conn, "Default", is_default=True)
            await add_profile(conn, "Support", is_default=False)

            providers = await load_providers(conn)
            assert set(providers) == {"Azure prod"}
            assert b"sk-test" not in repr(providers["Azure prod"]).encode()
            assert call_arguments(providers["Azure prod"], box)["api_key"] == "sk-test"

            default = await load_profile(conn)
            assert default.id == profile_id
            assert default.fallback_models == ["OpenAI:openai/gpt-4o-mini"]
            assert default.temperature == pytest.approx(0.2)
            assert default.max_answer_tokens == 1200
            assert (await load_profile(conn, "Support")).name == "Support"
            with pytest.raises(ModelConfigError):
                await load_profile(conn, "Nope")

            await save_capabilities(conn, profile_id, {"tools": True, "vision": False})
            assert (await load_profile(conn)).capabilities == {"tools": True, "vision": False}
        finally:
            await conn.close()

    asyncio.run(scenario())


def test_only_one_default_profile_and_no_colon_in_provider_names(fresh_database: str) -> None:
    migrate(fresh_database, "head", role="lumen_migrator")

    async def scenario() -> None:
        conn = await asyncpg.connect(fresh_database)
        try:
            await add_profile(conn, "One", is_default=True)
            with pytest.raises(asyncpg.UniqueViolationError):
                await add_profile(conn, "Two", is_default=True)
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    "INSERT INTO model_providers (id, kind, name, config) "
                    "VALUES ($1, 'openai', 'Bad:name', '{}')",
                    uuid7(),
                )
            await conn.execute(
                "INSERT INTO model_providers (id, kind, name, config) "
                "VALUES ($1, 'openai', 'OpenAI', '{}')",
                uuid7(),
            )
            with pytest.raises(asyncpg.UniqueViolationError):
                await conn.execute(
                    "INSERT INTO model_providers (id, kind, name, config) "
                    "VALUES ($1, 'anthropic', 'OpenAI', '{}')",
                    uuid7(),
                )
        finally:
            await conn.close()

    asyncio.run(scenario())


def test_no_default_profile_is_a_clear_config_error(fresh_database: str) -> None:
    migrate(fresh_database, "head", role="lumen_migrator")

    async def scenario() -> None:
        conn = await asyncpg.connect(fresh_database)
        try:
            with pytest.raises(ModelConfigError):
                await load_profile(conn)
        finally:
            await conn.close()

    asyncio.run(scenario())


def test_usage_is_summed_per_day_and_model(fresh_database: str) -> None:
    migrate(fresh_database, "head", role="lumen_migrator")
    today = datetime.now(UTC).date()

    def usage(model: str, cost: float | None) -> Usage:
        return Usage(
            model=model,
            tokens_in=1000,
            tokens_out=100,
            cost_usd=cost,
            latency_ms=900,
            fallback_used=False,
        )

    async def scenario() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(fresh_database)
        try:
            await record_usage(conn, usage("OpenAI:openai/gpt-4o", 0.0035))
            await record_usage(conn, usage("OpenAI:openai/gpt-4o", 0.0035))
            await record_usage(conn, usage("Azure prod:azure/private", None))
            return await conn.fetch("SELECT * FROM model_usage_daily ORDER BY model")
        finally:
            await conn.close()

    rows = asyncio.run(scenario())
    assert [(r["model"], r["calls"], r["tokens_in"], r["tokens_out"]) for r in rows] == [
        ("Azure prod:azure/private", 1, 1000, 100),
        ("OpenAI:openai/gpt-4o", 2, 2000, 200),
    ]
    assert all(r["day"] == today for r in rows)
    assert float(rows[1]["cost_usd"]) == pytest.approx(0.007)
    assert (rows[0]["unpriced_calls"], rows[1]["unpriced_calls"]) == (1, 0)
