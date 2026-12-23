"""Loading providers, counting their daily use, and searching with fallback.

`search` tries the enabled providers by priority (lowest first), skipping any whose breaker
is open or whose daily limit is used up, and returns the first that answers. Every call is
counted in `web_provider_usage_daily` (calls, and failures among them). Queries and results
are never stored or logged.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import date

import asyncpg

from lumen.crypto.box import Box
from lumen.websearch.breaker import Breaker
from lumen.websearch.providers import ProviderConfig, searcher_for
from lumen.websearch.types import ProviderError, SearchResult

BREAKER = Breaker()


@dataclass(frozen=True)
class StoredProvider:
    id: uuid.UUID
    priority: int
    daily_limit: int | None
    config: ProviderConfig


@dataclass(frozen=True)
class SearchOutcome:
    provider: str
    results: list[SearchResult]


class QuotaUsed(ProviderError):
    code = "web_provider_quota_used"
    status = 429


def open_secrets(box: Box, sealed: bytes | None) -> dict[str, str]:
    """The provider's saved keys (empty when none)."""
    if not sealed:
        return {}
    return dict(json.loads(box.decrypt("secrets", sealed)))


def stored_provider(box: Box, row: asyncpg.Record) -> StoredProvider:
    """A `web_providers` row with its keys opened."""
    config = row["config"]
    return StoredProvider(
        id=row["id"],
        priority=row["priority"],
        daily_limit=row["daily_limit"],
        config=ProviderConfig(
            kind=row["kind"],
            name=row["name"],
            config=dict(json.loads(config) if isinstance(config, str) else config),
            secrets=open_secrets(box, row["secrets_enc"]),
        ),
    )


async def enabled_providers(conn: asyncpg.Connection, box: Box) -> list[StoredProvider]:
    """Enabled providers in the order they are tried."""
    rows = await conn.fetch("SELECT * FROM web_providers WHERE enabled ORDER BY priority, name")
    return [stored_provider(box, row) for row in rows]


async def used_today(conn: asyncpg.Connection, provider_id: uuid.UUID) -> int:
    """Calls counted today for this provider."""
    value = await conn.fetchval(
        "SELECT calls FROM web_provider_usage_daily WHERE day = $1 AND provider_id = $2",
        date.today(),
        provider_id,
    )
    return int(value or 0)


async def count_call(conn: asyncpg.Connection, provider_id: uuid.UUID, *, failed: bool) -> None:
    """Add one call (and one failure when it failed) to today's row."""
    await conn.execute(
        "INSERT INTO web_provider_usage_daily (day, provider_id, calls, failures) "
        "VALUES ($1, $2, 1, $3) ON CONFLICT (day, provider_id) DO UPDATE SET "
        "calls = web_provider_usage_daily.calls + 1, "
        "failures = web_provider_usage_daily.failures + EXCLUDED.failures",
        date.today(),
        provider_id,
        1 if failed else 0,
    )


async def search_with(
    conn: asyncpg.Connection, provider: StoredProvider, query: str, limit: int
) -> list[SearchResult]:
    """One provider's results, with quota, counting and the breaker applied."""
    if provider.daily_limit is not None and (
        await used_today(conn, provider.id) >= provider.daily_limit
    ):
        raise QuotaUsed(f"{provider.config.name}: today's limit of calls is used up.")
    key = str(provider.id)
    try:
        results = await searcher_for(provider.config).search(query, limit)
    except ProviderError:
        await count_call(conn, provider.id, failed=True)
        BREAKER.failed(key)
        raise
    await count_call(conn, provider.id, failed=False)
    BREAKER.succeeded(key)
    return results


async def search(
    conn: asyncpg.Connection, box: Box, query: str, *, limit: int = 8
) -> SearchOutcome | None:
    """Results from the first provider that answers; None when none could."""
    for provider in await enabled_providers(conn, box):
        if BREAKER.is_open(str(provider.id)):
            continue
        try:
            results = await search_with(conn, provider, query, limit)
        except ProviderError:
            continue
        return SearchOutcome(provider.config.name, results)
    return None
