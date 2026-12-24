"""The Search link connector (pilot, 2026-12-24): a source that stores settings only.

For sites whose pages Lumen may not read or store. It has no documents: nothing to sync,
list or fetch, and "Test connection" only checks the settings. Lumen never sends a
request to the site; the person's browser opens the link (`lumen.searchlinks`).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from lumen.connectors.base import (
    CannotListAllIds,
    Connector,
    Deleted,
    FetchedItem,
    ItemRef,
    ItemRejected,
    Skipped,
    TestResult,
)
from lumen.plugins.registry import register_connector
from lumen.searchlinks.config import SearchLinkConfig

TYPE = "search_link"


@register_connector(TYPE)
class SearchLinkConnector(Connector):
    """Settings for links the person opens in their own browser."""

    type = TYPE
    display_name = "Search link"
    lists_all_ids = False
    stores_clean_settings = True  # domains saved as cleaned host names

    class Settings(Connector.Settings, SearchLinkConfig):
        """Template, encoding rules and filters (see `lumen.searchlinks.config`)."""

    async def test(self) -> TestResult:
        """Checks nothing beyond the settings: the site is never contacted."""
        return TestResult(
            True,
            "The settings are valid. Lumen never contacts this site: "
            "people's browsers open the link.",
        )

    async def list_changes(
        self, cursor: dict[str, Any] | None
    ) -> AsyncIterator[ItemRef | Deleted | Skipped]:
        """No documents, ever."""
        return
        yield  # makes this an async generator

    async def list_all_ids(self) -> AsyncIterator[str]:
        """A search link has no documents to list."""
        raise CannotListAllIds("A search link source has no documents.")
        yield ""  # pragma: no cover (makes this an async generator)

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        """Never called: there is nothing to download."""
        raise ItemRejected("A search link source has no documents.")

    def new_cursor(self) -> dict[str, Any]:
        """Nothing to remember between syncs."""
        return {}
