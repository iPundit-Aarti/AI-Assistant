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
    rule = _best_rule(rules, path)
    if rule is not None:
        return sorted(set(rule.access))
    return sorted(set(default_access))


def _best_rule(rules: Sequence[Rule], path: str | None) -> Rule | None:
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
    rule = _best_rule(rules, path)
    if rule is not None:
        return f"rule {rule.path_prefix or '(whole source)'}"
    return "the source's default access"


async def explain_access(conn: asyncpg.Connection, document_id: uuid.UUID) -> str:
    """`access_reason` for a stored document."""
    row = await conn.fetchrow(
        """
        SELECT d.path, d.access_override, c.id AS connector_id, c.access_mode, c.default_access
        FROM documents d JOIN connectors c ON c.id = d.connector_id WHERE d.id = $1
        """,
        document_id,
    )
    if row is None:
        return "unknown"
    rules = await _rules(conn, row["connector_id"])
    return access_reason(
        override=row["access_override"],
        access_mode=row["access_mode"],
        rules=rules,
        default_access=row["default_access"],
        path=row["path"],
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
    row = await conn.fetchrow(
        """
        SELECT d.path, d.access_override, c.id AS connector_id, c.access_mode, c.default_access
        FROM documents d JOIN connectors c ON c.id = d.connector_id
        WHERE d.id = $1
        """,
        document_id,
    )
    if row is None:
        return []
    rules = await _rules(conn, row["connector_id"])
    if row["access_mode"] == "source_permissions" and row["access_override"] is None:
        # Reading source permissions arrives with the permission sync (phase 7); until
        # then such documents are visible to nobody.
        log.warning("source_permissions_unavailable", document=str(document_id))
    return choose_access(
        override=row["access_override"],
        access_mode=row["access_mode"],
        source_access=None,
        rules=rules,
        default_access=row["default_access"],
        path=row["path"],
    )
