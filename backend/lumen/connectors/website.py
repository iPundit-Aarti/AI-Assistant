"""A bounded, robots-aware website connector (DESIGN §9.2)."""

from __future__ import annotations

import fnmatch
import re
import urllib.robotparser
from collections import deque
from collections.abc import AsyncIterator, Iterable
from typing import Any, Literal, Self
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from pydantic import Field, SecretStr, field_validator, model_validator

from lumen._vendor.onyx.web import parse_page, sitemap_urls
from lumen.connectors.base import (
    Connector,
    ConnectorContext,
    ConnectorError,
    FetchedItem,
    ItemRef,
    ItemRejected,
    Skipped,
    TestResult,
)
from lumen.connectors.common import (
    ConnectorHttp,
    ConnectorHttpError,
    HttpOptions,
    validate_public_url,
)
from lumen.plugins.registry import register_connector

USER_AGENT = "Lumen Website Connector"
MAX_REDIRECTS = 5
REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}
HTML_TYPES = {"text/html", "application/xhtml+xml"}


_NOT_BARE = re.compile(r"^(?:https?[:/]|[a-z][a-z0-9+.-]*:(?!\d))", re.I)


def web_address(text: str) -> str:
    """A start or sitemap URL as typed -> `https://host/path`. A bare `www.example.com`
    gets `https://`; anything else that is not a plain http(s) address is refused in
    words an admin understands."""
    value = text.strip()
    problem = f"'{value}' is not a full web address. Use one like https://www.example.com/"
    if any(char.isspace() for char in value):
        raise ValueError(problem)
    if "://" not in value:
        if _NOT_BARE.match(value):  # "https//x", "https:x", "mailto:x" are typos, not hosts
            raise ValueError(problem)
        value = f"https://{value}"
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        raise ValueError(problem) from None
    if (
        parts.scheme.lower() not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValueError(problem)
    return urlunsplit((parts.scheme.lower(), parts.netloc, parts.path or "/", parts.query, ""))


def host_name(text: str) -> str:
    """An allowed domain as typed (`www.example.com`, `https://www.example.com/`) -> its
    lower-case host name."""
    value = text.strip()
    problem = f"'{value}' is not a host name. Use one like www.example.com"
    try:
        parts = urlsplit(value if "://" in value else f"//{value}")
        if (
            not parts.hostname
            or parts.port is not None
            or parts.username is not None
            or parts.password is not None
            or parts.scheme.lower() not in {"", "http", "https"}
        ):
            raise ValueError
    except ValueError:
        raise ValueError(problem) from None
    return parts.hostname.lower().rstrip(".")


class _RobotsDisallowed(ConnectorError):
    """A requested URL or redirect is excluded by the destination's robots.txt."""


@register_connector("website")
class WebsiteConnector(Connector):
    """Crawl pages on explicitly allowed domains and pass cleaned HTML to Docling."""

    type = "website"
    display_name = "Website"
    stores_clean_settings = True

    class Settings(Connector.Settings):
        mode: Literal["indexed", "live"] = Field(
            default="indexed",
            title="Mode",
            description=(
                "Indexed (stored): Lumen reads the pages ahead of time and keeps their text; "
                "answers are fast, pages are as fresh as the last sync. Live (not stored): "
                "Lumen keeps only these settings and reads the pages when someone asks; "
                "slower, always current, no page text is saved."
            ),
            json_schema_extra={"x-enum-labels": ["Indexed (stored)", "Live (not stored)"]},
        )
        start_urls: list[str] = Field(
            min_length=1,
            title="Start URLs",
            description="Full web addresses, for example https://www.example.com/",
        )
        allowed_domains: list[str] = Field(
            default_factory=list,
            title="Allowed domains",
            description="Host names Lumen may read, for example www.example.com. "
            "Leave empty to use the start URLs' hosts.",
        )
        max_depth: int = Field(default=3, ge=0, le=10, title="Max depth")
        max_pages: int = Field(
            default=50,
            ge=1,
            le=10_000,
            title="Max pages",
            description="Start small; raise it after the first sync looks right.",
        )
        include_patterns: list[str] = Field(
            default_factory=list,
            title="Include patterns",
            description="Only pages matching one of these, for example */services/*",
        )
        exclude_patterns: list[str] = Field(
            default_factory=list,
            title="Exclude patterns",
            description="Skip pages matching one of these, for example */login*",
        )
        sitemap_url: str | None = Field(
            default=None,
            title="Sitemap URL",
            description="Optional, for example https://www.example.com/sitemap.xml",
        )
        allow_private_network: bool = Field(
            default=False,
            title="Allow private network",
            description="Warning: lets Lumen read addresses inside your network "
            "(intranet, 192.168.x.x, localhost). Turn on only for an internal site you trust.",
        )

        @field_validator("start_urls", mode="before")
        @classmethod
        def _web_addresses(cls, urls: object) -> object:
            if not isinstance(urls, list):
                return urls
            return [web_address(str(url)) for url in urls if str(url).strip()]

        @field_validator("sitemap_url", mode="before")
        @classmethod
        def _sitemap_address(cls, url: object) -> object:
            if url is None or (isinstance(url, str) and not url.strip()):
                return None
            return web_address(str(url))

        @field_validator("allowed_domains", mode="before")
        @classmethod
        def _normalize_domains(cls, domains: object) -> object:
            if not isinstance(domains, list):
                return domains
            normalized: list[str] = []
            for domain in domains:
                value = str(domain).strip()
                if not value:
                    continue
                host = host_name(value)
                if host not in normalized:
                    normalized.append(host)
            return normalized

        @model_validator(mode="after")
        def _default_domains(self) -> Self:
            if not self.allowed_domains:
                hosts: list[str] = []
                for url in self.start_urls:
                    host = (urlsplit(url).hostname or "").rstrip(".")
                    if host and host not in hosts:
                        hosts.append(host)
                self.allowed_domains = hosts
            return self

    class Secrets(Connector.Secrets):
        request_header_name: str | None = Field(default=None, title="Request header name")
        request_header_value: SecretStr | None = Field(default=None, title="Request header value")

        @field_validator("request_header_name", "request_header_value", mode="before")
        @classmethod
        def _empty_is_unset(cls, value: object) -> object:
            return None if isinstance(value, str) and not value.strip() else value

        @field_validator("request_header_name")
        @classmethod
        def _valid_header_name(cls, value: str | None) -> str | None:
            if value is not None and (
                not value.isascii()
                or not value
                or not all(char.isalnum() or char in "!#$%&'*+-.^_`|~" for char in value)
            ):
                raise ValueError("request_header_name is not a valid HTTP header name")
            return value

        @field_validator("request_header_value")
        @classmethod
        def _valid_header_value(cls, value: SecretStr | None) -> SecretStr | None:
            if value is not None and any(char in value.get_secret_value() for char in "\r\n"):
                raise ValueError("request_header_value must not contain line breaks")
            return value

        @model_validator(mode="after")
        def _require_header_pair(self) -> Self:
            if (self.request_header_name is None) != (self.request_header_value is None):
                raise ValueError(
                    "request_header_name and request_header_value must be set together"
                )
            return self

    settings: WebsiteConnector.Settings
    secrets: WebsiteConnector.Secrets

    def __init__(
        self,
        settings: WebsiteConnector.Settings,
        secrets: WebsiteConnector.Secrets,
        ctx: ConnectorContext,
    ) -> None:
        super().__init__(settings, secrets, ctx)

    def _http(self) -> ConnectorHttp:
        headers = {"User-Agent": USER_AGENT}
        secret_values: list[str] = []
        if self.secrets.request_header_name and self.secrets.request_header_value:
            value = self.secrets.request_header_value.get_secret_value()
            headers[self.secrets.request_header_name] = value
            secret_values.append(value)
        return ConnectorHttp(
            headers=headers,
            secrets=secret_values,
            options=HttpOptions(requests_per_second=2.0),
        )

    def _clean_url(self, url: str) -> str:
        try:
            parts = urlsplit(url)
            if (
                parts.scheme.lower() not in {"http", "https"}
                or not parts.hostname
                or parts.username is not None
                or parts.password is not None
            ):
                raise ValueError
            _ = parts.port
        except ValueError:
            raise ConnectorError("website URL must be a valid http or https URL") from None
        return urlunsplit((parts.scheme.lower(), parts.netloc, parts.path or "/", parts.query, ""))

    def _web_links(self, base: str, hrefs: Iterable[str]) -> list[str]:
        """The http(s) addresses among a page's links or a sitemap's entries. `mailto:`,
        `tel:`, `javascript:` and broken links are skipped instead of failing the sync."""
        links: list[str] = []
        for href in hrefs:
            try:
                links.append(self._clean_url(urljoin(base, href.strip())))
            except (ConnectorError, ValueError):
                continue
        return links

    def _is_allowed_domain(self, url: str) -> bool:
        host = urlsplit(url).hostname
        return bool(
            host
            and host.lower().rstrip(".")
            in {domain.lower().rstrip(".") for domain in self.settings.allowed_domains}
        )

    @staticmethod
    def _display_url(url: str) -> str:
        return urlunsplit(urlsplit(url)._replace(query="", fragment=""))

    async def _validate_target(self, url: str) -> str:
        clean_url = self._clean_url(url)
        if not self._is_allowed_domain(clean_url):
            raise ConnectorError("website URL is outside allowed_domains")
        await validate_public_url(
            clean_url,
            allow_private_network=self.settings.allow_private_network,
        )
        return clean_url

    async def _request(
        self,
        http: ConnectorHttp,
        url: str,
        robots_cache: dict[str, urllib.robotparser.RobotFileParser] | None = None,
    ) -> tuple[str, httpx.Response]:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            current = await self._validate_target(current)
            if robots_cache is not None:
                robots = await self._robots(http, current, robots_cache)
                if not robots.can_fetch(USER_AGENT, current):
                    raise _RobotsDisallowed(
                        f"{self._display_url(current)} is disallowed by robots.txt"
                    )
            response = await http.get(current, follow_redirects=False)
            if response.status_code not in REDIRECT_STATUS_CODES:
                if 300 <= response.status_code < 400:
                    raise ConnectorError("website returned an unsupported redirect")
                return current, response
            location = response.headers.get("Location")
            if not location:
                raise ConnectorError("website redirect did not include a target")
            current = urljoin(current, location)
        raise ConnectorError("website exceeded the redirect limit")

    async def _robots(
        self,
        http: ConnectorHttp,
        url: str,
        cache: dict[str, urllib.robotparser.RobotFileParser],
    ) -> urllib.robotparser.RobotFileParser:
        parts = urlsplit(url)
        origin = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
        if origin in cache:
            return cache[origin]
        robots_url = urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))
        parser = urllib.robotparser.RobotFileParser()
        parser.set_url(robots_url)
        try:
            _, response = await self._request(http, robots_url)
        except ConnectorHttpError as error:
            if error.status_code is None or not 400 <= error.status_code < 500:
                raise
            parser.parse([])
        else:
            parser.parse(response.text.splitlines())
        cache[origin] = parser
        return parser

    def _is_included(self, url: str) -> bool:
        return not self.settings.include_patterns or any(
            fnmatch.fnmatchcase(url, pattern) for pattern in self.settings.include_patterns
        )

    def _is_excluded(self, url: str) -> bool:
        return not any(
            fnmatch.fnmatchcase(url, pattern) for pattern in self.settings.exclude_patterns
        )

    async def test(self) -> TestResult:
        """Check that the first configured site is reachable and safe to read."""
        try:
            first = await self._validate_target(self.settings.start_urls[0])
            async with self._http() as http:
                await self._request(http, first, {})
        except ConnectorError as error:
            return TestResult(False, str(error))
        return TestResult(True, "website is reachable and allowed")

    async def list_changes(self, cursor: dict[str, Any] | None) -> AsyncIterator[ItemRef | Skipped]:
        """List the current bounded set of crawlable pages. A live source stores no pages,
        so it lists none."""
        if self.settings.mode == "live":
            return
        async with self._http() as http:
            robots_cache: dict[str, urllib.robotparser.RobotFileParser] = {}
            if self.settings.sitemap_url:
                sitemap_url = await self._validate_target(self.settings.sitemap_url)
                _, sitemap_response = await self._request(http, sitemap_url)
                urls = sitemap_urls(sitemap_url, sitemap_response.content)
                if not urls:
                    raise ConnectorError("website sitemap is invalid or contains no page URLs")
                queue = deque((url, 0) for url in self._web_links(sitemap_url, urls))
                recursive = False
            else:
                queue = deque((self._clean_url(url), 0) for url in self.settings.start_urls)
                recursive = True

            visited: set[str] = set()
            while queue and len(visited) < self.settings.max_pages:
                url, depth = queue.popleft()
                if url in visited:
                    continue
                visited.add(url)
                if not self._is_allowed_domain(url) or not self._is_excluded(url):
                    continue
                url = await self._validate_target(url)
                robots = await self._robots(http, url, robots_cache)
                if not robots.can_fetch(USER_AGENT, url):
                    continue

                if recursive and depth < self.settings.max_depth:
                    try:
                        final_url, response = await self._request(http, url, robots_cache)
                    except _RobotsDisallowed:
                        continue
                    except ConnectorHttpError as error:
                        if error.status_code in {404, 410}:
                            yield Skipped(url, str(error), error=True)
                            continue
                        raise
                    content_type = response.headers.get("Content-Type", "").split(";", 1)[0]
                    if content_type.lower() in HTML_TYPES:
                        for linked in self._web_links(final_url, parse_page(response.text).links):
                            if self._is_allowed_domain(linked):
                                queue.append((linked, depth + 1))

                if not self._is_included(url):
                    continue
                parsed = urlsplit(url)
                yield ItemRef(
                    external_id=url,
                    path=parsed.path or "/",
                    mime_type="text/html",
                )

    async def list_all_ids(self) -> AsyncIterator[str]:
        """List every current page for the deletion check."""
        async for item in self.list_changes(None):
            if isinstance(item, ItemRef):
                yield item.external_id

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        """Download a page, remove navigation/footer material, and preserve its URL."""
        url = await self._validate_target(ref.external_id)
        try:
            async with self._http() as http:
                final_url, response = await self._request(http, url, {})
        except _RobotsDisallowed as error:
            raise ItemRejected(str(error)) from None
        except ConnectorHttpError as error:
            raise ItemRejected(
                f"{self._display_url(url)} could not be fetched "
                f"({error.status_code or 'network error'})"
            ) from None

        content_type = response.headers.get("Content-Type", "text/html").split(";", 1)[0].lower()
        if content_type not in HTML_TYPES:
            if content_type != "application/pdf":
                raise ItemRejected(
                    f"{self._display_url(url)} has unsupported content type "
                    f"{content_type or '(missing)'}"
                )
            return FetchedItem(
                external_id=ref.external_id,
                title=urlsplit(final_url).path.rsplit("/", 1)[-1] or final_url,
                content=response.content,
                mime_type=content_type,
                url=final_url,
                path=urlsplit(final_url).path or "/",
            )

        page = parse_page(response.text)
        path = urlsplit(final_url).path or "/"
        title = page.title or path.rstrip("/").rsplit("/", 1)[-1] or final_url
        return FetchedItem(
            external_id=ref.external_id,
            title=title,
            content=page.html.encode("utf-8"),
            mime_type="text/html",
            url=final_url,
            path=path,
        )

    def new_cursor(self) -> dict[str, Any]:
        """A crawl has no incremental cursor; each sync compares its current pages."""
        return {}
