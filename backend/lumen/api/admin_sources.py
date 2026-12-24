"""Admin sources API (DESIGN §18 `/api/admin/sources…`, task 2.2): create, list, get,
update, delete (with the count shown first), test, sync now, upload, access rules and the
folder tree of uploads. Every change is audited (never secrets or config values).

Changing rules, a source's default access or its access mode queues `update_access`, so
existing documents and chunks never keep the old access (§6.3).
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal

import asyncpg
from croniter import croniter
from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError

from lumen import audit
from lumen.access.principals import parse_principals
from lumen.api.deps import (
    Conflict,
    NotFound,
    SignedIn,
    admin_connection,
    require_admin,
    settings_of,
)
from lumen.connectors.base import ConnectorContext, Skipped
from lumen.crypto.box import load_box
from lumen.errors import LumenError
from lumen.ids import uuid7
from lumen.ingest.delete import KEEP_ORIGINALS, delete_document
from lumen.ingest.intake import IngestReport, ingest
from lumen.ingest.reaccess import queue_source_access
from lumen.ingest.sync import connector_for, encrypt_secrets, queue_sync
from lumen.jobs import queue
from lumen.plugins.registry import CONNECTORS, load_plugins, make_connector
from lumen.runtime_settings import load_runtime_settings
from lumen.storage import FileStore

router = APIRouter(prefix="/api/admin/sources", tags=["admin: sources"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]
PiiPolicy = Literal["review", "redact", "allow"]
AccessMode = Literal["portal_roles", "source_permissions"]
COPY_BLOCK = 1024 * 1024


class InvalidSettings(LumenError):
    code = "invalid_settings"


class InvalidSchedule(LumenError):
    code = "invalid_schedule"


class ConfirmationRequired(LumenError):
    code = "confirmation_required"


class SourceIn(BaseModel):
    type: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    config: dict[str, Any] = {}
    secrets: dict[str, Any] = {}
    default_access: list[str] = ["everyone"]
    pii_policy: PiiPolicy = "review"
    confirm_no_personal_data: bool = False  # required for pii_policy "allow" (§8.4)
    access_mode: AccessMode = "portal_roles"
    schedule: str | None = None  # cron, e.g. "0 */2 * * *"


class SourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    config: dict[str, Any] | None = None
    secrets: dict[str, Any] | None = None  # replaces all secrets when given
    default_access: list[str] | None = None
    pii_policy: PiiPolicy | None = None
    confirm_no_personal_data: bool = False
    access_mode: AccessMode | None = None
    schedule: str | None = None
    enabled: bool | None = None


class SourceOut(BaseModel):
    id: uuid.UUID
    type: str
    name: str
    config: dict[str, Any]
    has_secrets: bool  # secrets are never returned
    default_access: list[str]
    pii_policy: PiiPolicy
    access_mode: AccessMode
    schedule: str | None
    enabled: bool
    last_sync_at: datetime | None
    created_at: datetime
    document_counts: dict[str, int]  # status -> documents


class DeletePreview(BaseModel):
    documents: int
    chunks: int
    personal_records: int = 0  # of the personal dataset this source feeds (task 4.5)


class TestOut(BaseModel):
    ok: bool
    message: str


class SyncOut(BaseModel):
    queued: bool  # False: a sync is already waiting or running


class SkippedOut(BaseModel):
    external_id: str
    reason: str
    error: bool


class UploadOut(BaseModel):
    queued: list[str]
    skipped: list[SkippedOut]


class RuleIn(BaseModel):
    path_prefix: str = Field(max_length=1000)  # '' = whole source; '/HR/'; 'space:FIN'
    access: list[str]


class RuleOut(BaseModel):
    id: uuid.UUID
    path_prefix: str
    access: list[str]


class FolderNode(BaseModel):
    path: str  # '/Finance/'
    name: str
    documents: int  # in this folder and below
    access: list[str] | None  # the access rule set exactly on this folder, if any
    children: list[FolderNode]


# --- helpers --------------------------------------------------------------------------


def check_type_and_settings(
    type_: str, config: dict[str, Any], secrets: dict[str, Any]
) -> dict[str, Any]:
    """Refuse settings the connector can't use, in plain words. Returns the settings to
    store: as typed, or as the connector cleaned them (`stores_clean_settings`)."""
    load_plugins()
    cls = CONNECTORS.get(type_, "type")
    try:
        settings = cls.Settings.model_validate(config)
        cls.Secrets.model_validate(secrets)
    except ValidationError as error:
        fields = [".".join(str(p) for p in e["loc"]) for e in error.errors()]
        problems = [_problem(cls, e) for e in error.errors()]
        raise InvalidSettings(
            f"The {cls.display_name} settings are not valid. " + " ".join(problems),
            {"fields": fields, "problems": problems},
        ) from None
    if cls.stores_clean_settings:
        return dict(settings.model_dump(mode="json", exclude_unset=True))
    return config


def _problem(cls: type[Any], error: Any) -> str:
    """One validation error in plain words: "Start URLs: 'x' is not a full web address…"."""
    name = str(error["loc"][0]) if error["loc"] else ""
    field = {**cls.Settings.model_fields, **cls.Secrets.model_fields}.get(name)
    label = (field.title if field and field.title else name.replace("_", " ").capitalize()) or (
        "Settings"
    )
    message = str(error["msg"]).removeprefix("Value error, ")
    if error["type"] == "missing":
        message = "this is required."
    elif error["type"] == "extra_forbidden":
        message = "this setting is unknown."
    elif not message.endswith((".", "/")):
        message += "."
    return f"{label}: {message}"


def _check_schedule(schedule: str | None, type_: str) -> None:
    if schedule is None:
        return
    if type_ == "upload":
        raise InvalidSchedule("Upload sources have nothing to sync, so they have no schedule.")
    if type_ == "search_link":
        raise InvalidSchedule("Search link sources store no documents, so they have no schedule.")
    if not croniter.is_valid(schedule):
        raise InvalidSchedule(f"{schedule!r} is not a cron schedule like '0 */2 * * *'.")


def _check_policy(policy: str | None, confirmed: bool) -> None:
    if policy == "allow" and not confirmed:
        raise ConfirmationRequired(
            "Turning screening off needs confirmation that this source has no personal data."
        )


async def _save_schedule(conn: asyncpg.Connection, source_id: uuid.UUID, cron: str | None) -> None:
    name = f"sync:{source_id}"
    if cron is None:
        await conn.execute("DELETE FROM schedules WHERE name = $1", name)
        return
    next_run = croniter(cron, datetime.now(UTC)).get_next(datetime)
    await conn.execute(
        """
        INSERT INTO schedules (name, cron, kind, payload, next_run_at)
        VALUES ($1, $2, 'sync_connector', $3::jsonb, $4)
        ON CONFLICT (name) DO UPDATE SET cron = EXCLUDED.cron, next_run_at = EXCLUDED.next_run_at
        """,
        name,
        cron,
        json.dumps({"source_id": str(source_id)}),
        next_run,
    )


async def _out(conn: asyncpg.Connection, source_id: uuid.UUID) -> SourceOut:
    row = await conn.fetchrow("SELECT * FROM connectors WHERE id = $1", source_id)
    if row is None:
        raise NotFound("Source not found.")
    counts = {
        r["status"]: r["n"]
        for r in await conn.fetch(
            "SELECT status, count(*) AS n FROM documents WHERE connector_id = $1 GROUP BY status",
            source_id,
        )
    }
    config = json.loads(row["config"]) if isinstance(row["config"], str) else row["config"]
    return SourceOut(
        id=row["id"],
        type=row["type"],
        name=row["name"],
        config=config or {},
        has_secrets=row["secrets_enc"] is not None,
        default_access=list(row["default_access"]),
        pii_policy=row["pii_policy"],
        access_mode=row["access_mode"],
        schedule=row["schedule"],
        enabled=row["enabled"],
        last_sync_at=row["last_sync_at"],
        created_at=row["created_at"],
        document_counts=counts,
    )


async def _type_of(conn: asyncpg.Connection, source_id: uuid.UUID) -> str:
    type_: str | None = await conn.fetchval("SELECT type FROM connectors WHERE id = $1", source_id)
    if type_ is None:
        raise NotFound("Source not found.")
    return type_


# --- sources ----------------------------------------------------------------------------


@router.get("")
async def list_sources(_: Admin, conn: Conn) -> list[SourceOut]:
    """Every source with its document counts per status."""
    ids = await conn.fetch("SELECT id FROM connectors ORDER BY name, id")
    return [await _out(conn, row["id"]) for row in ids]


@router.post("", status_code=201)
async def create_source(body: SourceIn, request: Request, admin: Admin, conn: Conn) -> SourceOut:
    """Add a source. Credentials are stored encrypted (§19.3)."""
    config = check_type_and_settings(body.type, body.config, body.secrets)
    access = parse_principals(body.default_access)
    _check_policy(body.pii_policy, body.confirm_no_personal_data)
    _check_schedule(body.schedule, body.type)
    box = await load_box(conn, settings_of(request))
    source_id = uuid7()
    async with conn.transaction():
        await conn.execute(
            """
            INSERT INTO connectors (id, type, name, config, secrets_enc, access_mode,
                                    default_access, pii_policy, schedule, created_by)
            VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7, $8, $9, $10)
            """,
            source_id,
            body.type,
            body.name,
            json.dumps(config),
            encrypt_secrets(box, body.secrets),
            body.access_mode,
            access,
            body.pii_policy,
            body.schedule,
            admin.id,
        )
        await _save_schedule(conn, source_id, body.schedule)
        await audit.write(
            conn,
            admin.id,
            "source.create",
            target=f"source:{source_id}",
            details={"type": body.type, "pii_policy": body.pii_policy},
        )
    return await _out(conn, source_id)


@router.get("/{source_id}")
async def get_source(source_id: uuid.UUID, _: Admin, conn: Conn) -> SourceOut:
    """One source (never its secrets)."""
    return await _out(conn, source_id)


@router.patch("/{source_id}")
async def update_source(
    source_id: uuid.UUID, body: SourceUpdate, request: Request, admin: Admin, conn: Conn
) -> SourceOut:
    """Change a source. A new default access or access mode decides the access of its
    documents again (queued at once)."""
    current = await _out(conn, source_id)
    changes = body.model_dump(exclude_unset=True, exclude={"confirm_no_personal_data"})
    config = check_type_and_settings(
        current.type,
        body.config if body.config is not None else current.config,
        body.secrets if body.secrets is not None else {},
    )
    if body.config is not None:
        changes["config"] = config
    to_live = _becomes_live(current, changes)
    if to_live:
        changes["schedule"] = None  # a live website has nothing to sync
    _check_policy(body.pii_policy, body.confirm_no_personal_data)
    if "schedule" in changes:
        _check_schedule(body.schedule, current.type)
    values: dict[str, Any] = {}
    for field, value in changes.items():
        if field == "config":
            values["config"] = json.dumps(value)
        elif field == "secrets":
            box = await load_box(conn, settings_of(request))
            values["secrets_enc"] = encrypt_secrets(box, value or {})
        elif field == "default_access":
            values["default_access"] = parse_principals(value or [])
        elif value is not None or field == "schedule":
            values[field] = value
    async with conn.transaction():
        for column, value in values.items():
            cast = "::jsonb" if column == "config" else ""
            await conn.execute(
                f"UPDATE connectors SET {column} = $2{cast} WHERE id = $1",  # noqa: S608 (known columns)
                source_id,
                value,
            )
        if "schedule" in changes:
            await _save_schedule(conn, source_id, changes["schedule"])
        if {"default_access", "access_mode"} & changes.keys():
            await queue_source_access(conn, source_id)
        await audit.write(
            conn,
            admin.id,
            "source.update",
            target=f"source:{source_id}",
            details={"fields": sorted(changes)},  # names only: values may be secrets
        )
    if to_live:
        await _remove_stored_pages(conn, admin.id, source_id)
    return await _out(conn, source_id)


def _becomes_live(current: SourceOut, changes: dict[str, Any]) -> bool:
    """A website source switched from indexed to live (pilot change 2026-12-23)."""
    return (
        current.type == "website"
        and "config" in changes
        and changes["config"].get("mode") == "live"
        and current.config.get("mode") != "live"
    )


async def _remove_stored_pages(
    conn: asyncpg.Connection, admin_id: uuid.UUID, source_id: uuid.UUID
) -> None:
    """A live source keeps no page text: delete the pages it stored while indexed. (The
    daily deletion check refuses to empty a source, so it would never do this.)"""
    ids = await conn.fetch(
        "SELECT id FROM documents WHERE connector_id = $1 AND status <> 'deleted'", source_id
    )
    removed = sum([await delete_document(conn, row["id"]) for row in ids])
    await audit.write(
        conn,
        admin_id,
        "source.live_pages_removed",
        target=f"source:{source_id}",
        details={"documents": removed},
    )


@router.get("/{source_id}/delete-preview")
async def delete_preview(source_id: uuid.UUID, _: Admin, conn: Conn) -> DeletePreview:
    """What deleting the source removes, for the confirmation dialog (§8.8)."""
    await _type_of(conn, source_id)
    row = await conn.fetchrow(
        "SELECT count(*) FILTER (WHERE status <> 'deleted') AS documents, "
        "(SELECT count(*) FROM chunks k JOIN documents d2 ON d2.id = k.document_id "
        " WHERE d2.connector_id = $1) AS chunks FROM documents WHERE connector_id = $1",
        source_id,
    )
    records = await conn.fetchval(
        "SELECT count(*) FROM personal.records r JOIN personal.datasets d ON d.id = r.dataset_id "
        "WHERE d.connector_id = $1",
        source_id,
    )
    return DeletePreview(documents=row["documents"], chunks=row["chunks"], personal_records=records)


@router.delete("/{source_id}", status_code=204)
async def delete_source(
    source_id: uuid.UUID,
    admin: Admin,
    conn: Conn,
    documents: Annotated[int, Query(ge=0, description="The count from delete-preview.")],
) -> Response:
    """Delete the source with all its documents and chunks (and the personal dataset it
    feeds, with its records). `documents` must match the count the admin confirmed, so
    nothing more is deleted than was shown."""
    preview = await delete_preview(source_id, admin, conn)
    if documents != preview.documents:
        raise Conflict(
            "The number of documents changed since the confirmation; check again.",
            {"documents": preview.documents},
        )
    async with conn.transaction():
        files = [
            r["file_path"]
            for r in await conn.fetch(
                "SELECT file_path FROM documents WHERE connector_id = $1 AND file_path IS NOT NULL",
                source_id,
            )
        ]
        await conn.execute("DELETE FROM connectors WHERE id = $1", source_id)  # cascades
        await conn.execute("DELETE FROM schedules WHERE name = $1", f"sync:{source_id}")
        for file_path in files:
            await queue.enqueue(
                conn,
                "delete_original",
                {"file_path": file_path},
                unique_key=f"delete_original:{file_path}",
                run_after=datetime.now(UTC) + KEEP_ORIGINALS,
            )
        await audit.write(
            conn,
            admin.id,
            "source.delete",
            target=f"source:{source_id}",
            details={
                "documents": preview.documents,
                # Only for a SQL source feeding a personal data set (task 4.5).
                **({"personal_records": n} if (n := preview.personal_records) else {}),
            },
        )
    return Response(status_code=204)


@router.post("/{source_id}/test")
async def test_source(source_id: uuid.UUID, request: Request, admin: Admin, conn: Conn) -> TestOut:
    """The connector's "Test connection" (changes nothing in the source)."""
    await _type_of(conn, source_id)
    connector, _ = await connector_for(conn, source_id, settings_of(request))
    result = await connector.test()
    await audit.write(
        conn, admin.id, "source.test", target=f"source:{source_id}", details={"ok": result.ok}
    )
    return TestOut(ok=result.ok, message=result.message)


@router.post("/{source_id}/sync", status_code=202)
async def sync_source(source_id: uuid.UUID, admin: Admin, conn: Conn) -> SyncOut:
    """Sync now (queued for the worker)."""
    type_ = await _type_of(conn, source_id)
    if type_ == "upload":
        raise Conflict("Upload sources have nothing to sync: upload files to them instead.")
    if type_ == "search_link":
        raise Conflict("Search link sources store no documents, so there is nothing to sync.")
    async with conn.transaction():
        queued = await queue_sync(conn, source_id)
        await audit.write(conn, admin.id, "source.sync", target=f"source:{source_id}")
    return SyncOut(queued=queued)


@router.post("/{source_id}/upload")
async def upload_files(
    source_id: uuid.UUID,
    request: Request,
    admin: Admin,
    conn: Conn,
    files: Annotated[
        list[UploadFile], File(description="File names may hold folders: 'HR/leave.pdf'.")
    ],
) -> UploadOut:
    """Upload files (or a folder, with relative paths in the file names) to an upload
    source: each is checked, stored encrypted and queued, as with `lumen ingest`."""
    if await _type_of(conn, source_id) != "upload":
        raise Conflict("Files can only be uploaded to an upload source.")
    settings = await load_runtime_settings(conn, settings_of(request))
    limit = settings.ingest.max_file_mb * 1024 * 1024
    skipped: list[Skipped] = []
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for upload in files:
            name = (upload.filename or "").replace("\\", "/").strip("/")
            target = _safe_target(root, name)
            if target is None:
                skipped.append(Skipped(name or "(no name)", "file name not allowed", error=True))
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if not await _copy_limited(upload, target, limit):
                size = f"{settings.ingest.max_file_mb} MB"
                skipped.append(Skipped(name, f"is over the {size} limit", error=True))
                target.unlink(missing_ok=True)
        paths = await asyncio.to_thread(lambda: [str(e) for e in sorted(root.iterdir())])
        connector = make_connector(
            "upload", {"paths": paths}, {}, ConnectorContext(settings, source_id)
        )
        store = FileStore(settings.storage.files_path, await load_box(conn, settings))
        report = IngestReport(source_id, False, [])
        report = await ingest(conn, connector, source_id, store, report)
    report.skipped = skipped + report.skipped
    await audit.write(
        conn,
        admin.id,
        "source.upload",
        target=f"source:{source_id}",
        details={"queued": len(report.queued), "skipped": len(report.skipped)},
    )
    return UploadOut(
        queued=report.queued,
        skipped=[
            SkippedOut(external_id=s.external_id, reason=s.reason, error=s.error)
            for s in report.skipped
        ],
    )


def _safe_target(root: Path, name: str) -> Path | None:
    """Where an uploaded file goes in the temporary folder; None for unsafe names."""
    posix = PurePosixPath(name)
    if not name or posix.is_absolute() or ".." in posix.parts or ":" in name:
        return None
    target = (root / posix).resolve()
    return target if target.is_relative_to(root.resolve()) else None


async def _copy_limited(upload: UploadFile, target: Path, limit: int) -> bool:
    """Copy at most `limit` bytes; False if the file is bigger."""
    total = 0
    with target.open("wb") as out:
        while block := await upload.read(COPY_BLOCK):
            total += len(block)
            if total > limit:
                return False
            out.write(block)
    return True


# --- access rules -------------------------------------------------------------------------


async def _rule_out(conn: asyncpg.Connection, rule_id: uuid.UUID, source_id: uuid.UUID) -> RuleOut:
    row = await conn.fetchrow(
        "SELECT id, path_prefix, access FROM access_rules WHERE id = $1 AND connector_id = $2",
        rule_id,
        source_id,
    )
    if row is None:
        raise NotFound("Access rule not found.")
    return RuleOut(id=row["id"], path_prefix=row["path_prefix"], access=list(row["access"]))


@router.get("/{source_id}/access-rules")
async def list_rules(source_id: uuid.UUID, _: Admin, conn: Conn) -> list[RuleOut]:
    """The source's rules: folder (path prefix) -> who may read it. Longest prefix wins."""
    await _type_of(conn, source_id)
    rows = await conn.fetch(
        "SELECT id, path_prefix, access FROM access_rules WHERE connector_id = $1 "
        "ORDER BY path_prefix",
        source_id,
    )
    return [
        RuleOut(id=r["id"], path_prefix=r["path_prefix"], access=list(r["access"])) for r in rows
    ]


async def _write_rule(
    conn: asyncpg.Connection,
    source_id: uuid.UUID,
    rule_id: uuid.UUID | None,
    body: RuleIn,
    admin: SignedIn,
) -> uuid.UUID:
    access = parse_principals(body.access)
    try:
        async with conn.transaction():
            if rule_id is None:
                rule_id = uuid7()
                await conn.execute(
                    "INSERT INTO access_rules (id, connector_id, path_prefix, access) "
                    "VALUES ($1, $2, $3, $4)",
                    rule_id,
                    source_id,
                    body.path_prefix,
                    access,
                )
                change = "create"
            else:
                await _rule_out(conn, rule_id, source_id)
                await conn.execute(
                    "UPDATE access_rules SET path_prefix = $2, access = $3 WHERE id = $1",
                    rule_id,
                    body.path_prefix,
                    access,
                )
                change = "update"
            await queue_source_access(conn, source_id)
            await audit.write(
                conn,
                admin.id,
                "access.rule",
                target=f"source:{source_id}",
                details={"change": change, "path_prefix": body.path_prefix, "access": access},
            )
    except asyncpg.UniqueViolationError:
        raise Conflict(f"There is already a rule for {body.path_prefix!r}.") from None
    return rule_id


@router.post("/{source_id}/access-rules", status_code=201)
async def create_rule(source_id: uuid.UUID, body: RuleIn, admin: Admin, conn: Conn) -> RuleOut:
    """Add a rule; existing documents get their access decided again."""
    await _type_of(conn, source_id)
    rule_id = await _write_rule(conn, source_id, None, body, admin)
    return await _rule_out(conn, rule_id, source_id)


@router.put("/{source_id}/access-rules/{rule_id}")
async def update_rule(
    source_id: uuid.UUID, rule_id: uuid.UUID, body: RuleIn, admin: Admin, conn: Conn
) -> RuleOut:
    """Change a rule; existing documents get their access decided again."""
    await _type_of(conn, source_id)
    await _write_rule(conn, source_id, rule_id, body, admin)
    return await _rule_out(conn, rule_id, source_id)


@router.delete("/{source_id}/access-rules/{rule_id}", status_code=204)
async def delete_rule(
    source_id: uuid.UUID, rule_id: uuid.UUID, admin: Admin, conn: Conn
) -> Response:
    """Remove a rule; existing documents get their access decided again."""
    rule = await _rule_out(conn, rule_id, source_id)
    async with conn.transaction():
        await conn.execute("DELETE FROM access_rules WHERE id = $1", rule_id)
        await queue_source_access(conn, source_id)
        await audit.write(
            conn,
            admin.id,
            "access.rule",
            target=f"source:{source_id}",
            details={"change": "delete", "path_prefix": rule.path_prefix},
        )
    return Response(status_code=204)


# --- folder tree -----------------------------------------------------------------------


@router.get("/{source_id}/folders")
async def folder_tree(source_id: uuid.UUID, _: Admin, conn: Conn) -> FolderNode:
    """The folders of the source's documents (from their paths), with document counts and
    the rule set on each folder: what the portal's folder-to-role editor shows."""
    await _type_of(conn, source_id)
    paths = [
        r["path"]
        for r in await conn.fetch(
            "SELECT path FROM documents WHERE connector_id = $1 AND status <> 'deleted' "
            "AND path IS NOT NULL",
            source_id,
        )
    ]
    rules = {
        r["path_prefix"]: list(r["access"])
        for r in await conn.fetch(
            "SELECT path_prefix, access FROM access_rules WHERE connector_id = $1", source_id
        )
    }
    return build_tree(paths, rules)


def build_tree(paths: list[str], rules: dict[str, list[str]]) -> FolderNode:
    """A folder tree from document paths like '/Finance/Q1/plan.md'."""
    root = FolderNode(
        path="/", name="", documents=0, access=rules.get("/") or rules.get(""), children=[]
    )
    for path in paths:
        root.documents += 1
        node = root
        for part in PurePosixPath(path).parts[1:-1][:2]:  # first two folder levels only
            child_path = f"{node.path}{part}/"
            child = next((c for c in node.children if c.path == child_path), None)
            if child is None:
                child = FolderNode(
                    path=child_path,
                    name=part,
                    documents=0,
                    access=rules.get(child_path),
                    children=[],
                )
                node.children.append(child)
                node.children.sort(key=lambda c: c.name.lower())
            child.documents += 1
            node = child
    return root
