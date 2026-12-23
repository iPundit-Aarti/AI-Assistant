"""Reading one web page directly, for live answers and research (pilot parts C2, C3).

Every address, and every redirect hop, must pass `lumen.net.check_public_url` (private
networks only when the live source allows them); robots.txt is respected; only HTML and
plain text up to 1 MB are read. Pages are cached in memory for an hour, per process.
Nothing from a page is written to the database, disk or logs.
"""

from __future__ import annotations

import re
import time
import urllib.robotparser
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from lumen.net import BlockedAddress, check_public_url
from lumen.plugins.extractors.plain import html_blocks

USER_AGENT = "LumenBot/1.0 (+live answers)"
TIMEOUT = httpx.Timeout(8.0)
MAX_BYTES = 1_000_000
MAX_REDIRECTS = 3
PAGE_TTL = 3600.0
PASSAGE_CHARS = 1500
TEXT_TYPES = {"text/html", "application/xhtml+xml", "text/plain"}

Resolve = Callable[..., Awaitable[None]]


class PageUnavailable(Exception):
    """The page could not be read. The message names the reason, never the content."""


@dataclass(frozen=True)
class Page:
    url: str
    title: str
    text: str


class TtlCache[V]:
    """A small in-memory cache whose entries expire after `ttl` seconds."""

    def __init__(
        self, ttl: float, *, size: int = 500, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.ttl = ttl
        self.size = size
        self._clock = clock
        self._items: dict[str, tuple[float, V]] = {}

    def get(self, key: str) -> V | None:
        """The value, or None when missing or expired."""
        item = self._items.get(key)
        if item is None:
            return None
        if self._clock() - item[0] >= self.ttl:
            del self._items[key]
            return None
        return item[1]

    def put(self, key: str, value: V) -> None:
        """Store a value, dropping the oldest entry when full."""
        if len(self._items) >= self.size:
            self._items.pop(next(iter(self._items)))
        self._items[key] = (self._clock(), value)

    def clear(self) -> None:
        self._items.clear()


PAGE_CACHE: TtlCache[Page] = TtlCache(PAGE_TTL)
_ROBOTS: TtlCache[urllib.robotparser.RobotFileParser] = TtlCache(PAGE_TTL)


async def _checked(url: str, allow_private_network: bool, resolve: Resolve) -> None:
    try:
        await resolve(url, allow_private_network=allow_private_network)
    except BlockedAddress:
        raise PageUnavailable("the address is private or invalid") from None


async def _get(
    client: httpx.AsyncClient, url: str, allow_private_network: bool, resolve: Resolve
) -> httpx.Response:
    """GET with each redirect hop checked again."""
    for _ in range(MAX_REDIRECTS + 1):
        await _checked(url, allow_private_network, resolve)
        try:
            response = await client.get(url)
        except httpx.HTTPError:
            raise PageUnavailable("the page could not be reached") from None
        if response.is_redirect and "Location" in response.headers:
            url = urljoin(url, response.headers["Location"])
            continue
        return response
    raise PageUnavailable("too many redirects")


async def _robots_allow(
    client: httpx.AsyncClient, url: str, allow_private_network: bool, resolve: Resolve
) -> bool:
    parts = urlsplit(url)
    origin = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
    parser = _ROBOTS.get(origin)
    if parser is None:
        parser = urllib.robotparser.RobotFileParser()
        try:
            response = await _get(client, f"{origin}/robots.txt", allow_private_network, resolve)
            lines = response.text.splitlines() if response.status_code < 400 else []
        except PageUnavailable:
            lines = []
        parser.parse(lines)
        _ROBOTS.put(origin, parser)
    return parser.can_fetch(USER_AGENT, url)


def _title(html: str, url: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    title = " ".join(match.group(1).split()) if match else ""
    return title[:200] or url


async def fetch_page(
    url: str, *, allow_private_network: bool = False, resolve: Resolve = check_public_url
) -> Page:
    """The page's title and visible text; PageUnavailable when it can't be read."""
    cached = PAGE_CACHE.get(url)
    if cached is not None:
        return cached
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html, text/plain;q=0.8"}
    async with httpx.AsyncClient(
        timeout=TIMEOUT, follow_redirects=False, headers=headers
    ) as client:
        if not await _robots_allow(client, url, allow_private_network, resolve):
            raise PageUnavailable("the site's robots.txt does not allow reading this page")
        response = await _get(client, url, allow_private_network, resolve)
    if response.status_code >= 400:
        raise PageUnavailable(f"the site answered with HTTP {response.status_code}")
    kind = response.headers.get("Content-Type", "text/html").split(";", 1)[0].strip().lower()
    if kind not in TEXT_TYPES:
        raise PageUnavailable("this address is a file, not a web page")
    if len(response.content) > MAX_BYTES:
        raise PageUnavailable("the page is too large")
    body = response.text
    if kind == "text/plain":
        page = Page(url, url, body.strip())
    else:
        blocks = html_blocks(body)
        page = Page(url, _title(body, url), "\n\n".join(block.text for block in blocks))
    PAGE_CACHE.put(url, page)
    return page


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"\w+", text.lower()) if len(word) > 2}


def score(query: str, text: str) -> float:
    """How many of the query's words the text holds (0 to 1)."""
    wanted = _words(query)
    return len(wanted & _words(text)) / len(wanted) if wanted else 0.0


def passages(text: str, size: int = PASSAGE_CHARS) -> list[str]:
    """The text cut into passages of about `size` characters, at paragraph breaks."""
    found: list[str] = []
    current = ""
    for paragraph in (p.strip() for p in text.split("\n\n")):
        if not paragraph:
            continue
        if current and len(current) + len(paragraph) > size:
            found.append(current)
            current = ""
        current = f"{current}\n\n{paragraph}" if current else paragraph
        while len(current) > size:
            found.append(current[:size])
            current = current[size:]
    if current:
        found.append(current)
    return found


def best_passage(text: str, query: str) -> str:
    """The passage that best matches the query (the first one on a tie)."""
    candidates = passages(text) or [""]
    return max(candidates, key=lambda passage: score(query, passage))
