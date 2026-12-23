"""Multi-URL research (pilot part C3): web addresses a signed-in person writes in a chat
message are read once, in parallel, and given to the model as sources with rules to
compare them, report conflicts and missing facts, and cite every claim.

Only signed-in people (not a widget's anonymous visitors), at most 5 addresses, public
addresses only (`pages.fetch_page`). Nothing is saved as a source; nothing from a page is
written to the database, disk or logs.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass, field

import asyncpg

from lumen.chat.prompt import Source, load_prompt
from lumen.net import check_public_url
from lumen.websearch import pages
from lumen.websearch.live import web_source

MAX_URLS = 5
_URL = re.compile(r"https?://[^\s<>\"'()\[\]{}]+", re.IGNORECASE)
RESEARCH_PROMPT = "research_v1.txt"


@dataclass(frozen=True)
class Research:
    sources: list[Source] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def find_urls(text: str) -> list[str]:
    """The http(s) addresses in the text, in order, without repeats, at most 5."""
    found: list[str] = []
    for match in _URL.finditer(text):
        url = match.group(0).rstrip(".,;:!?")
        if url not in found:
            found.append(url)
        if len(found) == MAX_URLS:
            break
    return found


async def may_research(conn: asyncpg.Connection, user_id: uuid.UUID) -> bool:
    """True for a signed-in person; False for anonymous visitors or unknown users."""
    kind: str | None = await conn.fetchval("SELECT kind FROM users WHERE id = $1", user_id)
    return kind == "person"


async def read_urls(
    urls: list[str], query: str, *, first_number: int, resolve: pages.Resolve | None = None
) -> Research:
    """Each address's best passage for the question, read in parallel."""

    async def one(url: str) -> pages.Page | None:
        try:
            return await pages.fetch_page(url, resolve=resolve or check_public_url)
        except pages.PageUnavailable:
            return None

    read = await asyncio.gather(*(one(url) for url in urls))
    sources: list[Source] = []
    failed: list[str] = []
    for url, page in zip(urls, read, strict=True):
        passage = pages.best_passage(page.text, query) if page else ""
        if page is None or not passage.strip():
            failed.append(url)
            continue
        sources.append(
            web_source(first_number + len(sources), url, page.title, passage, "web_page")
        )
    return Research(sources, failed)


def research_rules(found: Research) -> str:
    """The research rules for the system prompt, with the addresses that couldn't be read."""
    failed = "\n".join(f"- {url.replace('<', '%3C')}" for url in found.failed) or "- none"
    return load_prompt(RESEARCH_PROMPT).replace("{failed_urls}", failed)
