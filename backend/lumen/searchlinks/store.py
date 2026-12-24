"""Which Search link sources a person may use.

A source is usable when it is enabled and its audience (`default_access`) shares a
principal with the person's; no principals means none (fail closed). Settings that no
longer validate make the source unusable rather than half-working.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import asyncpg
from pydantic import ValidationError

from lumen.searchlinks.config import SearchLinkConfig
from lumen.searchlinks.links import match_score

TYPE = "search_link"
MAX_OFFERED = 5


@dataclass(frozen=True)
class LinkSource:
    id: uuid.UUID
    name: str
    config: SearchLinkConfig


def _source(row: asyncpg.Record) -> LinkSource | None:
    raw = row["config"]
    try:
        config = SearchLinkConfig.model_validate(json.loads(raw) if isinstance(raw, str) else raw)
    except ValidationError:
        return None
    return LinkSource(row["id"], row["name"], config)


async def usable_sources(conn: asyncpg.Connection, principals: frozenset[str]) -> list[LinkSource]:
    """The person's Search link sources, by name."""
    if not principals:
        return []
    rows = await conn.fetch(
        "SELECT id, name, config FROM connectors WHERE type = $1 AND enabled "
        "AND default_access && $2::text[] ORDER BY name, id",
        TYPE,
        sorted(principals),
    )
    return [source for row in rows if (source := _source(row)) is not None]


async def usable_source(
    conn: asyncpg.Connection, principals: frozenset[str], source_id: uuid.UUID
) -> LinkSource | None:
    """One source, or None when it doesn't exist or the person may not use it."""
    if not principals:
        return None
    row = await conn.fetchrow(
        "SELECT id, name, config FROM connectors WHERE id = $1 AND type = $2 AND enabled "
        "AND default_access && $3::text[]",
        source_id,
        TYPE,
        sorted(principals),
    )
    return _source(row) if row is not None else None


def ranked(sources: list[LinkSource], question: str) -> list[LinkSource]:
    """Best description match first, then by name; at most MAX_OFFERED."""
    scored = sorted(
        sources,
        key=lambda s: (-match_score(question, s.name, s.config.description), s.name.lower()),
    )
    return scored[:MAX_OFFERED]
