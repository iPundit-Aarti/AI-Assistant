"""Folder-audience propagation checks for documents and chunks."""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg

from lumen.ids import uuid7
from lumen.source_folders import update_folder_audience

pytest_plugins = ("tests.integration.test_admin_api",)


def test_folder_audience_updates_documents_and_chunks_together(env: dict[str, Any]) -> None:
    async def scenario() -> tuple[list[str], list[str], list[str], int]:
        conn = await asyncpg.connect(env["dsn"])
        folder_id, source_id, document_id = uuid7(), uuid7(), uuid7()
        try:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO connectors (id, type, name, config, default_access) "
                    "VALUES ($1, 'upload', $2, '{}'::jsonb, "
                    "'{user:00000000-0000-0000-0000-000000000001}')",
                    source_id,
                    f"folder-test-{source_id}",
                )
                await conn.execute(
                    "INSERT INTO source_folders (id, name, audience, created_by) "
                    "VALUES ($1, $2, $3, $4)",
                    folder_id,
                    f"Folder {folder_id}",
                    ["user:00000000-0000-0000-0000-000000000001"],
                    env["users"]["admin@example.com"],
                )
                await conn.execute(
                    "INSERT INTO documents "
                    "(id, connector_id, external_id, title, access, folder_id) "
                    "VALUES ($1, $2, $3, 'Folder document', $4, $5)",
                    document_id,
                    source_id,
                    str(document_id),
                    ["user:00000000-0000-0000-0000-000000000001"],
                    folder_id,
                )
                await conn.execute(
                    "INSERT INTO chunks (id, document_id, position, text, token_count, access) "
                    "VALUES ($1, $2, 0, 'safe test text', 3, $3)",
                    uuid7(),
                    document_id,
                    ["user:00000000-0000-0000-0000-000000000001"],
                )

            changed = await update_folder_audience(conn, folder_id, ["everyone"])
            folder_access = await conn.fetchval(
                "SELECT audience FROM source_folders WHERE id = $1", folder_id
            )
            document_access = await conn.fetchval(
                "SELECT access FROM documents WHERE id = $1", document_id
            )
            chunk_access = await conn.fetchval(
                "SELECT access FROM chunks WHERE document_id = $1", document_id
            )
            return list(folder_access), list(document_access), list(chunk_access), changed
        finally:
            await conn.close()

    folder_access, document_access, chunk_access, changed = asyncio.run(scenario())
    assert folder_access == ["everyone"]
    assert document_access == ["everyone"]
    assert chunk_access == ["everyone"]
    assert changed == 1
