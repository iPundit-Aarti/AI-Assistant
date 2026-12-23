"""Adapters for each kind of web search provider (httpx only).

Every adapter turns the service's answer into `SearchResult`s and drops results without an
http(s) address. Failures become `ProviderError` with the HTTP status at most: never the
key, the query or the service's own message. An address the admin typed (`endpoint`) must
be public unless the provider allows private networks (`lumen.net`); the fixed addresses of
hosted services are not resolved again on every call.

The custom kind calls `GET <endpoint>?q=<query>&limit=<n>` (with `Authorization: Bearer
<api_key>` when a key is saved) and expects `{"results": [{"title", "url", "snippet"}]}`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from lumen.net import BlockedAddress, check_public_url
from lumen.websearch.types import (
    FetchedPage,
    PageFetcher,
    ProviderError,
    SearchProvider,
    SearchResult,
)

SERPER_URL = "https://google.serper.dev/search"
JINA_SEARCH_URL = "https://s.jina.ai/"
JINA_READER_URL = "https://r.jina.ai/"
YOU_URL = "https://api.ydc-index.io/search"
FIRECRAWL_URL = "https://api.firecrawl.dev"

KINDS = ("searxng", "serper", "jina", "you", "firecrawl", "custom")
NEEDS_ENDPOINT = ("searxng", "custom")  # self-hosted: no fixed address
NEEDS_KEY = ("serper", "jina", "you")  # hosted; firecrawl needs one unless self-hosted
CONFIG_KEYS = ("endpoint", "allow_private_network")
TIMEOUT = httpx.Timeout(10.0)
MAX_BYTES = 2_000_000


@dataclass(frozen=True)
class ProviderConfig:
    kind: str
    name: str
    config: dict[str, Any]
    secrets: dict[str, str] = field(default_factory=dict)

    @property
    def endpoint(self) -> str:
        return str(self.config.get("endpoint") or "").rstrip("/")

    @property
    def private_ok(self) -> bool:
        return bool(self.config.get("allow_private_network"))

    @property
    def key(self) -> str:
        return self.secrets.get("api_key", "")


def _web_address(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if urlsplit(text).scheme in {"http", "https"} and urlsplit(text).netloc else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _results(items: Any, title: str, url: str, snippet: str, limit: int) -> list[SearchResult]:
    found: list[SearchResult] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        address = _web_address(item.get(url))
        if address is None:
            continue
        text = item.get(snippet) or ""
        if isinstance(text, list):
            text = " ".join(str(part) for part in text)
        found.append(SearchResult(str(item.get(title) or address), address, str(text)))
        if len(found) >= limit:
            break
    return found


class _Http:
    """One JSON request with the provider's checks and plain errors."""

    def __init__(self, provider: ProviderConfig) -> None:
        self.provider = provider

    async def check(self, url: str) -> None:
        try:
            await check_public_url(url, allow_private_network=self.provider.private_ok)
        except BlockedAddress:
            raise ProviderError(
                f"{self.provider.name}: this address is on a private network or invalid. "
                "Turn on 'Allow private network' only for a trusted intranet service."
            ) from None

    async def json(
        self, method: str, url: str, *, typed: bool = False, **kwargs: Any
    ) -> dict[str, Any]:
        if typed:
            await self.check(url)
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
                response = await client.request(method, url, **kwargs)
        except httpx.HTTPError:
            raise ProviderError(
                f"{self.provider.name}: the service could not be reached."
            ) from None
        if response.status_code >= 400:
            raise ProviderError(
                f"{self.provider.name}: the service answered with HTTP {response.status_code}."
            )
        if len(response.content) > MAX_BYTES:
            raise ProviderError(f"{self.provider.name}: the answer was too large.")
        try:
            data = response.json()
        except ValueError:
            raise ProviderError(f"{self.provider.name}: the answer was not JSON.") from None
        return data if isinstance(data, dict) else {}


class SearxngSearch(_Http):
    async def search(self, query: str, limit: int) -> list[SearchResult]:
        data = await self.json(
            "GET",
            f"{self.provider.endpoint}/search",
            typed=True,
            params={"q": query, "format": "json"},
        )
        return _results(data.get("results"), "title", "url", "content", limit)


class SerperSearch(_Http):
    async def search(self, query: str, limit: int) -> list[SearchResult]:
        data = await self.json(
            "POST",
            self.provider.endpoint or SERPER_URL,
            typed=bool(self.provider.endpoint),
            headers={"X-API-KEY": self.provider.key},
            json={"q": query, "num": limit},
        )
        return _results(data.get("organic"), "title", "link", "snippet", limit)


class JinaSearch(_Http):
    def _headers(self) -> dict[str, str]:
        return {"Accept": "application/json", "Authorization": f"Bearer {self.provider.key}"}

    async def search(self, query: str, limit: int) -> list[SearchResult]:
        data = await self.json("GET", JINA_SEARCH_URL, headers=self._headers(), params={"q": query})
        return _results(data.get("data"), "title", "url", "description", limit)

    async def fetch(self, url: str) -> FetchedPage:
        await self.check(url)
        data = await self.json("GET", f"{JINA_READER_URL}{url}", headers=self._headers())
        page = _dict(data.get("data"))
        return FetchedPage(url, str(page.get("title") or url), str(page.get("content") or ""))


class YouSearch(_Http):
    async def search(self, query: str, limit: int) -> list[SearchResult]:
        data = await self.json(
            "GET",
            YOU_URL,
            headers={"X-API-Key": self.provider.key},
            params={"query": query, "num_web_results": limit},
        )
        return _results(data.get("hits"), "title", "url", "snippets", limit)


class FirecrawlSearch(_Http):
    def _base(self) -> str:
        return self.provider.endpoint or FIRECRAWL_URL

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.provider.key}"} if self.provider.key else {}

    async def search(self, query: str, limit: int) -> list[SearchResult]:
        data = await self.json(
            "POST",
            f"{self._base()}/v1/search",
            typed=bool(self.provider.endpoint),
            headers=self._headers(),
            json={"query": query, "limit": limit},
        )
        return _results(data.get("data"), "title", "url", "description", limit)

    async def fetch(self, url: str) -> FetchedPage:
        await self.check(url)
        data = await self.json(
            "POST",
            f"{self._base()}/v1/scrape",
            typed=bool(self.provider.endpoint),
            headers=self._headers(),
            json={"url": url, "formats": ["markdown"]},
        )
        page = _dict(data.get("data"))
        meta = _dict(page.get("metadata"))
        return FetchedPage(url, str(meta.get("title") or url), str(page.get("markdown") or ""))


class CustomSearch(_Http):
    async def search(self, query: str, limit: int) -> list[SearchResult]:
        headers = {"Authorization": f"Bearer {self.provider.key}"} if self.provider.key else {}
        data = await self.json(
            "GET",
            self.provider.endpoint,
            typed=True,
            headers=headers,
            params={"q": query, "limit": limit},
        )
        return _results(data.get("results"), "title", "url", "snippet", limit)


SEARCHERS: dict[str, type[_Http]] = {
    "searxng": SearxngSearch,
    "serper": SerperSearch,
    "jina": JinaSearch,
    "you": YouSearch,
    "firecrawl": FirecrawlSearch,
    "custom": CustomSearch,
}


def searcher_for(provider: ProviderConfig) -> SearchProvider:
    """The search adapter for this provider's kind."""
    adapter = SEARCHERS.get(provider.kind)
    if adapter is None:
        raise ProviderError("Unknown web search provider kind.")
    return adapter(provider)  # type: ignore[return-value]


def fetcher_for(provider: ProviderConfig) -> PageFetcher | None:
    """A page reader when the provider offers one (Jina, Firecrawl), else None."""
    adapter = searcher_for(provider)
    return adapter if hasattr(adapter, "fetch") else None  # type: ignore[return-value]
