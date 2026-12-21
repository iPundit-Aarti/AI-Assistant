"""Deciding a document's `access` (DESIGN §6.3). First match wins:

1. `access_override` set by an admin on the document;
2. source permissions, for connectors in `source_permissions` mode;
3. the longest matching `access_rules.path_prefix` of the connector;
4. the connector's `default_access`.

This decides what is *stored*; reading with access conditions happens only in
`filters.py` (AGENTS §2 rule 1).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

import asyncpg
import structlog

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Rule:
    """A portal rule: documents whose path starts with `path_prefix` get `access`."""

    path_prefix: str
    access: tuple[str, ...]


def choose_access(
    *,
    override: Sequence[str] | None,
    access_mode: str,
    source_access: Sequence[str] | None,
    rules: Sequence[Rule],
    default_access: Sequence[str],
    path: str | None,
) -> list[str]:
    """The principals that may read the document, sorted. `source_access` is the
    permissions read from the source, already translated into principals (None when
    they are missing or could not be read)."""
    if override is not None:
        return sorted(set(override))
    if access_mode == "source_permissions":
        # Missing or unreadable source permissions mean nobody, never everyone (§6.3).
        return sorted(set(source_access or ()))
    rule = best_rule(rules, path)
    if rule is not None:
        return sorted(set(rule.access))
    return sorted(set(default_access))


def best_rule(rules: Sequence[Rule], path: str | None) -> Rule | None:
    """The rule with the longest `path_prefix` that the path starts with, if any."""
    matching = [rule for rule in rules if (path or "").startswith(rule.path_prefix)]
    return max(matching, key=lambda rule: len(rule.path_prefix)) if matching else None


def access_reason(
    *,
    override: Sequence[str] | None,
    access_mode: str,
    rules: Sequence[Rule],
    default_access: Sequence[str],
    path: str | None,
) -> str:
    """Where a document's access comes from, in the same order as `choose_access` (for
    `lumen search --explain` and later the portal's "why" explainer)."""
    if override is not None:
        return "set on this document"
    if access_mode == "source_permissions":
        return "source permissions"
    rule = best_rule(rules, path)
    if rule is not None:
        return f"rule {rule.path_prefix or '(whole source)'}"
    return "the source's default access"


async def explain_access(conn: asyncpg.Connection, document_id: uuid.UUID) -> str:
    """`access_reason` for a stored document."""
    inputs = await load_decision_inputs(conn, document_id)
    if inputs is None:
        return "unknown"
    if inputs.folder_access is not None:
        return "the document's folder audience"
    return access_reason(
        override=inputs.override,
        access_mode=inputs.access_mode,
        rules=inputs.rules,
        default_access=inputs.default_access,
        path=inputs.path,
    )


@dataclass(frozen=True)
class DecisionInputs:
    """What a stored document's access is decided from (the arguments of
    `choose_access`, apart from source permissions), plus its stored access."""

    override: list[str] | None
    access_mode: str
    rules: list[Rule]
    default_access: list[str]
    path: str | None
    stored_access: list[str]
    folder_access: list[str] | None = None


async def load_decision_inputs(
    conn: asyncpg.Connection, document_id: uuid.UUID
) -> DecisionInputs | None:
    """The inputs of the access decision for a stored document (None if it is missing)."""
    row = await conn.fetchrow(
        """
        SELECT d.path, d.access, d.access_override, c.id AS connector_id, c.access_mode,
               c.default_access, f.audience AS folder_access
        FROM documents d JOIN connectors c ON c.id = d.connector_id
        LEFT JOIN source_folders f ON f.id = d.folder_id
        WHERE d.id = $1
        """,
        document_id,
    )
    if row is None:
        return None
    return DecisionInputs(
        override=None if row["access_override"] is None else list(row["access_override"]),
        access_mode=row["access_mode"],
        rules=await _rules(conn, row["connector_id"]),
        default_access=list(row["default_access"]),
        path=row["path"],
        stored_access=list(row["access"]),
        folder_access=(None if row["folder_access"] is None else list(row["folder_access"])),
    )


async def _rules(conn: asyncpg.Connection, connector_id: uuid.UUID) -> list[Rule]:
    return [
        Rule(r["path_prefix"], tuple(r["access"]))
        for r in await conn.fetch(
            "SELECT path_prefix, access FROM access_rules WHERE connector_id = $1", connector_id
        )
    ]


async def decide_access(conn: asyncpg.Connection, document_id: uuid.UUID) -> list[str]:
    """`choose_access` for a stored document, reading its connector and rules."""
    inputs = await load_decision_inputs(conn, document_id)
    if inputs is None:
        return []
    if inputs.folder_access is not None:
        return sorted(set(inputs.folder_access))
    if inputs.access_mode == "source_permissions" and inputs.override is None:
        # Reading source permissions arrives with the permission sync (phase 7); until
        # then such documents are visible to nobody.
        log.warning("source_permissions_unavailable", document=str(document_id))
    return choose_access(
        override=inputs.override,
        access_mode=inputs.access_mode,
        source_access=None,
        rules=inputs.rules,
        default_access=inputs.default_access,
        path=inputs.path,
    )
