"""Validated policy helpers for the admin chat source-import workflow."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from difflib import get_close_matches
from typing import Any, Literal, cast

from lumen.crypto.box import Box
from lumen.source_folders import readable_audience

ExclusionOperator = Literal["eq", "ne", "contains", "gt", "gte", "lt", "lte", "in"]
ColumnRisk = Literal["none", "review", "blocked"]

OPERATORS = frozenset({"eq", "ne", "contains", "gt", "gte", "lt", "lte", "in"})
_RISK_WORDS = re.compile(r"[^a-z0-9]+")


class InvalidExclusion(ValueError):
    """An exclusion does not match the inspected schema or the supported rule format."""


@dataclass(frozen=True)
class RowCondition:
    column: str
    operator: ExclusionOperator
    value: str | int | float | bool | list[str | int | float | bool]


@dataclass(frozen=True)
class ExclusionPlan:
    columns: tuple[str, ...]
    row_conditions: tuple[RowCondition, ...]
    sections: tuple[str, ...]


def validate_exclusions(
    known_columns: list[str] | tuple[str, ...],
    known_sections: list[str] | tuple[str, ...],
    raw: object,
) -> ExclusionPlan:
    """Validate parser output against exact inspected names, failing closed."""
    if not isinstance(raw, dict) or set(raw) - {"columns", "row_conditions", "sections"}:
        raise InvalidExclusion("The exclusion rules have an invalid structure.")
    columns = _names(raw.get("columns", []), set(known_columns), "column")
    sections = _names(raw.get("sections", []), set(known_sections), "section")
    conditions = raw.get("row_conditions", [])
    if not isinstance(conditions, list) or len(conditions) > 100:
        raise InvalidExclusion("The row exclusions have an invalid structure.")
    parsed: list[RowCondition] = []
    for condition in conditions:
        if not isinstance(condition, dict) or set(condition) != {"column", "operator", "value"}:
            raise InvalidExclusion("A row exclusion has an invalid structure.")
        name, operator, value = (
            condition["column"],
            condition["operator"],
            condition["value"],
        )
        if not isinstance(name, str) or name not in known_columns:
            raise InvalidExclusion("A row exclusion refers to an unknown column.")
        if not isinstance(operator, str) or operator not in OPERATORS:
            raise InvalidExclusion("A row exclusion uses an unsupported operator.")
        if not _valid_value(value):
            raise InvalidExclusion("A row exclusion has an invalid value.")
        if operator == "in" and (not isinstance(value, list) or not value):
            raise InvalidExclusion("An 'in' exclusion needs a non-empty list of values.")
        if operator != "in" and isinstance(value, list):
            raise InvalidExclusion("Only an 'in' exclusion can use a list of values.")
        parsed.append(RowCondition(name, cast(ExclusionOperator, operator), value))
    return ExclusionPlan(columns, tuple(parsed), sections)


def _names(raw: object, known: set[str], kind: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or len(raw) > 100:
        raise InvalidExclusion(f"The excluded {kind}s have an invalid structure.")
    for value in raw:
        if not isinstance(value, str) or value not in known:
            suggestion = (
                get_close_matches(value, sorted(known), n=1, cutoff=0.55)
                if isinstance(value, str)
                else []
            )
            hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
            raise InvalidExclusion(f"Unknown {kind} '{value}' in the inspected file.{hint}")
    if len(set(raw)) != len(raw):
        raise InvalidExclusion(f"The excluded {kind}s contain duplicates.")
    return tuple(raw)


def _valid_value(value: object) -> bool:
    if isinstance(value, str):
        return len(value) <= 1000
    if isinstance(value, bool):
        return True
    if isinstance(value, int | float):
        return True
    if isinstance(value, list):
        return len(value) <= 100 and all(
            isinstance(item, str | int | float | bool) and _valid_value(item) for item in value
        )
    return False


def column_risk(name: str) -> ColumnRisk:
    """Mark credential-like fields as blocked and compensation fields for review."""
    words = set(_RISK_WORDS.sub(" ", name.casefold()).split())
    if words & {"password", "passwd", "passphrase", "secret", "credential", "token"}:
        return "blocked"
    if words & {"salary", "wage", "compensation", "remuneration", "pay", "payroll", "bonus"}:
        return "review"
    return "none"


def apply_csv_exclusions(rows: list[dict[str, Any]], plan: ExclusionPlan) -> list[dict[str, Any]]:
    """Remove excluded columns and rows before any source or personal-data import."""
    result: list[dict[str, Any]] = []
    for row in rows:
        if any(_matches(row.get(rule.column), rule) for rule in plan.row_conditions):
            continue
        result.append({name: value for name, value in row.items() if name not in plan.columns})
    return result


def _matches(actual: Any, condition: RowCondition) -> bool:
    expected = condition.value
    if condition.operator == "in":
        if not isinstance(expected, list):
            raise InvalidExclusion("An 'in' exclusion needs a list of values.")
        return any(_equal(actual, value) for value in expected)
    if condition.operator == "eq":
        return _equal(actual, expected)
    if condition.operator == "ne":
        return not _equal(actual, expected)
    if condition.operator == "contains":
        return (
            isinstance(actual, str)
            and isinstance(expected, str)
            and expected.casefold() in actual.casefold()
        )
    try:
        left, right = Decimal(str(actual)), Decimal(str(expected))
    except (InvalidOperation, ValueError):
        raise InvalidExclusion(
            "A row value cannot be compared using the requested operator."
        ) from None
    if condition.operator == "gt":
        return left > right
    if condition.operator == "gte":
        return left >= right
    if condition.operator == "lt":
        return left < right
    return left <= right


def _equal(left: Any, right: Any) -> bool:
    if isinstance(left, int | float) and not isinstance(left, bool):
        try:
            return Decimal(str(left)) == Decimal(str(right))
        except (InvalidOperation, ValueError):
            return False
    return str(left).casefold() == str(right).casefold()


def visible_columns_for_audience(
    principals: set[str] | frozenset[str],
    allowlist: Mapping[str, Sequence[str]],
) -> set[str]:
    """Columns explicitly granted to at least one of the person's current principals."""
    return {column for principal in principals for column in allowlist.get(principal, ())}


def action_card_from_row(box: Box, row: Any) -> dict[str, Any] | None:
    """Decrypt the structured card for its RLS-visible owner; expired payloads stay erased."""
    action_id = row["source_action_id"]
    status = row["action_status"]
    if action_id is None or status is None:
        return None
    expires_at = row["action_expires"]
    if status not in {"complete", "cancelled", "expired"} and expires_at <= datetime.now(UTC):
        status = "expired"
    payload: dict[str, Any] = {}
    if status != "expired":
        payload = json.loads(box.decrypt("messages", row["action_payload"]))
    result = payload.get("result")
    if isinstance(result, dict) and "access" in result:
        result = {key: value for key, value in result.items() if key != "access"}
    files = payload.get("files", [])
    action_files = row.get("action_files", [])
    if isinstance(action_files, str):
        action_files = json.loads(action_files)
    for action_file in action_files:
        card = next((item for item in files if item.get("id") == str(action_file["id"])), None)
        if card is not None:
            card["status"] = action_file["status"]
    return {
        "action_id": str(action_id),
        "status": status,
        "expires_at": expires_at,
        "filename": payload.get("filename"),
        "file_count": len(payload.get("files", [])),
        "files": files,
        "upload_errors": payload.get("upload_errors", []),
        "file_kind": payload.get("file_kind"),
        "columns": payload.get("columns", []),
        "sections": payload.get("sections", []),
        "column_risks": payload.get("column_risks", {}),
        "import_type": payload.get("import_type"),
        "dataset": payload.get("dataset"),
        "audience_label": payload.get("audience_label")
        or readable_audience(
            payload.get("principals", []),
            owner_id=row.get("action_user_id"),
        ),
        "audience_columns": payload.get("audience_columns_display", {}),
        "exclusions": (
            payload.get("exclusions")
            if isinstance(payload.get("exclusions"), dict)
            and set(("columns", "row_conditions", "sections")).issubset(payload["exclusions"])
            else {"columns": [], "row_conditions": [], "sections": []}
        ),
        "result": result,
        "folder_id": payload.get("folder_id"),
        "folder_name": payload.get("folder_name"),
        "folder_audience_label": payload.get("folder_audience_label"),
        "audience_change_warning": payload.get("audience_change_warning", False),
        "broadened_sources_count": payload.get("broadened_sources_count", 0),
        "action_kind": payload.get("action_kind"),
        "source_items": payload.get("source_items", []),
        "folder_items": payload.get("folder_items", []),
        "suggested_folder_name": payload.get("suggested_folder_name"),
        "delete_summary": payload.get("delete_summary"),
        "management_result": payload.get("management_result"),
        "archive_items": payload.get("archive_items", []),
        "selected_mode": payload.get("selected_mode"),
    }
