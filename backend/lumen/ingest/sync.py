"""The `sync_connector` job (DESIGN §8.1, left column): list the source's changes since
its cursor, store and queue new or changed items, mark reported deletions, save the
cursor. "Sync now" in the portal queues it (task 2.2); schedules come with the
connectors of phase 3. Uploads have nothing to sync: their files arrive by upload.
A SQL source in personal dataset mode fills its personal dataset instead (task 4.5).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import asyncpg
import structlog

from lumen.config import Settings
from lumen.connectors.base import Connector, ConnectorContext
from lumen.crypto.box import Box, load_box
from lumen.ingest.intake import IngestReport, ingest
from lumen.jobs import queue
from lumen.jobs.registry import JobContext, job
from lumen.personal.datasets import sync_from_source
from lumen.plugins.registry import load_plugins, make_connector
from lumen.storage import FileStore

log = structlog.get_logger(__name__)

USER_PRIORITY = 10  # DESIGN §7: user-triggered


def decrypt_secrets(box: Box, sealed: bytes | None) -> dict[str, Any]:
    """A source's credentials (stored encrypted with the `secrets` key, §19.3)."""
    if not sealed:
        return {}
    secrets: dict[str, Any] = json.loads(box.decrypt("secrets", sealed))
    return secrets


def encrypt_secrets(box: Box, secrets: dict[str, Any]) -> bytes | None:
    """What `connectors.secrets_enc` stores (None when there are no secrets)."""
    return box.encrypt("secrets", json.dumps(secrets).encode()) if secrets else None


async def connector_for(
    conn: asyncpg.Connection, source_id: uuid.UUID, settings: Settings
) -> tuple[Connector, asyncpg.Record]:
    """The connector object for a stored source, with its secrets decrypted."""
    row = await conn.fetchrow("SELECT * FROM connectors WHERE id = $1", source_id)
    if row is None:
        raise LookupError(f"source {source_id} not found")
    load_plugins()
    box = await load_box(conn, settings)
    config = json.loads(row["config"]) if isinstance(row["config"], str) else row["config"]
    connector = make_connector(
        row["type"],
        config or {},
        decrypt_secrets(box, row["secrets_enc"]),
        ConnectorContext(settings=settings, connector_id=source_id),
    )
    return connector, row


async def queue_sync(conn: asyncpg.Connection, source_id: uuid.UUID) -> bool:
    """Queue a sync of the source; False if one is already waiting or running."""
    job_id = await queue.enqueue(
        conn,
        "sync_connector",
        {"source_id": str(source_id)},
        priority=USER_PRIORITY,
        unique_key=f"sync_connector:{source_id}",
    )
    return job_id is not None


@job("sync_connector")
async def sync_connector(payload: dict[str, Any], ctx: JobContext) -> None:
    """Sync one source (see the module docstring)."""
    source_id = uuid.UUID(payload["source_id"])
    async with ctx.db.acquire() as conn:
        connector, row = await connector_for(conn, source_id, ctx.settings)
        cursor = json.loads(row["cursor"]) if isinstance(row["cursor"], str) else row["cursor"]
        box = await load_box(conn, ctx.settings)
        if getattr(connector.settings, "mode", None) == "personal_dataset":
            # §9.7: rows go to the personal dataset, never to documents or chunks.
            counts = await sync_from_source(conn, box, connector, source_id, cursor)
            await _save_cursor(conn, source_id, connector)
            log.info("personal_source_synced", source=str(source_id), rows=counts.rows)
            return
        store = FileStore(ctx.settings.storage.files_path, box)
        report = IngestReport(source_id, False, list(row["default_access"]))
        await ingest(conn, connector, source_id, store, report, cursor)
        await _save_cursor(conn, source_id, connector)
    log.info("source_synced", source=str(source_id), queued=len(report.queued))


async def _save_cursor(
    conn: asyncpg.Connection, source_id: uuid.UUID, connector: Connector
) -> None:
    await conn.execute(
        "UPDATE connectors SET cursor = $2::jsonb, last_sync_at = now() WHERE id = $1",
        source_id,
        json.dumps(connector.new_cursor()),
    )
