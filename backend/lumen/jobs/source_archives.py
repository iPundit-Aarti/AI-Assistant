"""Background archive jobs for large stored source files."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from pathlib import Path
from typing import Any

from lumen import audit
from lumen.crypto.box import load_box
from lumen.errors import LumenError
from lumen.jobs.registry import JobContext, job
from lumen.source_archives import make_archive
from lumen.storage import FileStore


@job("archive_source", concurrency=1)
async def archive_source(payload: dict[str, Any], ctx: JobContext) -> None:
    """Archive a stored file before deleting its searchable document and chunks."""
    archive_id = uuid.UUID(payload["archive_id"])
    document_id = uuid.UUID(payload["document_id"])
    admin_id = uuid.UUID(payload["admin_id"])
    archive_path: str | None = None
    original_path: str | None = None
    committed = False
    async with ctx.db.acquire() as conn:
        box = await load_box(conn, ctx.settings)
        store = FileStore(Path(ctx.settings.storage.files_path), box)
        try:
            async with conn.transaction():
                archive = await conn.fetchrow(
                    "SELECT status,name FROM source_archives WHERE id=$1 FOR UPDATE",
                    archive_id,
                )
                if archive is None or archive["status"] != "processing":
                    return
                document = await conn.fetchrow(
                    "SELECT d.id,d.title,d.file_path,d.size_bytes FROM documents d "
                    "JOIN connectors c ON c.id=d.connector_id "
                    "WHERE d.id=$1 AND d.status<>'deleted' AND c.type='upload' FOR UPDATE OF d",
                    document_id,
                )
                if document is None or not document["file_path"]:
                    await conn.execute(
                        "UPDATE source_archives SET status='failed' WHERE id=$1", archive_id
                    )
                    return
                original_path = document["file_path"]
                stored_copy = await asyncio.to_thread(store.open, original_path)
                archive_bytes = await asyncio.to_thread(
                    make_archive, document["title"], stored_copy
                )
                archive_path = await asyncio.to_thread(store.save, archive_bytes, archive["name"])
                await conn.execute(
                    "UPDATE source_archives SET status='ready',size_bytes=$2,hash=$3,"
                    "file_path=$4 WHERE id=$1",
                    archive_id,
                    len(archive_bytes),
                    hashlib.sha256(archive_bytes).hexdigest(),
                    archive_path,
                )
                await conn.execute("DELETE FROM documents WHERE id=$1", document_id)
                await audit.write(
                    conn,
                    admin_id,
                    "source_archive.create",
                    target=f"source-archive:{archive_id}",
                    details={"archive_id": str(archive_id), "document_id": str(document_id)},
                )
            committed = True
        except (LumenError, OSError):
            await conn.execute(
                "UPDATE source_archives SET status='failed',file_path=NULL WHERE id=$1",
                archive_id,
            )
            return
        finally:
            if archive_path and not committed:
                await asyncio.to_thread(store.delete, archive_path)
    if original_path:
        await asyncio.to_thread(store.delete, original_path)
