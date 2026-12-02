"""Deletions (DESIGN §8.8): a deleted document loses its chunks at once and gets status
`deleted`; its original in the files folder is removed after 7 days (`delete_original`
job). `check_deletions` is the daily check that compares a source's current IDs with
the stored documents, with guards so a bad listing can't wipe a source.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import structlog

from lumen.connectors.base import Connector
from lumen.jobs import queue
from lumen.jobs.registry import JobContext, job
from lumen.storage import FileStore

log = structlog.get_logger(__name__)

KEEP_ORIGINALS = timedelta(days=7)
# Guards for the daily check: a source that suddenly lists nothing, or loses more than
# half of its documents at once (when it has more than a few), is far more likely to be
# a broken listing (an API outage, an expired login) than real deletions.
MAX_DELETED_SHARE = 0.5
SMALL_SOURCE = 10


async def delete_document(conn: asyncpg.Connection, document_id: uuid.UUID) -> bool:
    """Delete one document's chunks and mark it `deleted`, in one transaction. Returns
    False if it was missing or already deleted."""
    async with conn.transaction():
        row = await conn.fetchrow(
            "SELECT file_path FROM documents WHERE id = $1 AND status <> 'deleted' FOR UPDATE",
            document_id,
        )
        if row is None:
            return False
        await conn.execute("DELETE FROM chunks WHERE document_id = $1", document_id)
        # The hash goes too: the same file uploaded again must be processed again.
        await conn.execute(
            "UPDATE documents SET status = 'deleted', content_hash = NULL, file_path = NULL, "
            "error = NULL, review_preview_enc = NULL WHERE id = $1",
            document_id,
        )
        if row["file_path"]:
            await queue.enqueue(
                conn,
                "delete_original",
                {"file_path": row["file_path"]},
                unique_key=f"delete_original:{row['file_path']}",
                run_after=datetime.now(UTC) + KEEP_ORIGINALS,
            )
    log.info("document_deleted", document=str(document_id))
    return True


async def delete_by_external_id(
    conn: asyncpg.Connection, source_id: uuid.UUID, external_id: str
) -> bool:
    """`delete_document` for the item a source reported as removed."""
    document_id = await conn.fetchval(
        "SELECT id FROM documents WHERE connector_id = $1 AND external_id = $2",
        source_id,
        external_id,
    )
    return document_id is not None and await delete_document(conn, document_id)


@job("delete_original")
async def delete_original(payload: dict[str, Any], ctx: JobContext) -> None:
    """Remove a deleted document's original from the files folder."""
    FileStore(ctx.settings.storage.files_path).delete(payload["file_path"])


@dataclass
class DeletionCheck:
    """What the daily check did for one source."""

    deleted: list[str] = field(default_factory=list)  # external IDs
    refused: str | None = None  # why nothing was deleted, if the listing looked wrong


async def check_deletions(
    conn: asyncpg.Connection, connector: Connector, source_id: uuid.UUID
) -> DeletionCheck:
    """Delete the documents whose IDs the source no longer lists (§8.8), unless the
    connector can't list all IDs or the listing looks broken."""
    if not type(connector).lists_all_ids:
        return DeletionCheck(refused="this source can't list all its items")
    current = {external_id async for external_id in connector.list_all_ids()}
    stored = {
        row["external_id"]: row["id"]
        for row in await conn.fetch(
            "SELECT id, external_id FROM documents WHERE connector_id = $1 AND status <> 'deleted'",
            source_id,
        )
    }
    missing = sorted(set(stored) - current)
    if stored and not current:
        return _refuse(source_id, f"the source listed no items but {len(stored)} are stored")
    if len(stored) > SMALL_SOURCE and len(missing) > len(stored) * MAX_DELETED_SHARE:
        return _refuse(
            source_id,
            f"{len(missing)} of {len(stored)} documents would be deleted at once "
            f"(more than {MAX_DELETED_SHARE:.0%}); delete them in the portal if this is right",
        )
    result = DeletionCheck()
    for external_id in missing:
        if await delete_document(conn, stored[external_id]):
            result.deleted.append(external_id)
    return result


def _refuse(source_id: uuid.UUID, reason: str) -> DeletionCheck:
    log.warning("deletion_check_refused", source=str(source_id), reason=reason)
    return DeletionCheck(refused=reason)
