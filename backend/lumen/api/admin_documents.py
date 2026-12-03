"""Admin documents API (DESIGN §18 `/api/admin/documents…`, task 2.2): list with
filters, detail with chunks, retry, exclude / include, access override, and the
**Why can these people see it?** explanation (task 4.4). Every change is audited. Runs as
`lumen_admin` behind `require_admin`."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, field_validator

from lumen import audit
from lumen.access.decide import explain_access
from lumen.access.explain import explain_document
from lumen.access.principals import parse_principals
from lumen.api.deps import (
    Conflict,
    NotFound,
    SignedIn,
    admin_connection,
    require_admin,
    settings_of,
)
from lumen.crypto.box import load_box
from lumen.ingest.reaccess import update_document_access
from lumen.jobs import queue
from lumen.search.query import search as run_search

router = APIRouter(prefix="/api/admin/documents", tags=["admin: documents"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]
Status = Literal["queued", "processing", "indexed", "held", "failed", "deleted", "excluded"]
PiiStatus = Literal["pending", "clean", "redacted", "held", "approved"]
USER_PRIORITY = 10  # DESIGN §7: user-triggered


class DocumentOut(BaseModel):
    id: uuid.UUID
    source_id: uuid.UUID
    source_name: str
    external_id: str
    title: str
    path: str | None
    mime_type: str | None
    status: Status
    pii_status: PiiStatus
    access: list[str]
    access_override: list[str] | None
    error: str | None
    size_bytes: int | None
    version: int
    indexed_at: datetime | None
    created_at: datetime
    chunk_count: int


class DocumentList(BaseModel):
    items: list[DocumentOut]
    total: int


class ChunkOut(BaseModel):
    id: uuid.UUID
    position: int
    heading: str | None
    page: int | None
    text: str
    token_count: int
    access: list[str]


class Findings(BaseModel):
    """Personal-data findings: types, counts and positions in the extracted text, never
    the values (DESIGN §5.2), plus the reviewer's decision if there is one."""

    class Position(BaseModel):
        type: str
        start: int
        end: int

    counts: dict[str, int] = {}
    sensitive: list[str] = []
    positions: list[Position] = []
    decision: dict[str, Any] | None = None


class ReviewPreviewOut(BaseModel):
    text: str
    truncated: bool


class HistoryEntry(BaseModel):
    id: int
    at: datetime
    actor_id: uuid.UUID | None
    action: str
    details: dict[str, Any]


class DocumentDetail(DocumentOut):
    access_from: str
    findings: Findings | None
    chunks: list[ChunkOut]
    review_preview: ReviewPreviewOut | None
    history: list[HistoryEntry]


class AccessOverride(BaseModel):
    access: list[str] | None  # None removes the override


class AccessStepOut(BaseModel):
    """One step of the access decision (DESIGN §6.3), in order."""

    name: Literal["override", "source_permissions", "rule", "default"]
    applies: bool
    used: bool
    access: list[str] | None
    rule_prefix: str | None


class CoveredPrincipalOut(BaseModel):
    """Who one principal of the document's access covers today."""

    principal: str
    kind: Literal["everyone", "public", "role", "group", "source", "user", "unknown"]
    name: str
    known: bool
    people: int  # active people
    through: list[str]  # for a role: the groups it is granted to


class AccessExplanationOut(BaseModel):
    """Why these people can see the document."""

    access: list[str]
    decided_by: Literal["override", "source_permissions", "rule", "default"]
    steps: list[AccessStepOut]
    principals: list[CoveredPrincipalOut]
    update_pending: bool
    warning: str | None


class AdminSearchIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)

    @field_validator("question")
    @classmethod
    def nonempty_question(cls, value: str) -> str:
        question = value.strip()
        if not question:
            raise ValueError("Enter a question.")
        return question


class AdminSearchResult(BaseModel):
    document_id: uuid.UUID
    source_name: str
    title: str
    external_id: str
    heading: str | None
    page: int | None
    text: str
    access: list[str]
    access_from: str
    score: float
    rerank_score: float | None


class AdminSearchOut(BaseModel):
    results: list[AdminSearchResult]


SELECT = """
    SELECT d.id, d.connector_id AS source_id, c.name AS source_name, d.external_id, d.title,
           d.path, d.mime_type, d.status, d.pii_status, d.access, d.access_override, d.error,
           d.size_bytes, d.version, d.indexed_at, d.created_at, d.pii_findings,
           d.review_preview_enc,
           (SELECT count(*) FROM chunks k WHERE k.document_id = d.id) AS chunk_count
    FROM documents d JOIN connectors c ON c.id = d.connector_id
"""


def to_out(row: asyncpg.Record) -> DocumentOut:
    """A documents row (from SELECT) as the API shape."""
    fields = {name: row[name] for name in DocumentOut.model_fields}
    return DocumentOut(**fields)


def findings_of(row: asyncpg.Record) -> Findings | None:
    """The stored findings record, as the API shape."""
    raw = row["pii_findings"]
    if raw is None:
        return None
    data = json.loads(raw) if isinstance(raw, str) else raw
    return Findings(**data)


async def load(conn: asyncpg.Connection, document_id: uuid.UUID) -> asyncpg.Record:
    """One document row, or 404."""
    row = await conn.fetchrow(SELECT + " WHERE d.id = $1", document_id)
    if row is None:
        raise NotFound("Document not found.")
    return row


async def queue_processing(conn: asyncpg.Connection, document_id: uuid.UUID) -> None:
    """Queue the document's process_document job (user-triggered)."""
    await queue.enqueue(
        conn,
        "process_document",
        {"document_id": str(document_id)},
        priority=USER_PRIORITY,
        unique_key=f"process_document:{document_id}",
    )


@router.get("")
async def list_documents(
    _: Admin,
    conn: Conn,
    source_id: uuid.UUID | None = None,
    status: Status | None = None,
    pii_status: PiiStatus | None = None,
    q: Annotated[
        str | None, Query(max_length=200, description="Part of the title or path.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentList:
    """Documents, newest first, with filters."""
    where = """
        WHERE ($1::uuid IS NULL OR d.connector_id = $1)
          AND ($2::text IS NULL OR d.status = $2)
          AND ($3::text IS NULL OR d.pii_status = $3)
          AND ($4::text IS NULL OR d.title ILIKE '%' || $4 || '%'
               OR d.external_id ILIKE '%' || $4 || '%'
               OR d.path ILIKE '%' || $4 || '%')
    """
    args = (source_id, status, pii_status, q)
    # Fixed SQL text; every filter value is a query parameter.
    total = await conn.fetchval("SELECT count(*) FROM documents d " + where, *args)  # noqa: S608
    rows = await conn.fetch(
        SELECT + where + " ORDER BY d.id DESC LIMIT $5 OFFSET $6", *args, limit, offset
    )
    return DocumentList(items=[to_out(row) for row in rows], total=total)


@router.post("/search")
async def search_documents(
    body: AdminSearchIn,
    request: Request,
    admin: Admin,
    conn: Conn,
) -> AdminSearchOut:
    """Search indexed passages across every document for an administrator."""
    results = await run_search(settings_of(request), body.question, [], admin=True)
    document_ids = list(dict.fromkeys(item.ranked.hit.document_id for item in results))
    sources = {}
    if document_ids:
        source_rows = await conn.fetch(
            "SELECT d.id, c.name FROM documents d JOIN connectors c ON c.id = d.connector_id "
            "WHERE d.id = ANY($1::uuid[])",
            document_ids,
        )
        sources = {row["id"]: row["name"] for row in source_rows}
    await audit.write(
        conn,
        admin.id,
        "search",
        target="admin:documents",
        details={
            "query_hash": hashlib.sha256(body.question.encode()).hexdigest(),
            "results": len(results),
        },
    )
    return AdminSearchOut(
        results=[
            AdminSearchResult(
                document_id=item.ranked.hit.document_id,
                source_name=sources[item.ranked.hit.document_id],
                title=item.ranked.hit.title,
                external_id=item.ranked.hit.external_id,
                heading=item.ranked.hit.heading,
                page=item.ranked.hit.page,
                text=item.ranked.hit.text,
                access=item.ranked.hit.access,
                access_from=item.access_from,
                score=item.ranked.hit.score,
                rerank_score=item.ranked.rerank_score,
            )
            for item in results
        ]
    )


@router.get("/{document_id}")
async def get_document(
    document_id: uuid.UUID, request: Request, _: Admin, conn: Conn
) -> DocumentDetail:
    """One document with its chunks, its findings and where its access comes from."""
    row = await load(conn, document_id)
    chunks = await conn.fetch(
        "SELECT id, position, heading, page, text, token_count, access FROM chunks "
        "WHERE document_id = $1 ORDER BY position",
        document_id,
    )
    history_rows = await conn.fetch(
        "SELECT id, at, actor_id, action, details FROM audit_log "
        "WHERE target = $1 ORDER BY at DESC, id DESC LIMIT 50",
        f"document:{document_id}",
    )
    history = [
        HistoryEntry(
            **{
                **dict(event),
                "details": (
                    json.loads(event["details"])
                    if isinstance(event["details"], str)
                    else event["details"]
                ),
            }
        )
        for event in history_rows
    ]
    preview = None
    if row["status"] == "held" and row["review_preview_enc"] is not None:
        box = await load_box(conn, settings_of(request))
        content = json.loads(box.decrypt("files", row["review_preview_enc"]))
        preview = ReviewPreviewOut(**content)
    return DocumentDetail(
        **to_out(row).model_dump(),
        access_from=await explain_access(conn, document_id),
        findings=findings_of(row),
        chunks=[ChunkOut(**dict(chunk)) for chunk in chunks],
        review_preview=preview,
        history=history,
    )


@router.get("/{document_id}/access")
async def explain_document_access(
    document_id: uuid.UUID, _: Admin, conn: Conn
) -> AccessExplanationOut:
    """Why can these people see it? The decision's steps, which one decided, and who each
    principal covers. `update_pending`: a rule changed and the worker is still applying it."""
    explanation = await explain_document(conn, document_id)
    if explanation is None:
        raise NotFound("Document not found.")
    return AccessExplanationOut(
        access=list(explanation.access),
        decided_by=explanation.decided_by,
        steps=[
            AccessStepOut(
                name=step.name,
                applies=step.applies,
                used=step.used,
                access=None if step.access is None else list(step.access),
                rule_prefix=step.rule_prefix,
            )
            for step in explanation.steps
        ],
        principals=[
            CoveredPrincipalOut(
                principal=item.principal,
                kind=item.kind,
                name=item.name,
                known=item.known,
                people=item.people,
                through=list(item.through),
            )
            for item in explanation.principals
        ],
        update_pending=explanation.update_pending,
        warning=explanation.warning,
    )


@router.post("/{document_id}/retry")
async def retry(document_id: uuid.UUID, admin: Admin, conn: Conn) -> DocumentOut:
    """Process the document again from its stored original."""
    row = await load(conn, document_id)
    if row["status"] in ("deleted", "excluded"):
        raise Conflict(f"A {row['status']} document can't be processed again.")
    async with conn.transaction():
        # Without the hash, processing does every step again (extract to embed).
        await conn.execute(
            "UPDATE documents SET status = 'queued', error = NULL, content_hash = NULL, "
            "review_preview_enc = NULL "
            "WHERE id = $1",
            document_id,
        )
        await queue_processing(conn, document_id)
        await audit.write(conn, admin.id, "document.retry", target=f"document:{document_id}")
    return to_out(await load(conn, document_id))


async def exclude_document(
    conn: asyncpg.Connection, document_id: uuid.UUID, admin: SignedIn, action: str
) -> None:
    """Status `excluded`, no chunks (in one transaction), audited as `action`."""
    async with conn.transaction():
        await conn.execute("DELETE FROM chunks WHERE document_id = $1", document_id)
        await conn.execute(
            "UPDATE documents SET status = 'excluded', error = NULL, review_preview_enc = NULL "
            "WHERE id = $1",
            document_id,
        )
        if action == "document.exclude":
            await audit.write(conn, admin.id, action, target=f"document:{document_id}")


@router.post("/{document_id}/exclude")
async def exclude(document_id: uuid.UUID, admin: Admin, conn: Conn) -> DocumentOut:
    """Never index this document: its chunks go now, and uploading it again is refused
    until it is included again."""
    row = await load(conn, document_id)
    if row["status"] == "deleted":
        raise Conflict("A deleted document can't be excluded.")
    await exclude_document(conn, document_id, admin, "document.exclude")
    return to_out(await load(conn, document_id))


@router.post("/{document_id}/include")
async def include(document_id: uuid.UUID, admin: Admin, conn: Conn) -> DocumentOut:
    """Undo an exclusion: the stored original is processed (and screened) again."""
    row = await load(conn, document_id)
    if row["status"] != "excluded":
        raise Conflict("Only an excluded document can be included again.")
    async with conn.transaction():
        await conn.execute(
            "UPDATE documents SET status = 'queued', content_hash = NULL, "
            "review_preview_enc = NULL, "
            "pii_findings = pii_findings - 'decision' WHERE id = $1",
            document_id,
        )
        await queue_processing(conn, document_id)
        await audit.write(conn, admin.id, "document.include", target=f"document:{document_id}")
    return to_out(await load(conn, document_id))


@router.put("/{document_id}/access-override")
async def set_access_override(
    document_id: uuid.UUID, body: AccessOverride, admin: Admin, conn: Conn
) -> DocumentOut:
    """Set (or remove, with `null`) who may read this one document; it wins over rules
    and defaults (§6.3). The document and its chunks change at once."""
    await load(conn, document_id)
    override = parse_principals(body.access) if body.access is not None else None
    async with conn.transaction():
        await conn.execute(
            "UPDATE documents SET access_override = $2 WHERE id = $1", document_id, override
        )
        access = await update_document_access(conn, document_id)
        await audit.write(
            conn,
            admin.id,
            "access.override",
            target=f"document:{document_id}",
            details={"override": override, "access": access},
        )
    return to_out(await load(conn, document_id))
