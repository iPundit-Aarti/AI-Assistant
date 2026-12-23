"""The core schema migration on a real Postgres (task 1.1 Check).

- `lumen migrate` then `lumen migrate --down base` both work.
- As `lumen_app`, `DELETE FROM audit_log` is refused.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import asyncpg
import pytest
from typer.testing import CliRunner

from lumen.cli import app
from lumen.db.migrate import migrate

CORE_TABLES = {
    "users", "settings", "connectors", "access_rules", "source_folders", "documents", "chunks",
    "jobs", "schedules", "audit_log", "sessions",
    "groups", "group_members", "role_grants", "source_identities",  # task 4.1
    "model_providers", "model_profiles", "model_usage_daily",  # task 5.1
    "conversations", "messages", "answer_traces",  # task 5.2
    "chat_files", "chat_file_chunks",  # task 5.4
    "widgets", "widget_token_uses",  # task 7.2
    "handover_events",  # task 10.2
    "source_import_actions", "source_import_files", "source_archives",
    "tools",  # task 8.1
    "consents", "memories",  # task 9.1
    "web_providers", "web_provider_usage_daily",  # pilot part C1
}  # fmt: skip


async def tables(url: str) -> set[str]:
    conn = await asyncpg.connect(url)
    try:
        rows = await conn.fetch(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
        )
        return {row["tablename"] for row in rows}
    finally:
        await conn.close()


async def as_role(url: str, role: str, sql: str) -> None:
    conn = await asyncpg.connect(url)
    try:
        await conn.execute(f'SET ROLE "{role}"')
        await conn.execute(sql)
    finally:
        await conn.close()


def test_upgrade_creates_the_core_schema_owned_by_the_migrator(fresh_database: str) -> None:
    migrate(fresh_database, "head", role="lumen_migrator")
    assert asyncio.run(tables(fresh_database)) == CORE_TABLES

    async def details() -> tuple[set[str], str, set[str]]:
        conn = await asyncpg.connect(fresh_database)
        try:
            owners = {r["tableowner"] for r in await conn.fetch(
                "SELECT tableowner FROM pg_tables WHERE schemaname = 'public'")}  # fmt: skip
            embedding = await conn.fetchval(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = 'chunks'::regclass AND attname = 'embedding'"
            )
            extensions = {
                r["extname"] for r in await conn.fetch("SELECT extname FROM pg_extension")
            }
            return owners, embedding, extensions
        finally:
            await conn.close()

    owners, embedding, extensions = asyncio.run(details())
    assert owners == {"lumen_migrator"}
    assert embedding == "halfvec(1024)"
    assert {"vector", "citext"} <= extensions


def test_chat_file_lifecycle_columns_are_nullable(fresh_database: str) -> None:
    migrate(fresh_database, "head", role="lumen_migrator")

    async def lifecycle_columns() -> dict[str, str]:
        conn = await asyncpg.connect(fresh_database)
        try:
            rows = await conn.fetch(
                "SELECT column_name, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'chat_files' "
                "AND column_name = ANY($1::text[])",
                ["expires_at", "hash", "status"],
            )
            return {row["column_name"]: row["is_nullable"] for row in rows}
        finally:
            await conn.close()

    assert asyncio.run(lifecycle_columns()) == {
        "expires_at": "YES",
        "hash": "YES",
        "status": "YES",
    }


def test_source_archive_tables_are_admin_worker_only(fresh_database: str) -> None:
    migrate(fresh_database, "head", role="lumen_migrator")
    asyncio.run(as_role(fresh_database, "lumen_admin", "SELECT * FROM source_archives"))
    asyncio.run(as_role(fresh_database, "lumen_worker", "SELECT * FROM source_archives"))
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        asyncio.run(as_role(fresh_database, "lumen_app", "SELECT * FROM source_archives"))

    async def system_column() -> bool:
        conn = await asyncpg.connect(fresh_database)
        try:
            return await conn.fetchval(
                "SELECT EXISTS (SELECT FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name='source_folders' "
                "AND column_name='is_system')"
            )
        finally:
            await conn.close()

    assert asyncio.run(system_column())


def test_check_lumen_app_cannot_delete_or_change_the_audit_log(fresh_database: str) -> None:
    migrate(fresh_database, "head", role="lumen_migrator")
    insert = "INSERT INTO audit_log (action, details) VALUES ('test', '{}')"
    asyncio.run(as_role(fresh_database, "lumen_app", insert))  # allowed
    asyncio.run(as_role(fresh_database, "lumen_app", "SELECT * FROM audit_log"))  # allowed
    for statement in (
        "DELETE FROM audit_log",
        "UPDATE audit_log SET action = 'x'",
        "TRUNCATE audit_log",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            asyncio.run(as_role(fresh_database, "lumen_app", statement))


def test_runtime_roles_can_use_the_other_tables(fresh_database: str) -> None:
    migrate(fresh_database, "head", role="lumen_migrator")
    for role in ("lumen_app", "lumen_worker", "lumen_admin"):
        asyncio.run(
            as_role(fresh_database, role, "INSERT INTO jobs (kind, payload) VALUES ('test', '{}')")
        )
        asyncio.run(as_role(fresh_database, role, "DELETE FROM jobs"))


def test_check_migrate_then_down_to_base_with_the_command(
    fresh_database: str, lumen_home: Path
) -> None:
    """`lumen migrate` then `lumen migrate --down base` (run as the admin login here)."""
    config = lumen_home / "lumen.yaml"
    url = fresh_database.replace("postgresql://", "postgresql+asyncpg://", 1)
    config.write_text(f"database:\n  migrator_url: {url}\n", encoding="utf-8")
    runner = CliRunner()

    up = runner.invoke(app, ["--config", str(config), "migrate"])
    assert up.exit_code == 0, up.output
    assert asyncio.run(tables(fresh_database)) == CORE_TABLES

    down = runner.invoke(app, ["--config", str(config), "migrate", "--down", "base"])
    assert down.exit_code == 0, down.output
    assert asyncio.run(tables(fresh_database)) == set()

    again = runner.invoke(app, ["--config", str(config), "migrate"])
    assert again.exit_code == 0, again.output


def test_chunks_search_text_and_vector_index_work(fresh_database: str) -> None:
    migrate(fresh_database, "head", role="lumen_migrator")

    async def run() -> None:
        conn = await asyncpg.connect(fresh_database)
        try:
            await conn.execute("SET ROLE lumen_worker")
            connector = await conn.fetchval(
                "INSERT INTO connectors (id, type, name, config) "
                "VALUES (gen_random_uuid(), 'upload', 'Uploads', '{}') RETURNING id"
            )
            document = await conn.fetchval(
                "INSERT INTO documents (id, connector_id, external_id, title, access) "
                "VALUES (gen_random_uuid(), $1, 'a.pdf', 'Travel', '{everyone}') RETURNING id",
                connector,
            )
            vector = "[" + ",".join(["0.01"] * 1024) + "]"
            await conn.execute(
                "INSERT INTO chunks "
                "(id, document_id, position, heading, text, token_count, access, embedding) "
                "VALUES (gen_random_uuid(), $1, 0, 'Hotels', 'The hotel limit is 140 EUR', "
                "6, '{everyone}', $2::halfvec)",
                document,
                vector,
            )
            found = await conn.fetchval(
                "SELECT count(*) FROM chunks "
                "WHERE search_text @@ plainto_tsquery('english', 'hotel limits')"
            )
            assert found == 1
            nearest = await conn.fetchval(
                "SELECT text FROM chunks ORDER BY embedding <=> $1::halfvec LIMIT 1", vector
            )
            assert nearest == "The hotel limit is 140 EUR"
        finally:
            await conn.close()

    asyncio.run(run())
