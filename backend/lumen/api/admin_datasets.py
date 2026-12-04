"""Personal data sets API (DESIGN §18 `/api/admin/datasets…`, §5.3, §17.3, task 4.5).
Security critical.

A dataset is fed either by uploading a CSV/XLSX file (a whole new copy each time: rows
missing from it are removed) or by a SQL source in personal dataset mode (synced like
any source). Records are encrypted and owned by the person whose email they carry; no
value is returned, logged or audited here, only counts. Rows whose email matched nobody
are listed by their key, never their email.

Runs as `lumen_admin` behind `require_admin`; every change is audited.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from pydantic import BaseModel, Field, field_validator

from lumen import audit
from lumen.access.principals import PrincipalError, parse_principals
from lumen.api.deps import (
    Conflict,
    NotFound,
    SignedIn,
    admin_connection,
    require_admin,
    settings_of,
)
from lumen.crypto.box import load_box
from lumen.ids import uuid7
from lumen.personal.datasets import (
    DatasetError,
    dataset_from_row,
    import_rows,
    read_table,
)

router = APIRouter(prefix="/api/admin/datasets", tags=["admin: personal data sets"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]
NAME = r"^[a-z][a-z0-9_]{1,62}$"  # the AI model names it in tool calls (task 5.5)
COLUMN = Field(min_length=1, max_length=200)


class FieldIn(BaseModel):
    name: str = COLUMN
    label: str = Field(min_length=1, max_length=200)
    type: Literal["text", "number", "date", "boolean"] = "text"
    description: str = Field(default="", max_length=1000)
    sensitive: bool = False


def _roles(values: list[str]) -> list[str]:
    try:
        roles = parse_principals(values)
    except PrincipalError as error:
        raise ValueError(str(error)) from None
    if any(not role.startswith("role:") for role in roles):
        raise ValueError("Only roles (role:<key>) may look up other people's records.")
    return roles


def _fields(values: list[FieldIn]) -> list[FieldIn]:
    names = [field.name.strip() for field in values]
    if len(set(names)) != len(names):
        raise ValueError("Each field needs its own column name.")
    return values


class DatasetIn(BaseModel):
    name: str = Field(pattern=NAME)  # 'leave_balances'
    description: str = Field(min_length=1, max_length=2000)  # shown to the AI model
    connector_id: uuid.UUID | None = None  # a SQL source in personal dataset mode
    owner_match_column: str = COLUMN  # the column holding the owner's email
    key_column: str | None = Field(default=None, max_length=200)  # file datasets
    fields: list[FieldIn] = Field(min_length=1, max_length=100)
    admin_roles: list[str] = []  # who may look up other people's records (task 5.5)

    @field_validator("admin_roles")
    @classmethod
    def _check_roles(cls, value: list[str]) -> list[str]:
        return _roles(value)

    @field_validator("fields")
    @classmethod
    def _check_fields(cls, value: list[FieldIn]) -> list[FieldIn]:
        return _fields(value)


class DatasetUpdate(BaseModel):
    description: str | None = Field(default=None, min_length=1, max_length=2000)
    owner_match_column: str | None = Field(default=None, min_length=1, max_length=200)
    key_column: str | None = Field(default=None, min_length=1, max_length=200)
    fields: list[FieldIn] | None = Field(default=None, min_length=1, max_length=100)
    admin_roles: list[str] | None = None

    @field_validator("admin_roles")
    @classmethod
    def _check_roles(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _roles(value)

    @field_validator("fields")
    @classmethod
    def _check_fields(cls, value: list[FieldIn] | None) -> list[FieldIn] | None:
        return None if value is None else _fields(value)


class DatasetOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    connector_id: uuid.UUID | None
    source_name: str | None
    owner_match_column: str
    key_column: str | None
    fields: list[FieldIn]
    admin_roles: list[str]
    records: int
    people: int
    unmatched: int
    created_at: datetime
    last_import_at: datetime | None


class ImportOut(BaseModel):
    rows: int
    matched: int
    unmatched: int
    removed: int


class UnmatchedOut(BaseModel):
    source_key: str
    seen_at: datetime


async def dataset_out(conn: asyncpg.Connection, dataset_id: uuid.UUID) -> DatasetOut:
    """A dataset with its counts (no values)."""
    row = await conn.fetchrow(
        """
        SELECT d.*, c.name AS source_name,
          (SELECT count(*) FROM personal.records r WHERE r.dataset_id = d.id) AS records,
          (SELECT count(DISTINCT owner_user_id) FROM personal.records r
            WHERE r.dataset_id = d.id) AS people,
          (SELECT count(*) FROM personal.unmatched_rows u WHERE u.dataset_id = d.id)
            AS unmatched
        FROM personal.datasets d LEFT JOIN connectors c ON c.id = d.connector_id
        WHERE d.id = $1
        """,
        dataset_id,
    )
    if row is None:
        raise NotFound("Personal data set not found.")
    fields = json.loads(row["fields"]) if isinstance(row["fields"], str) else row["fields"]
    return DatasetOut(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        connector_id=row["connector_id"],
        source_name=row["source_name"],
        owner_match_column=row["owner_match_column"],
        key_column=row["key_column"],
        fields=[FieldIn(**field) for field in fields],
        admin_roles=list(row["admin_roles"]),
        records=row["records"],
        people=row["people"],
        unmatched=row["unmatched"],
        created_at=row["created_at"],
        last_import_at=row["last_import_at"],
    )


async def _sql_key_column(conn: asyncpg.Connection, connector_id: uuid.UUID) -> str:
    """The primary-key column of a SQL source in personal dataset mode (else 400)."""
    row = await conn.fetchrow("SELECT type, config FROM connectors WHERE id = $1", connector_id)
    if row is None:
        raise DatasetError("That source doesn't exist.")
    config = json.loads(row["config"]) if isinstance(row["config"], str) else row["config"]
    if row["type"] != "sql_database" or (config or {}).get("mode") != "personal_dataset":
        raise DatasetError(
            "Only a SQL database source set to personal dataset mode can feed a personal data set."
        )
    return str(config["primary_key_column"])


def _fields_json(fields: list[FieldIn]) -> str:
    return json.dumps([field.model_dump() for field in fields])


@router.get("", response_model=list[DatasetOut])
async def list_datasets(_: Admin, conn: Conn) -> list[DatasetOut]:
    """Every personal data set with its counts."""
    ids = await conn.fetch("SELECT id FROM personal.datasets ORDER BY name")
    return [await dataset_out(conn, row["id"]) for row in ids]


@router.post("", response_model=DatasetOut, status_code=201)
async def create_dataset(body: DatasetIn, admin: Admin, conn: Conn) -> DatasetOut:
    """Set up a personal data set (fed by file uploads, or by a SQL source)."""
    key_column = body.key_column.strip() if body.key_column else None
    if body.connector_id is not None:
        key_column = await _sql_key_column(conn, body.connector_id)
    elif not key_column:
        raise DatasetError("Choose the column that identifies each row (like employee_id).")
    dataset_id = uuid7()
    try:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO personal.datasets (id, name, description, connector_id, "
                "owner_match_column, key_column, fields, admin_roles) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8)",
                dataset_id,
                body.name,
                body.description.strip(),
                body.connector_id,
                body.owner_match_column.strip(),
                key_column,
                _fields_json(body.fields),
                body.admin_roles,
            )
            await audit.write(
                conn,
                admin.id,
                "dataset.create",
                target=f"dataset:{dataset_id}",
                details={"name": body.name, "fields": len(body.fields)},
            )
    except asyncpg.UniqueViolationError:
        raise Conflict(
            "A personal data set with this name, or fed by this source, already exists."
        ) from None
    return await dataset_out(conn, dataset_id)


@router.get("/{dataset_id}", response_model=DatasetOut)
async def get_dataset(dataset_id: uuid.UUID, _: Admin, conn: Conn) -> DatasetOut:
    """One personal data set with its counts."""
    return await dataset_out(conn, dataset_id)


@router.put("/{dataset_id}", response_model=DatasetOut)
async def update_dataset(
    dataset_id: uuid.UUID, body: DatasetUpdate, admin: Admin, conn: Conn
) -> DatasetOut:
    """Change the description, columns, fields or admin roles (records are kept; changed
    columns apply from the next import)."""
    current = await dataset_out(conn, dataset_id)
    changes: dict[str, Any] = body.model_dump(exclude_none=True)
    if "key_column" in changes and current.connector_id is not None:
        raise DatasetError("A SQL data set uses its source's primary key column.")
    async with conn.transaction():
        await conn.execute(
            "UPDATE personal.datasets SET description = $2, owner_match_column = $3, "
            "key_column = $4, fields = $5::jsonb, admin_roles = $6 WHERE id = $1",
            dataset_id,
            (body.description or current.description).strip(),
            (body.owner_match_column or current.owner_match_column).strip(),
            (body.key_column or current.key_column),
            _fields_json(body.fields if body.fields is not None else current.fields),
            body.admin_roles if body.admin_roles is not None else current.admin_roles,
        )
        await audit.write(
            conn,
            admin.id,
            "dataset.update",
            target=f"dataset:{dataset_id}",
            details={"changed": sorted(changes)},
        )
    return await dataset_out(conn, dataset_id)


@router.delete("/{dataset_id}", status_code=204)
async def delete_dataset(dataset_id: uuid.UUID, admin: Admin, conn: Conn) -> Response:
    """Delete the data set and all its records."""
    current = await dataset_out(conn, dataset_id)
    async with conn.transaction():
        await conn.execute("DELETE FROM personal.datasets WHERE id = $1", dataset_id)
        await audit.write(
            conn,
            admin.id,
            "dataset.delete",
            target=f"dataset:{dataset_id}",
            details={"records": current.records},
        )
    return Response(status_code=204)


@router.post("/{dataset_id}/import", response_model=ImportOut)
async def import_file(
    dataset_id: uuid.UUID,
    request: Request,
    admin: Admin,
    conn: Conn,
    file: Annotated[UploadFile, File(description="A CSV or XLSX file with a header row.")],
) -> ImportOut:
    """Replace the data set's rows with the file's: new and changed rows are stored,
    rows missing from the file are removed."""
    row = await conn.fetchrow("SELECT * FROM personal.datasets WHERE id = $1", dataset_id)
    if row is None:
        raise NotFound("Personal data set not found.")
    dataset = dataset_from_row(row)
    if dataset.connector_id is not None or not dataset.key_column:
        raise DatasetError("This data set comes from a SQL source: sync the source instead.")
    settings = settings_of(request)
    limit = settings.ingest.max_file_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise DatasetError(f"The file is larger than {settings.ingest.max_file_mb} MB.")
    rows = read_table(file.filename or "", data)
    box = await load_box(conn, settings)
    async with conn.transaction():
        report = await import_rows(conn, box, dataset, rows, dataset.key_column, complete=True)
        await audit.write(
            conn,
            admin.id,
            "dataset.import",
            target=f"dataset:{dataset_id}",
            details=dataclasses.asdict(report),
        )
    return ImportOut(**dataclasses.asdict(report))


@router.get("/{dataset_id}/unmatched", response_model=list[UnmatchedOut])
async def unmatched_rows(dataset_id: uuid.UUID, _: Admin, conn: Conn) -> list[UnmatchedOut]:
    """Rows whose email matched nobody, by key (the email itself isn't kept). They are
    matched on the next import or sync once the person has an account."""
    await dataset_out(conn, dataset_id)
    rows = await conn.fetch(
        "SELECT source_key, seen_at FROM personal.unmatched_rows WHERE dataset_id = $1 "
        "ORDER BY source_key LIMIT 1000",
        dataset_id,
    )
    return [UnmatchedOut(source_key=r["source_key"], seen_at=r["seen_at"]) for r in rows]
