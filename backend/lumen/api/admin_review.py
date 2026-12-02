"""Personal-data review (DESIGN §8.4, §18 `/api/admin/review…`, task 2.2): the held
documents with their finding types and positions, and the reviewer's four choices:

- **Approve**: index as is, with the access the rules give it;
- **Redact**: replace the findings with labels like `[PERSON]`, then index;
- **Restrict**: index for the chosen principals only (an access override);
- **Exclude**: never index.

A decision is stored with the content it was made on (developer's decision,
2026-12-02): uploading the same file keeps it, a changed file is screened again.
Every decision is audited. Security critical.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from lumen import audit
from lumen.access.principals import parse_principals
from lumen.api.admin_documents import (
    SELECT,
    DocumentOut,
    Findings,
    exclude_document,
    findings_of,
    load,
    queue_processing,
    to_out,
)
from lumen.api.deps import SignedIn, admin_connection, require_admin
from lumen.errors import LumenError

router = APIRouter(prefix="/api/admin/review", tags=["admin: review"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]
Choice = Literal["approve", "redact", "restrict", "exclude"]


class NotHeld(LumenError):
    code = "not_held"
    status = 409


class RolesRequired(LumenError):
    code = "roles_required"


class HeldOut(BaseModel):
    id: uuid.UUID
    source_id: uuid.UUID
    source_name: str
    external_id: str
    title: str
    access: list[str]
    created_at: datetime
    findings: Findings | None


class HeldList(BaseModel):
    items: list[HeldOut]
    total: int


class Decision(BaseModel):
    choice: Choice
    access: list[str] | None = None  # Restrict: who may read it (required)


class BulkDecision(Decision):
    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class BulkSkipped(BaseModel):
    id: uuid.UUID
    reason: str


class BulkOut(BaseModel):
    decided: list[uuid.UUID]
    skipped: list[BulkSkipped]


@router.get("")
async def list_held(
    _: Admin,
    conn: Conn,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> HeldList:
    """Held documents, oldest first (they have waited longest)."""
    total = await conn.fetchval("SELECT count(*) FROM documents WHERE status = 'held'")
    rows = await conn.fetch(
        SELECT + " WHERE d.status = 'held' ORDER BY d.id LIMIT $1 OFFSET $2", limit, offset
    )
    return HeldList(
        items=[
            HeldOut(
                **{name: row[name] for name in HeldOut.model_fields if name != "findings"},
                findings=findings_of(row),
            )
            for row in rows
        ],
        total=total,
    )


async def apply_decision(
    conn: asyncpg.Connection, document_id: uuid.UUID, body: Decision, admin: SignedIn
) -> None:
    """Record one decision and act on it (in one transaction)."""
    access = parse_principals(body.access) if body.access else None
    if body.choice == "restrict" and not access:
        raise RolesRequired("Restrict needs the roles (or other principals) who may read it.")
    async with conn.transaction():
        row = await conn.fetchrow(
            "SELECT status, content_hash FROM documents WHERE id = $1 FOR UPDATE", document_id
        )
        if row is None or row["status"] != "held":
            raise NotHeld("Only a held document can be decided.")
        decision = {
            "choice": body.choice,
            "content_hash": row["content_hash"],
            "by": str(admin.id),
            "at": datetime.now(UTC).isoformat(),
        }
        await conn.execute(
            "UPDATE documents SET pii_findings = jsonb_set(coalesce(pii_findings, '{}'), "
            "'{decision}', $2::jsonb) WHERE id = $1",
            document_id,
            json.dumps(decision),
        )
        if body.choice == "exclude":
            await exclude_document(conn, document_id, admin, "pii.decision")
        else:
            if body.choice == "restrict":
                await conn.execute(
                    "UPDATE documents SET access_override = $2 WHERE id = $1", document_id, access
                )
            # Processing runs every step again and applies the decision, which matches
            # the content hash it was made on.
            await conn.execute(
                "UPDATE documents SET status = 'queued', content_hash = NULL, "
                "review_preview_enc = NULL WHERE id = $1",
                document_id,
            )
            await queue_processing(conn, document_id)
        details: dict[str, object] = {"choice": body.choice}
        if access:
            details["access"] = access
        await audit.write(
            conn, admin.id, "pii.decision", target=f"document:{document_id}", details=details
        )


@router.post("/bulk")
async def decide_many(body: BulkDecision, admin: Admin, conn: Conn) -> BulkOut:
    """The same decision for several held documents; each is audited on its own."""
    decided: list[uuid.UUID] = []
    skipped: list[BulkSkipped] = []
    for document_id in dict.fromkeys(body.document_ids):
        try:
            await apply_decision(conn, document_id, body, admin)
            decided.append(document_id)
        except NotHeld as error:
            skipped.append(BulkSkipped(id=document_id, reason=str(error)))
    return BulkOut(decided=decided, skipped=skipped)


@router.post("/{document_id}")
async def decide(document_id: uuid.UUID, body: Decision, admin: Admin, conn: Conn) -> DocumentOut:
    """Approve, Redact, Restrict or Exclude one held document."""
    await load(conn, document_id)
    await apply_decision(conn, document_id, body, admin)
    return to_out(await load(conn, document_id))
