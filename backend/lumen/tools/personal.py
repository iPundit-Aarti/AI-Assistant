"""Personal-data tools for chat (task 5.5, DESIGN §10.6, §6.4). Security critical.

- `get_my_record(dataset, fields?)`: the caller's own records from a personal dataset.
  Offered to everyone when a dataset exists. Runs in `user_session` on a `lumen_app`
  connection, so row-level security (lock 2) also limits it to the caller's rows.
- `lookup_person_record(dataset, person_email, reason)`: another person's records.
  Offered only to holders of one of the dataset's `admin_roles`. Runs as `lumen_admin`
  in `admin_session`, checks the caller's roles and the written reason first, and audits
  every lookup (`personal.lookup`: the reason, the dataset and the person's user ID;
  never a value or an email).

These are the only readers of `personal.records` (AGENTS §2 rule 2). Results go to the
model inside `<tool_result>` (rule 5) and are never logged. A refusal is a short text
for the model, never an error with a value in it.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import asyncpg
import structlog

from lumen import audit
from lumen.chat.prompt import neutralise
from lumen.crypto.box import Box
from lumen.db.session import admin_session, user_session
from lumen.personal.datasets import Dataset, dataset_from_row
from lumen.source_import import visible_columns_for_audience

log = structlog.get_logger(__name__)

GET_MY_RECORD = "get_my_record"
LOOKUP_PERSON_RECORD = "lookup_person_record"
MIN_REASON_CHARACTERS = 10  # "a written reason" (§6.4): more than a word or two


@dataclass(frozen=True)
class ToolOutput:
    """What a personal-data tool gives the model; `ok` is False for a refusal."""

    text: str
    ok: bool


async def list_datasets(conn: asyncpg.Connection) -> list[Dataset]:
    """Every personal dataset (names, descriptions and fields only; `lumen_app` may read
    them, never the records)."""
    rows = await conn.fetch("SELECT * FROM personal.datasets ORDER BY name")
    return [dataset_from_row(row) for row in rows]


def may_look_up(dataset: Dataset, principals: frozenset[str]) -> bool:
    """True if the person holds an existing admin role or a selected audience."""
    return bool(
        (set(dataset.admin_roles) & principals)
        or visible_columns_for_audience(set(principals), dataset.audience_columns)
    )


# --- The tools the model is offered (§10.6) ------------------------------------------------


def _describe(dataset: Dataset) -> str:
    fields = "; ".join(
        f"{f.name} ({f.label}, {f.type}{', sensitive' if f.sensitive else ''}): {f.description}"
        for f in dataset.fields
    )
    return f"- {dataset.name}: {dataset.description} Fields: {fields}"


def tool_definitions(
    datasets: Sequence[Dataset], principals: frozenset[str], *, can_look_up: bool
) -> list[dict[str, Any]]:
    """The personal-data tools this person may use: `get_my_record` if any dataset exists;
    `lookup_person_record` for the datasets whose admin roles they hold (only when an
    admin database login is available, `can_look_up`)."""
    if not datasets:
        return []
    tools = [
        {
            "type": "function",
            "function": {
                "name": GET_MY_RECORD,
                "description": (
                    "Returns the user's own records from a personal data set. Use it for "
                    "questions about the user's own personal data. Data sets:\n"
                    + "\n".join(_describe(d) for d in datasets)
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "dataset": {"type": "string", "enum": [d.name for d in datasets]},
                        "fields": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Only these fields (all if left out).",
                        },
                    },
                    "required": ["dataset"],
                },
            },
        }
    ]
    allowed = [d for d in datasets if may_look_up(d, principals)]
    if allowed and can_look_up:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": LOOKUP_PERSON_RECORD,
                    "description": (
                        "Returns another person's records from a personal data set, for an "
                        "administrator. Needs a written reason, which is audited. Data sets:\n"
                        + "\n".join(_describe(d) for d in allowed)
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "dataset": {"type": "string", "enum": [d.name for d in allowed]},
                            "person_email": {"type": "string"},
                            "reason": {
                                "type": "string",
                                "description": "Why this lookup is needed.",
                            },
                        },
                        "required": ["dataset", "person_email", "reason"],
                    },
                },
            }
        )
    return tools


# --- What the model gets ---------------------------------------------------------------------


def render_records(
    dataset: Dataset,
    rows: Sequence[dict[str, Any]],
    wanted: Sequence[str] | None,
    *,
    strict: bool = False,
) -> str:
    """The records as JSON keyed by field label (only the `wanted` fields, by name or
    label, if given), made safe to put inside `<tool_result>`."""
    if not rows:
        return f"No record was found in {dataset.name}."
    asked = {str(name).strip().lower() for name in wanted or []}
    fields = [f for f in dataset.fields if f.name.lower() in asked or f.label.lower() in asked]
    if not wanted or (not strict and not fields):
        fields = list(dataset.fields)
    records = [{f.label: row.get(f.name) for f in fields} for row in rows]
    text = json.dumps({"dataset": dataset.name, "records": records}, ensure_ascii=False)
    return neutralise(text)


def _refusal(text: str) -> ToolOutput:
    return ToolOutput(neutralise(text), ok=False)


async def _dataset_named(conn: asyncpg.Connection, name: str) -> Dataset | None:
    row = await conn.fetchrow("SELECT * FROM personal.datasets WHERE name = $1", name)
    return dataset_from_row(row) if row else None


def _decrypt(box: Box, rows: Sequence[asyncpg.Record]) -> list[dict[str, Any]]:
    return [json.loads(box.decrypt("personal", row["data_enc"])) for row in rows]


# --- get_my_record -------------------------------------------------------------------------


async def get_my_record(
    conn: asyncpg.Connection,
    box: Box,
    principals: frozenset[str],
    user_id: uuid.UUID,
    dataset_name: str,
    fields: Sequence[str] | None = None,
) -> ToolOutput:
    """The caller's own records in `dataset_name`, on a `lumen_app` connection. Whatever
    else the model asks for, only `user_id`'s rows are read (query and row-level security)."""
    async with user_session(conn, sorted(principals), user_id):
        dataset = await _dataset_named(conn, dataset_name)
        if dataset is None:
            return _refusal("There is no personal data set with that name.")
        rows = await conn.fetch(
            "SELECT data_enc FROM personal.records WHERE dataset_id = $1 "
            "AND owner_user_id = $2 ORDER BY source_key",
            dataset.id,
            user_id,
        )
    return ToolOutput(render_records(dataset, _decrypt(box, rows), fields), ok=True)


async def all_my_records(
    conn: asyncpg.Connection, box: Box, principals: frozenset[str], user_id: uuid.UUID
) -> list[str]:
    """For models without tools (§10.6): the caller's own records, one text per dataset
    (what `get_my_record` would return for it)."""
    async with user_session(conn, sorted(principals), user_id):
        datasets = await list_datasets(conn)
    texts = []
    for dataset in datasets:
        output = await get_my_record(conn, box, principals, user_id, dataset.name)
        texts.append(output.text)
    return texts


# --- lookup_person_record --------------------------------------------------------------------


async def lookup_person_record(
    admin_conn: asyncpg.Connection,
    box: Box,
    principals: frozenset[str],
    actor_id: uuid.UUID,
    dataset_name: str,
    person_email: str,
    reason: str,
) -> ToolOutput:
    """Another person's records, for a holder of the dataset's admin roles with a written
    reason; on a `lumen_admin` connection. Audited (never the values or the email)."""
    reason = " ".join(reason.split())
    async with admin_session(admin_conn):
        dataset = await _dataset_named(admin_conn, dataset_name)
        if dataset is None or not may_look_up(dataset, principals):
            log.warning("personal_lookup_refused", actor=str(actor_id))
            return _refusal("You may not look up other people's records in this data set.")
        is_dataset_admin = bool(set(dataset.admin_roles) & principals)
        allowed_columns = (
            {field.name for field in dataset.fields}
            if is_dataset_admin
            else visible_columns_for_audience(set(principals), dataset.audience_columns)
        )
        if not allowed_columns:
            return _refusal("You may not look up any columns in this data set.")
        if len(reason) < MIN_REASON_CHARACTERS:
            return _refusal(
                "A written reason is needed to look up another person's records "
                f"(at least {MIN_REASON_CHARACTERS} characters)."
            )
        person = await admin_conn.fetchval(
            "SELECT id FROM users WHERE email = $1::citext AND status <> 'deleted'",
            person_email.strip(),
        )
        rows = []
        if person is not None:
            rows = await admin_conn.fetch(
                "SELECT data_enc FROM personal.records WHERE dataset_id = $1 "
                "AND owner_user_id = $2 ORDER BY source_key",
                dataset.id,
                person,
            )
        await audit.write(
            admin_conn,
            actor_id,
            "personal.lookup",
            target=f"user:{person}" if person is not None else None,
            details={"dataset": str(dataset.id), "reason": reason, "records": len(rows)},
        )
    log.info("personal_lookup", actor=str(actor_id), dataset=str(dataset.id))
    if is_dataset_admin:
        text = render_records(dataset, _decrypt(box, rows), None)
    else:
        text = render_records(dataset, _decrypt(box, rows), sorted(allowed_columns), strict=True)
    return ToolOutput(text, ok=True)
