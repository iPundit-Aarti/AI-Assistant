"""What `lumen sources` and `lumen documents` show, and deleting from the command line.

Listing connects as `lumen_admin` (DESIGN §5.6: admin screens that list all documents);
deleting writes as `lumen_worker`, like ingestion.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg

from lumen.config import Settings
from lumen.db.health import dsn_for
from lumen.errors import LumenError
from lumen.ingest.delete import delete_document

STATUS_ORDER = ("queued", "processing", "indexed", "held", "failed", "deleted")


class UnknownSource(LumenError):
    """No source has that name."""

    code = "unknown_source"


@dataclass(frozen=True)
class SourceRow:
    name: str
    type: str
    default_access: list[str]
    counts: dict[str, int]  # status -> documents, in STATUS_ORDER


@dataclass(frozen=True)
class DocumentRow:
    id: uuid.UUID
    source: str
    external_id: str
    status: str
    pii_status: str
    chunks: int
    error: str | None


async def _connect(url: str, settings: Settings) -> asyncpg.Connection:
    return await asyncpg.connect(dsn_for(url, settings))


async def list_sources(settings: Settings) -> list[SourceRow]:
    """Every source with its document counts per status."""
    conn = await _connect(settings.database.admin_url, settings)
    try:
        rows = await conn.fetch(
            """
            SELECT c.id, c.name, c.type, c.default_access, d.status, count(d.id) AS n
            FROM connectors c LEFT JOIN documents d ON d.connector_id = c.id
            GROUP BY c.id, c.name, c.type, c.default_access, d.status
            ORDER BY c.name, c.id
            """
        )
    finally:
        await conn.close()
    sources: dict[uuid.UUID, SourceRow] = {}
    for row in rows:
        source = sources.setdefault(
            row["id"], SourceRow(row["name"], row["type"], list(row["default_access"]), {})
        )
        if row["status"]:
            source.counts[row["status"]] = row["n"]
    for source in sources.values():
        ordered = {s: source.counts[s] for s in STATUS_ORDER if s in source.counts}
        source.counts.clear()
        source.counts.update(ordered)
    return list(sources.values())


async def list_documents(
    settings: Settings, source: str | None, status: str | None, limit: int
) -> list[DocumentRow]:
    """Documents, newest first, optionally of one source and one status."""
    conn = await _connect(settings.database.admin_url, settings)
    try:
        if source is not None and not await conn.fetchval(
            "SELECT EXISTS (SELECT FROM connectors WHERE name = $1)", source
        ):
            raise UnknownSource(f"No source called {source!r}. See `lumen sources`.")
        rows = await conn.fetch(
            """
            SELECT d.id, c.name AS source, d.external_id, d.status, d.pii_status, d.error,
                   (SELECT count(*) FROM chunks k WHERE k.document_id = d.id) AS chunks
            FROM documents d JOIN connectors c ON c.id = d.connector_id
            WHERE ($1::text IS NULL OR c.name = $1) AND ($2::text IS NULL OR d.status = $2)
            ORDER BY d.id DESC
            LIMIT $3
            """,
            source,
            status,
            limit,
        )
    finally:
        await conn.close()
    return [
        DocumentRow(
            r["id"],
            r["source"],
            r["external_id"],
            r["status"],
            r["pii_status"],
            r["chunks"],
            r["error"],
        )
        for r in rows
    ]


async def delete_documents(
    settings: Settings, ids: list[uuid.UUID]
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """(deleted, not found or already deleted)."""
    conn = await _connect(settings.database.worker_url, settings)
    deleted: list[uuid.UUID] = []
    missing: list[uuid.UUID] = []
    try:
        for document_id in ids:
            (deleted if await delete_document(conn, document_id) else missing).append(document_id)
    finally:
        await conn.close()
    return deleted, missing
