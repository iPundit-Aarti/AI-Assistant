"""The audit log in the portal (task 6.2, DESIGN §17.3 Audit, §19.1): search it and export
it as CSV. Read only: the database logins can't change or delete audit rows. Each export is
itself audited (`audit.export`, with the filters used).

CSV cells that a spreadsheet would run as a formula (starting with `=`, `+`, `-`, `@`, tab
or carriage return) get a leading `'`, so an exported log can't run code when opened.
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

import asyncpg
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel

from lumen import audit
from lumen.api.deps import SignedIn, admin_connection, require_admin

router = APIRouter(prefix="/api/admin/audit", tags=["admin: audit"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]

EXPORT_LIMIT = 100_000
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
CSV_COLUMNS = ("id", "at", "actor_email", "actor_id", "action", "target", "details")


class AuditEntry(BaseModel):
    id: int
    at: datetime
    actor_id: uuid.UUID | None
    actor_email: str | None  # None for the system, or an account deleted since
    action: str
    target: str | None
    details: dict[str, Any]


class AuditPage(BaseModel):
    items: list[AuditEntry]
    total: int


class AuditFilters(BaseModel):
    """Search terms; every one given must match."""

    q: str | None = None  # in the action, target, actor's email or details
    action: str | None = None  # exact action, e.g. `source.create`
    actor: str | None = None  # part of the actor's email
    since: datetime | None = None
    until: datetime | None = None


def _like(text: str | None) -> str | None:
    """A LIKE pattern matching `text` anywhere, its own `%` and `_` taken literally."""
    if not text or not text.strip():
        return None
    escaped = text.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# Fixed SQL; every filter is a parameter ($1–$5).
WHERE = """
    ($1::text IS NULL OR a.action ILIKE $1 OR a.target ILIKE $1 OR u.email::text ILIKE $1
        OR a.details::text ILIKE $1)
    AND ($2::text IS NULL OR a.action = $2)
    AND ($3::text IS NULL OR u.email::text ILIKE $3)
    AND ($4::timestamptz IS NULL OR a.at >= $4)
    AND ($5::timestamptz IS NULL OR a.at < $5)
"""
FROM = "FROM audit_log a LEFT JOIN users u ON u.id = a.actor_id"


def _arguments(filters: AuditFilters) -> list[Any]:
    return [
        _like(filters.q),
        (filters.action or "").strip() or None,
        _like(filters.actor),
        filters.since,
        filters.until,
    ]


def _entry(row: asyncpg.Record) -> AuditEntry:
    details = row["details"]
    return AuditEntry(
        id=row["id"],
        at=row["at"],
        actor_id=row["actor_id"],
        actor_email=row["actor_email"],
        action=row["action"],
        target=row["target"],
        details=json.loads(details) if isinstance(details, str) else dict(details or {}),
    )


async def _rows(
    conn: asyncpg.Connection, filters: AuditFilters, limit: int, offset: int
) -> list[asyncpg.Record]:
    return list(
        await conn.fetch(
            f"SELECT a.id, a.at, a.actor_id, u.email::text AS actor_email, a.action, a.target, "  # noqa: S608
            f"a.details {FROM} WHERE {WHERE} ORDER BY a.at DESC, a.id DESC LIMIT $6 OFFSET $7",
            *_arguments(filters),
            limit,
            offset,
        )
    )


@router.get("")
async def search_audit(
    _: Admin,
    conn: Conn,
    filters: Annotated[AuditFilters, Query()],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditPage:
    """Audit entries matching the filters, newest first."""
    total = await conn.fetchval(f"SELECT count(*) {FROM} WHERE {WHERE}", *_arguments(filters))  # noqa: S608
    rows = await _rows(conn, filters, limit, offset)
    return AuditPage(items=[_entry(row) for row in rows], total=total)


@router.get("/actions")
async def list_actions(_: Admin, conn: Conn) -> list[str]:
    """Every action that appears in the log (for the filter)."""
    rows = await conn.fetch("SELECT DISTINCT action FROM audit_log ORDER BY action")
    return [row["action"] for row in rows]


def safe_cell(value: str) -> str:
    """A CSV cell a spreadsheet shows as text, never runs as a formula."""
    return f"'{value}" if value.startswith(FORMULA_START) else value


def to_csv(entries: list[AuditEntry]) -> str:
    """The entries as CSV text with a header row."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    for entry in entries:
        writer.writerow(
            safe_cell(value)
            for value in (
                str(entry.id),
                entry.at.isoformat(),
                entry.actor_email or "",
                str(entry.actor_id or ""),
                entry.action,
                entry.target or "",
                json.dumps(entry.details, sort_keys=True),
            )
        )
    return out.getvalue()


@router.get(
    "/export",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}, "description": "The entries as CSV"}},
)
async def export_audit(
    admin: Admin, conn: Conn, filters: Annotated[AuditFilters, Query()]
) -> Response:
    """The matching entries as a CSV file (newest first, at most 100,000 rows)."""
    entries = [_entry(row) for row in await _rows(conn, filters, EXPORT_LIMIT, 0)]
    used = sorted(key for key, value in filters.model_dump().items() if value)
    await audit.write(
        conn,
        admin.id,
        "audit.export",
        target="audit_log",
        details={"filters": used, "rows": len(entries)},
    )
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return Response(
        content=to_csv(entries),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="lumen-audit-{stamp}.csv"'},
    )
