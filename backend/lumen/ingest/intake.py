"""Taking items from a connector into Lumen (DESIGN §8.1, first half): store the original,
create or update the `documents` row with status `queued`, and queue one
`process_document` job for it. Processing (extract, screen, chunk, embed) is task 1.10.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import structlog

from lumen.connectors.base import Connector, Deleted, FetchedItem, ItemRef, ItemRejected, Skipped
from lumen.errors import LumenError
from lumen.ids import uuid7
from lumen.ingest.delete import delete_by_external_id
from lumen.ingest.filetypes import check_content, name_for_storage
from lumen.jobs import queue
from lumen.storage import FileStore

USER_PRIORITY = 10  # DESIGN §7: user-triggered jobs run first
FOLLOW_UP_DELAY = timedelta(seconds=30)

log = structlog.get_logger(__name__)


class SourceAccessConflict(LumenError):
    """An existing source was named with different access than it has."""

    code = "source_access_conflict"


@dataclass
class IngestReport:
    """What one ingest run did, for the person who started it."""

    source_id: uuid.UUID
    source_created: bool
    source_access: list[str]
    queued: list[str] = field(default_factory=list)  # external IDs
    skipped: list[Skipped] = field(default_factory=list)

    @property
    def rejected(self) -> list[Skipped]:
        """Items refused by a limit or check (the run counts as failed)."""
        return [item for item in self.skipped if item.error]


async def upload_source(
    conn: asyncpg.Connection, name: str, access: list[str] | None
) -> tuple[uuid.UUID, bool, list[str]]:
    """The upload source called `name`: (id, created now, its default access). A new
    source gets `access` (or `everyone`, the §5.2 default). An existing one is reused;
    asking for other access is refused, because that would change who can read every
    document already in it."""
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('upload_source:' || $1))", name)
        row = await conn.fetchrow(
            "SELECT id, default_access FROM connectors WHERE type = 'upload' AND name = $1 "
            "ORDER BY created_at LIMIT 1",
            name,
        )
        if row is not None:
            existing = sorted(row["default_access"])
            if access is not None and sorted(access) != existing:
                raise SourceAccessConflict(
                    f"Source {name!r} already has access {', '.join(existing) or '(nobody)'}. "
                    "Leave out --access to add files to it, change its access in the portal, "
                    "or choose another --source."
                )
            return row["id"], False, existing
        source_id = uuid7()
        default_access = access if access is not None else ["everyone"]
        await conn.execute(
            "INSERT INTO connectors (id, type, name, config, default_access) "
            "VALUES ($1, 'upload', $2, '{}'::jsonb, $3)",
            source_id,
            name,
            default_access,
        )
        return source_id, True, sorted(default_access)


async def ingest(
    conn: asyncpg.Connection,
    connector: Connector,
    source_id: uuid.UUID,
    store: FileStore,
    report: IngestReport,
    cursor: dict[str, Any] | None = None,
) -> IngestReport:
    """Store and queue every item the connector lists (changed since `cursor`)."""
    existing: dict[str, tuple[int | None, datetime | None]] = {}
    if connector.detect_changes_by_metadata:
        existing = {
            row["external_id"]: (row["size_bytes"], row["source_updated_at"])
            for row in await conn.fetch(
                "SELECT external_id, size_bytes, source_updated_at FROM documents "
                "WHERE connector_id = $1 AND status <> 'deleted'",
                source_id,
            )
        }
    async for found in connector.list_changes(cursor):
        if isinstance(found, Skipped):
            report.skipped.append(found)
        elif isinstance(found, Deleted):
            await delete_by_external_id(conn, source_id, found.external_id)
            existing.pop(found.external_id, None)
        elif await _is_excluded(conn, source_id, found.external_id):
            # An admin excluded it: never stored or indexed again until included (2.2).
            report.skipped.append(Skipped(found.external_id, "excluded by an admin"))
        else:
            if (
                connector.detect_changes_by_metadata
                and found.size_bytes is not None
                and found.updated_at is not None
                and existing.get(found.external_id) == (found.size_bytes, found.updated_at)
            ):
                continue
            try:
                item = await connector.fetch(found)
                if item.content is not None:
                    check_content(found.external_id, item.mime_type, item.content)
            except ItemRejected as error:
                report.skipped.append(Skipped(found.external_id, str(error), error=True))
                continue
            await queue_document(conn, source_id, found, item, store)
            if connector.detect_changes_by_metadata:
                existing[found.external_id] = (item.size_bytes, item.updated_at)
            report.queued.append(found.external_id)
    log.info(
        "ingest_finished",
        source=str(source_id),
        queued=len(report.queued),
        skipped=len(report.skipped) - len(report.rejected),
        rejected=len(report.rejected),
    )
    return report


async def _is_excluded(conn: asyncpg.Connection, source_id: uuid.UUID, external_id: str) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT EXISTS (SELECT FROM documents WHERE connector_id = $1 AND external_id = $2 "
            "AND status = 'excluded')",
            source_id,
            external_id,
        )
    )


async def queue_document(
    conn: asyncpg.Connection,
    source_id: uuid.UUID,
    ref: ItemRef,
    item: FetchedItem,
    store: FileStore,
    *,
    folder_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Save the original, create or update its document (status `queued`, access empty
    until processing decides it: fail closed) and queue its process_document job.
    Returns the document ID."""
    content = item.content if item.content is not None else (item.text or "").encode("utf-8")
    stored = store.save(content, name_for_storage(ref.external_id, item.mime_type))
    try:
        async with conn.transaction():
            document_id, old_file = await _upsert_document(
                conn, source_id, item, stored, content, folder_id=folder_id
            )
            await _queue_processing(conn, document_id)
    except BaseException:
        store.delete(stored)  # no row points at it
        raise
    if old_file and old_file != stored:
        store.delete(old_file)
    return document_id


async def _queue_processing(conn: asyncpg.Connection, document_id: uuid.UUID) -> None:
    """Queue the document's process_document job. If one is already running, it may have
    read the old copy: queue a follow-up that starts after it (the running job also
    starts again if it notices the new copy before saving)."""
    key = f"process_document:{document_id}"
    payload = {"document_id": str(document_id)}
    if await queue.enqueue(
        conn, "process_document", payload, priority=USER_PRIORITY, unique_key=key
    ):
        return
    running = await conn.fetchval(
        "SELECT EXISTS (SELECT FROM jobs WHERE unique_key = $1 AND status = 'running')", key
    )
    if running:
        await queue.enqueue(
            conn,
            "process_document",
            payload,
            priority=USER_PRIORITY,
            unique_key=f"{key}:again",
            run_after=datetime.now(UTC) + FOLLOW_UP_DELAY,
        )


async def _upsert_document(
    conn: asyncpg.Connection,
    source_id: uuid.UUID,
    item: FetchedItem,
    stored: str,
    content: bytes,
    *,
    folder_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID, str | None]:
    """(document ID, the file it pointed at before, if any)."""
    existing = await conn.fetchrow(
        "SELECT id, file_path FROM documents WHERE connector_id = $1 AND external_id = $2 "
        "FOR UPDATE",
        source_id,
        item.external_id,
    )
    values = (
        item.path,
        item.url,
        item.title,
        item.mime_type,
        item.updated_at,
        stored,
        len(content),
    )
    if existing is None:
        document_id = uuid7()
        await conn.execute(
            """
            INSERT INTO documents (id, connector_id, external_id, path, url, title, mime_type,
                                   source_updated_at, file_path, size_bytes, access, status,
                                   folder_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, '{}', 'queued', $11)
            """,
            document_id,
            source_id,
            item.external_id,
            *values,
            folder_id,
        )
        return document_id, None
    await conn.execute(
        """
        UPDATE documents
        SET path = $2, url = $3, title = $4, mime_type = $5, source_updated_at = $6,
            file_path = $7, size_bytes = $8, folder_id = coalesce($9, folder_id),
            status = 'queued', error = NULL
        WHERE id = $1
        """,
        existing["id"],
        *values,
        folder_id,
    )
    return existing["id"], existing["file_path"]
