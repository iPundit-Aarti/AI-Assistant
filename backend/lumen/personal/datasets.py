"""Personal datasets (task 4.5, DESIGN §5.3, §9.7). Security critical.

Rows come from an uploaded CSV/XLSX file or from a SQL source in personal dataset mode.
Each row's owner is matched by email to a Lumen person; the row (only the dataset's
fields) is stored encrypted with the `personal` data key in `personal.records`. A row
whose email matches nobody goes to `personal.unmatched_rows`, keeping only a hash of the
email. Nothing is embedded or put in `chunks`, and no value is logged, audited or shown
in an error (errors give column names and row numbers only).

Writes run as `lumen_admin` (portal imports) or `lumen_worker` (SQL sync); people read
their own records through row-level security (`user_session`, §6.4).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import uuid
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import asyncpg
import structlog

from lumen.connectors.base import Connector, ItemRef
from lumen.crypto.box import Box
from lumen.errors import LumenError
from lumen.ids import uuid7

log = structlog.get_logger(__name__)

FILE_TYPES = (".csv", ".xlsx")


class DatasetError(LumenError):
    """A dataset or file that can't be used as it is."""

    code = "invalid_dataset"
    status = 400


class UnsupportedDatasetFile(LumenError):
    code = "unsupported_file"
    status = 415


@dataclass(frozen=True)
class Field:
    """A column of the dataset, described for the AI model."""

    name: str
    label: str
    type: str  # text | number | date | boolean
    description: str
    sensitive: bool = False


@dataclass(frozen=True)
class Dataset:
    id: uuid.UUID
    name: str
    description: str
    connector_id: uuid.UUID | None
    owner_match_column: str
    key_column: str | None
    fields: tuple[Field, ...]
    admin_roles: tuple[str, ...]
    audience_columns: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class ImportReport:
    """Counts only, never values (also what the audit row keeps)."""

    rows: int
    matched: int
    unmatched: int
    removed: int


def owner_hash(value: str) -> str:
    """What an unmatched row keeps of its owner's email: a hash, never the email."""
    return hashlib.sha256(_email(value).encode("utf-8")).hexdigest()


def _email(value: Any) -> str:
    return "" if value is None else str(value).strip().lower()


def dataset_from_row(row: asyncpg.Record) -> Dataset:
    """A `personal.datasets` row as a Dataset."""
    fields = json.loads(row["fields"]) if isinstance(row["fields"], str) else row["fields"]
    audiences = (
        json.loads(row["audience_columns"])
        if isinstance(row["audience_columns"], str)
        else row["audience_columns"]
    )
    return Dataset(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        connector_id=row["connector_id"],
        owner_match_column=row["owner_match_column"],
        key_column=row["key_column"],
        fields=tuple(Field(**field) for field in fields),
        admin_roles=tuple(row["admin_roles"]),
        audience_columns=audiences or {},
    )


async def load_dataset(conn: asyncpg.Connection, dataset_id: uuid.UUID) -> Dataset | None:
    row = await conn.fetchrow("SELECT * FROM personal.datasets WHERE id = $1", dataset_id)
    return dataset_from_row(row) if row else None


async def dataset_for_source(conn: asyncpg.Connection, connector_id: uuid.UUID) -> Dataset | None:
    """The dataset a SQL source in personal dataset mode feeds (at most one)."""
    row = await conn.fetchrow(
        "SELECT * FROM personal.datasets WHERE connector_id = $1", connector_id
    )
    return dataset_from_row(row) if row else None


# --- Reading files ---------------------------------------------------------------------------


def read_table(name: str, data: bytes) -> list[dict[str, Any]]:
    """The rows of a CSV or XLSX file (first sheet), keyed by the header row."""
    suffix = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if f".{suffix}" not in FILE_TYPES:
        raise UnsupportedDatasetFile("Personal data sets are imported from CSV or XLSX files.")
    if not data.strip():
        raise DatasetError("The file is empty.")
    rows = _read_xlsx(data) if suffix == "xlsx" else _read_csv(data)
    if not rows:
        raise DatasetError("The file has a header row but no rows.")
    return rows


def _read_csv(data: bytes) -> list[dict[str, Any]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DatasetError("Save the CSV file as UTF-8 and try again.") from None
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    header = [name.strip() for name in reader.fieldnames or []]
    if not any(header):
        raise DatasetError("The file has no header row.")
    if len(set(header)) != len(header):
        raise DatasetError("The file has duplicate column names.")
    reader.fieldnames = header
    return [{key: _cell(value) for key, value in row.items() if key} for row in reader]


def _read_xlsx(data: bytes) -> list[dict[str, Any]]:
    from openpyxl import load_workbook  # noqa: PLC0415 (only for imports)
    from openpyxl.utils.exceptions import InvalidFileException  # noqa: PLC0415

    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, InvalidFileException, KeyError, ValueError, OSError):
        raise DatasetError("The file isn't a readable XLSX workbook.") from None
    try:
        sheet = book.worksheets[0]
        lines = sheet.iter_rows(values_only=True)
        header = [str(value).strip() if value is not None else "" for value in next(lines, ())]
        if not any(header):
            raise DatasetError("The first sheet has no header row.")
        if len(set(header)) != len(header):
            raise DatasetError("The first sheet has duplicate column names.")
        rows = []
        for line in lines:
            if all(value is None or str(value).strip() == "" for value in line):
                continue
            cells = zip(header, line, strict=False)  # a short line has fewer cells
            rows.append({name: _cell(value) for name, value in cells if name})
        return rows
    finally:
        book.close()


def _cell(value: Any) -> Any:
    """A cell as JSON: text stripped (empty is None), numbers and booleans kept, dates as
    ISO text."""
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, bool | int | float):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value)


# --- Importing rows --------------------------------------------------------------------------


def check_columns(dataset: Dataset, key_column: str, rows: list[dict[str, Any]]) -> None:
    """DatasetError naming the columns the rows lack (never their values)."""
    present: set[str] = set()
    for row in rows:
        present |= set(row)
    needed = [key_column, dataset.owner_match_column, *(f.name for f in dataset.fields)]
    missing = [name for name in dict.fromkeys(needed) if name not in present]
    if missing:
        raise DatasetError(f"The file has no column named {', '.join(missing)}.")


def _keys(rows: list[dict[str, Any]], key_column: str) -> list[str]:
    seen: dict[str, int] = {}
    keys = []
    for number, row in enumerate(rows, start=1):
        key = "" if row.get(key_column) is None else str(row[key_column]).strip()
        if not key:
            raise DatasetError(f"Row {number} has no value in the {key_column} column.")
        if key in seen:
            raise DatasetError(
                f"Rows {seen[key]} and {number} have the same {key_column}; each row needs its own."
            )
        seen[key] = number
        keys.append(key)
    return keys


async def import_rows(
    conn: asyncpg.Connection,
    box: Box,
    dataset: Dataset,
    rows: list[dict[str, Any]],
    key_column: str,
    *,
    complete: bool,
) -> ImportReport:
    """Store `rows` as the dataset's records, in one transaction. With `complete` (a whole
    file), rows not in `rows` are removed; otherwise (a sync of changed rows) others stay."""
    check_columns(dataset, key_column, rows)
    keys = _keys(rows, key_column)
    owners = await _match_owners(conn, (row.get(dataset.owner_match_column) for row in rows))
    matched: list[tuple[Any, ...]] = []
    unmatched: list[tuple[Any, ...]] = []
    for key, row in zip(keys, rows, strict=True):
        email = _email(row.get(dataset.owner_match_column))
        owner = owners.get(email)
        if owner is None:
            unmatched.append((dataset.id, key, owner_hash(email)))
            continue
        data = {field.name: row.get(field.name) for field in dataset.fields}
        sealed = box.encrypt("personal", json.dumps(data, sort_keys=True).encode("utf-8"))
        matched.append((uuid7(), dataset.id, owner, key, sealed))
    async with conn.transaction():
        await conn.executemany(
            "INSERT INTO personal.records (id, dataset_id, owner_user_id, source_key, data_enc) "
            "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (dataset_id, source_key) DO UPDATE "
            "SET owner_user_id = EXCLUDED.owner_user_id, data_enc = EXCLUDED.data_enc, "
            "updated_at = now()",
            matched,
        )
        await conn.execute(
            "DELETE FROM personal.unmatched_rows WHERE dataset_id = $1 AND source_key = ANY($2)",
            dataset.id,
            [item[3] for item in matched],
        )
        await conn.execute(
            "DELETE FROM personal.records WHERE dataset_id = $1 AND source_key = ANY($2)",
            dataset.id,
            [item[1] for item in unmatched],
        )
        await conn.executemany(
            "INSERT INTO personal.unmatched_rows (dataset_id, source_key, owner_value_hash) "
            "VALUES ($1, $2, $3) ON CONFLICT (dataset_id, source_key) DO UPDATE "
            "SET owner_value_hash = EXCLUDED.owner_value_hash, seen_at = now()",
            unmatched,
        )
        removed = await remove_missing(conn, dataset, keys) if complete else 0
        await conn.execute(
            "UPDATE personal.datasets SET last_import_at = now() WHERE id = $1", dataset.id
        )
    return ImportReport(len(rows), len(matched), len(unmatched), removed)


async def remove_missing(conn: asyncpg.Connection, dataset: Dataset, keys: Iterable[str]) -> int:
    """Remove the dataset's records and unmatched rows whose key isn't in `keys`; the
    number of records removed."""
    present = list(keys)
    removed = await conn.fetchval(
        "WITH gone AS (DELETE FROM personal.records WHERE dataset_id = $1 "
        "AND NOT (source_key = ANY($2)) RETURNING 1) SELECT count(*) FROM gone",
        dataset.id,
        present,
    )
    await conn.execute(
        "DELETE FROM personal.unmatched_rows WHERE dataset_id = $1 AND NOT (source_key = ANY($2))",
        dataset.id,
        present,
    )
    return int(removed)


async def _match_owners(conn: asyncpg.Connection, values: Iterable[Any]) -> dict[str, uuid.UUID]:
    """People by email, matched without case (`users.email` is citext); deleted accounts
    match nobody."""
    emails = sorted({_email(value) for value in values} - {""})
    rows = await conn.fetch(
        "SELECT id, lower(email::text) AS email FROM users "
        "WHERE email = ANY($1::citext[]) AND status <> 'deleted'",
        emails,
    )
    return {row["email"]: row["id"] for row in rows}


# --- SQL sources in personal dataset mode (§9.7) ---------------------------------------------


async def sync_from_source(
    conn: asyncpg.Connection,
    box: Box,
    connector: Connector,
    source_id: uuid.UUID,
    cursor: dict[str, Any] | None,
) -> ImportReport:
    """Store the source's changed rows as records of the dataset it feeds, then remove
    records whose rows are gone. An empty listing removes nothing (a database that
    returns nothing during an outage must not wipe the dataset)."""
    dataset = await dataset_for_source(conn, source_id)
    if dataset is None:
        raise DatasetError("Set up a personal data set for this source before syncing it.")
    key_column = str(getattr(connector.settings, "primary_key_column", "") or "")
    if not key_column:
        raise DatasetError("This source has no primary key column.")
    rows = []
    async for item in connector.list_changes(cursor):
        if isinstance(item, ItemRef) and isinstance(item.extra.get("row"), dict):
            rows.append({key: _cell(value) for key, value in item.extra["row"].items()})
    report = ImportReport(0, 0, 0, 0)
    if rows:
        report = await import_rows(conn, box, dataset, rows, key_column, complete=False)
    present = [key async for key in connector.list_all_ids()]
    if not present:
        log.warning("personal_source_listed_nothing", dataset=str(dataset.id))
        return report
    async with conn.transaction():
        removed = await remove_missing(conn, dataset, present)
    return ImportReport(report.rows, report.matched, report.unmatched, removed)
