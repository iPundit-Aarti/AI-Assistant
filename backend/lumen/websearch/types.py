"""Plain data classes and the two interfaces every provider adapter implements."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from lumen.errors import LumenError


class ProviderError(LumenError):
    """A provider call failed. The message is safe to show: never a key or a query."""

    code = "web_provider_failed"
    status = 502


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str


@dataclass(frozen=True)
class FetchedPage:
    url: str
    title: str
    text: str


class SearchProvider(Protocol):
    async def search(self, query: str, limit: int) -> list[SearchResult]:
        """Up to `limit` results for `query`; ProviderError on failure."""
        ...


class PageFetcher(Protocol):
    async def fetch(self, url: str) -> FetchedPage:
        """The readable text of one page; ProviderError on failure."""
        ...
