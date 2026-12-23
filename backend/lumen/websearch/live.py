"""Live answers from website sources in Live mode (pilot part C2).

A live source is a normal `connectors` row (type `website`, `mode: live`): the person may
use it only when its audience (`default_access`) shares a principal with theirs; no
principals means no live sources (fail closed). The question is screened for personal data
first (found values are removed; nothing useful left means no web search), limited to the
source's domains with `site:`, and sent to the web search providers (C1). The best results
are read directly (`pages.fetch_page`); a page that can't be read gives its snippet only.
Results are cached in memory for 10 minutes per audience and question. Nothing from a
page is written to the database, disk or logs.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

import asyncpg

from lumen.chat.prompt import Source
from lumen.websearch import pages
from lumen.websearch.types import SearchResult

MAX_QUERY_CHARS = 200
READ_PAGES = 3  # results read directly; the rest give snippets
MAX_RESULTS = 6
ANSWER_TTL = 600.0
WEB_SCORE = 0.02  # an rrf-like score for confidence: a web passage counts, but modestly

Search = Callable[[str], Awaitable[list[SearchResult]]]
ANSWER_CACHE: pages.TtlCache[list[Source]] = pages.TtlCache(ANSWER_TTL)
_LABEL = re.compile(r"\[[A-Z_]+\]")


class Screener(Protocol):
    def screen(self, text: str) -> Any: ...

    def redact(self, text: str, findings: Any) -> str: ...


@dataclass(frozen=True)
class LiveSite:
    source_id: uuid.UUID
    name: str
    domains: list[str]
    private_ok: bool = False


def _host(value: str) -> str | None:
    text = value.strip()
    try:
        host = urlsplit(text if "://" in text else f"//{text}").hostname
    except ValueError:
        return None
    return host.lower().rstrip(".") if host else None


def site_from_config(source_id: uuid.UUID, name: str, config: dict[str, Any]) -> LiveSite:
    """A live site from a website source's settings; domains default to the start hosts."""
    typed = config.get("allowed_domains") or config.get("start_urls") or []
    domains = sorted({host for value in typed if (host := _host(str(value)))})
    return LiveSite(source_id, name, domains, bool(config.get("allow_private_network")))


async def live_sites(conn: asyncpg.Connection, principals: frozenset[str]) -> list[LiveSite]:
    """Enabled Live website sources whose audience includes this person."""
    if not principals:
        return []
    rows = await conn.fetch(
        "SELECT id, name, config FROM connectors WHERE type = 'website' AND enabled "
        "AND config->>'mode' = 'live' AND default_access && $1::text[] ORDER BY name",
        sorted(principals),
    )
    sites = []
    for row in rows:
        config = row["config"]
        parsed = json.loads(config) if isinstance(config, str) else dict(config)
        site = site_from_config(row["id"], row["name"], parsed)
        if site.domains:
            sites.append(site)
    return sites


def safe_query(text: str, screener: Screener) -> str | None:
    """The question as a web query without personal data, or None when nothing is left."""
    one_line = " ".join(text.split())[: MAX_QUERY_CHARS * 2]
    if not one_line:
        return None
    findings = screener.screen(one_line)
    cleaned = _LABEL.sub(" ", screener.redact(one_line, findings)) if findings.items else one_line
    query = " ".join(cleaned.split())[:MAX_QUERY_CHARS].strip()
    return query if len(re.findall(r"\w", query)) >= 3 else None


def site_query(query: str, domains: list[str]) -> str:
    """The query limited to the domains."""
    sites = [f"site:{domain}" for domain in domains]
    return f"{query} {sites[0]}" if len(sites) == 1 else f"{query} ({' OR '.join(sites)})"


def in_domains(url: str, domains: list[str]) -> bool:
    """True when the address is http(s) on one of the domains or a subdomain of one."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in {"http", "https"} or not host:
        return False
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def web_source(n: int, url: str, title: str, text: str, origin: str) -> Source:
    """A web passage as a source; its IDs are derived from the address (nothing stored)."""
    ident = uuid.uuid5(uuid.NAMESPACE_URL, url)
    return Source(
        n=n,
        chunk_id=ident,
        document_id=ident,
        title=title or url,
        heading=None,
        url=url,
        updated_at=None,
        text=text,
        rrf_score=WEB_SCORE,
        rerank_score=None,
        origin=origin,
    )


async def read_result(result: SearchResult, query: str, private_ok: bool) -> tuple[str, str, str]:
    """(title, text, origin) of one result: the page's best passage, else its snippet."""
    try:
        page = await pages.fetch_page(result.url, allow_private_network=private_ok)
    except pages.PageUnavailable:
        return result.title, result.snippet, "web_snippet"
    passage = pages.best_passage(page.text, query)
    if not passage.strip():
        return result.title, result.snippet, "web_snippet"
    return page.title or result.title, passage, "web_page"


async def retrieve(
    sites: list[LiveSite],
    query: str,
    search: Search,
    *,
    first_number: int,
    audience: str = "",
) -> list[Source]:
    """Web sources for the query from the live sites, numbered from `first_number`."""
    key = hashlib.sha256(
        json.dumps([audience, [str(s.source_id) for s in sites], query]).encode()
    ).hexdigest()
    cached = ANSWER_CACHE.get(key)
    if cached is None:
        found: list[tuple[str, str, str, str]] = []  # url, title, text, origin
        seen: set[str] = set()
        for site in sites:
            results = await search(site_query(query, site.domains))
            allowed = [r for r in results if in_domains(r.url, site.domains) and r.url not in seen]
            for index, result in enumerate(allowed[:MAX_RESULTS]):
                seen.add(result.url)
                if index < READ_PAGES:
                    title, text, origin = await read_result(result, query, site.private_ok)
                else:
                    title, text, origin = result.title, result.snippet, "web_snippet"
                if text.strip():
                    found.append((result.url, title, text, origin))
        found.sort(key=lambda item: pages.score(query, item[2]), reverse=True)
        cached = [web_source(0, url, title, text, origin) for url, title, text, origin in found]
        ANSWER_CACHE.put(key, cached)
    return [
        web_source(first_number + index, s.url or "", s.title, s.text, s.origin)
        for index, s in enumerate(cached)
    ]
