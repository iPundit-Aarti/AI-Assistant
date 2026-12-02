"""Small web-crawling helpers ported from Onyx's MIT-licensed web connector."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser
from urllib.parse import urljoin

# Ported from onyx-dot-app/onyx @ 0d4a5a3cccf8bb8862f89fab07b19eecb4c97de3
# backend/onyx/connectors/web/connector.py.
# Original: Copyright (c) DanswerAI / Onyx contributors, MIT License (see LICENSE).
# Changes: replaced BeautifulSoup with the standard library parser; Lumen applies
# domain, robots.txt, and private-network policy in its connector.

_REMOVED_TAGS = {"footer", "nav", "script", "style"}


@dataclass(frozen=True)
class ParsedPage:
    """A cleaned HTML page and the links discovered outside navigation and footers."""

    html: str
    title: str
    links: tuple[str, ...]


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.html_parts: list[str] = []
        self.title_parts: list[str] = []
        self.links: list[str] = []
        self._removed: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._removed:
            if tag in _REMOVED_TAGS:
                self._removed.append(tag)
            return
        if tag in _REMOVED_TAGS:
            self._removed.append(tag)
            return
        if tag == "title":
            self._in_title = True
        if tag == "a":
            href = next((value for name, value in attrs if name == "href"), None)
            if href:
                self.links.append(href.replace("\\", "/"))
        self.html_parts.append(self.get_starttag_text() or f"<{tag}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._removed:
            return
        if tag in _REMOVED_TAGS:
            return
        self.html_parts.append(self.get_starttag_text() or f"<{tag}/>")

    def handle_endtag(self, tag: str) -> None:
        if self._removed:
            if tag == self._removed[-1]:
                self._removed.pop()
            return
        if tag == "title":
            self._in_title = False
        self.html_parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._removed:
            return
        if self._in_title:
            self.title_parts.append(data)
        self.html_parts.append(escape(data))


class _SitemapParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.urls: list[str] = []
        self._loc_depth = 0
        self._loc_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower().rsplit(":", 1)[-1] == "loc":
            self._loc_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower().rsplit(":", 1)[-1] == "loc" and self._loc_depth:
            self._loc_depth -= 1
            if not self._loc_depth:
                location = "".join(self._loc_parts).strip()
                if location:
                    self.urls.append(location)
                self._loc_parts.clear()

    def handle_data(self, data: str) -> None:
        if self._loc_depth:
            self._loc_parts.append(data)


def parse_page(source: str) -> ParsedPage:
    """Remove non-content tags and collect the page title and crawl links."""
    parser = _PageParser()
    parser.feed(source)
    parser.close()
    return ParsedPage(
        html="".join(parser.html_parts),
        title=" ".join(" ".join(parser.title_parts).split()),
        links=tuple(parser.links),
    )


def sitemap_urls(source_url: str, content: bytes) -> list[str]:
    """Read page URLs from a sitemap XML document, resolving relative locations."""
    parser = _SitemapParser()
    parser.feed(content.decode("utf-8-sig", errors="replace"))
    parser.close()
    return [urljoin(source_url, location) for location in parser.urls]
