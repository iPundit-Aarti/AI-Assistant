"""Confluence content connector (task 3.4, DESIGN §9.3).

# Ported from onyx-dot-app/onyx @ 0d4a5a3cccf8bb8862f89fab07b19eecb4c97de3
# Original: Copyright (c) DanswerAI / Onyx contributors, MIT License
# Changes: adapted pagination and HTTP behavior to Lumen's connector interface.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from html import unescape
from typing import Any, Literal
from urllib.parse import urljoin, urlsplit

import httpx
from pydantic import Field, SecretStr, field_validator

from lumen.connectors.base import (
    Connector,
    ConnectorContext,
    ConnectorError,
    Deleted,
    FetchedItem,
    ItemRef,
    Skipped,
    TestResult,
)
from lumen.connectors.common import ConnectorHttp, HttpOptions, validate_public_url
from lumen.plugins.registry import register_connector

USER_AGENT = "Lumen Confluence Connector"
PAGE_LIMIT = 25


def _strip_storage_format(value: str) -> str:
    value = re.sub(
        r"<ac:structured-macro\b[^>]*>.*?</ac:structured-macro>",
        "",
        value,
        flags=re.DOTALL | re.IGNORECASE,
    )
    value = re.sub(r"</?(?:ac|ri):[^>]*>", "", value, flags=re.IGNORECASE)
    value = re.sub(r"<(?:ac|ri):[^>]*/>", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+", " ", unescape(value)).strip()
    return value


def _cql_date(value: str) -> str:
    normalized = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
        return parsed.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return value.replace("T", " ").replace("Z", "").split(".")[0]


@register_connector("confluence")
class ConfluenceConnector(Connector):
    """Read Cloud or Data Center pages and attachments as documents."""

    type = "confluence"
    display_name = "Confluence"

    class Settings(Connector.Settings):
        base_url: str = Field(min_length=1)
        deployment: Literal["cloud", "datacenter"] = "cloud"
        spaces: list[str] = Field(default_factory=list)
        include_attachments: bool = True
        excluded_labels: list[str] = Field(default_factory=list)
        allow_private_network: bool = False

        @field_validator("base_url")
        @classmethod
        def _clean_base_url(cls, value: str) -> str:
            value = value.strip().rstrip("/")
            parts = urlsplit(value)
            if parts.scheme not in {"http", "https"} or not parts.hostname:
                raise ValueError("base_url must be an http or https URL")
            if parts.username or parts.password or parts.query or parts.fragment:
                raise ValueError("base_url must not contain credentials or a query")
            return value

        @field_validator("spaces", "excluded_labels")
        @classmethod
        def _clean_lists(cls, values: list[str]) -> list[str]:
            cleaned = [value.strip() for value in values if value.strip()]
            if len(set(cleaned)) != len(cleaned):
                raise ValueError("list values must be unique")
            return cleaned

    class Secrets(Connector.Secrets):
        username: str | None = None
        token: SecretStr = Field(min_length=1)

    settings: ConfluenceConnector.Settings
    secrets: ConfluenceConnector.Secrets

    def __init__(
        self,
        settings: ConfluenceConnector.Settings,
        secrets: ConfluenceConnector.Secrets,
        ctx: ConnectorContext,
    ) -> None:
        super().__init__(settings, secrets, ctx)
        self._sync_started_at: datetime | None = None

    def _http(self) -> ConnectorHttp:
        token = self.secrets.token.get_secret_value()
        headers = {"User-Agent": USER_AGENT}
        auth: httpx.Auth | None = None
        if self.settings.deployment == "cloud":
            auth = httpx.BasicAuth(self.secrets.username or "", token)
        else:
            headers["Authorization"] = f"Bearer {token}"
        return ConnectorHttp(
            base_url=self.settings.base_url,
            headers=headers,
            auth=auth,
            secrets=[token, self.secrets.username or ""],
            options=HttpOptions(requests_per_second=2.0),
        )

    async def _validate_base_url(self) -> None:
        await validate_public_url(
            self.settings.base_url,
            allow_private_network=self.settings.allow_private_network,
        )

    async def test(self) -> TestResult:
        """Called by the portal's Test connection button; does not change the source."""
        await self._validate_base_url()
        async with self._http() as http:
            try:
                response = await http.get(
                    "/rest/api/content",
                    params={"limit": "1", "expand": "version"},
                )
            except Exception as error:
                return TestResult(ok=False, message=f"Confluence was not reachable: {error}")
        if response.status_code == 200:
            return TestResult(ok=True, message="Connected to Confluence.")
        return TestResult(ok=False, message=f"Confluence returned HTTP {response.status_code}.")

    def _cql(self, cursor: dict[str, Any] | None) -> str:
        clauses = ["type=page"]
        if cursor and cursor.get("updated_at"):
            clauses.append(f'lastModified >= "{_cql_date(str(cursor["updated_at"]))}"')
        if self.settings.spaces:
            keys = ",".join(f'"{key.replace(chr(34), "")}"' for key in self.settings.spaces)
            clauses.append(f"space in ({keys})")
        return " AND ".join(clauses)

    async def _search_pages(
        self,
        http: ConnectorHttp,
        cursor: dict[str, Any] | None,
    ) -> AsyncIterator[dict[str, Any]]:
        start = 0
        while True:
            response = await http.get(
                "/rest/api/content/search",
                params={
                    "cql": self._cql(cursor),
                    "start": str(start),
                    "limit": str(PAGE_LIMIT),
                    "expand": "ancestors,body.storage,version,metadata.labels,space",
                },
            )
            data = response.json()
            results = data.get("results", [])
            for result in results:
                labels = {
                    label.get("name")
                    for label in result.get("metadata", {}).get("labels", {}).get("results", [])
                    if isinstance(label, dict)
                }
                if labels.intersection(self.settings.excluded_labels):
                    continue
                yield result
            size = len(results)
            start += size
            if not size:
                return
            next_link = data.get("_links", {}).get("next")
            if not next_link:
                total = data.get("total")
                if isinstance(total, int) and start >= total:
                    return
                if size < PAGE_LIMIT:
                    return

    def _space_key(self, page: dict[str, Any]) -> str:
        space = page.get("space")
        if isinstance(space, dict):
            key = space.get("key")
            if isinstance(key, str):
                return key
        if self.settings.spaces and len(self.settings.spaces) == 1:
            return self.settings.spaces[0]
        return "UNKNOWN"

    def _page_path(self, page: dict[str, Any]) -> str:
        ancestors = page.get("ancestors", [])
        titles = [
            ancestor["title"].strip("/")
            for ancestor in ancestors
            if isinstance(ancestor, dict) and ancestor.get("title")
        ]
        title = str(page.get("title", "")).strip("/")
        parts = [f"space:{self._space_key(page)}", *titles, title]
        return "/".join(part for part in parts if part)

    def _page_updated_at(self, page: dict[str, Any]) -> datetime | None:
        version = page.get("version")
        when = version.get("when") if isinstance(version, dict) else None
        if not isinstance(when, str):
            return None
        try:
            return datetime.fromisoformat(when.replace("Z", "+00:00"))
        except ValueError:
            return None

    async def list_changes(
        self, cursor: dict[str, Any] | None
    ) -> AsyncIterator[ItemRef | Deleted | Skipped]:
        """Yield changed pages and attachments; removed pages come from list_all_ids."""
        await self._validate_base_url()
        self._sync_started_at = datetime.now(UTC)
        async with self._http() as http:
            async for page in self._search_pages(http, cursor):
                page_id = str(page.get("id", ""))
                if not page_id:
                    continue
                ref = ItemRef(
                    external_id=page_id,
                    path=self._page_path(page),
                    mime_type="text/html",
                    updated_at=self._page_updated_at(page),
                    size_bytes=None,
                    extra={
                        "kind": "page",
                        "title": str(page.get("title", "")),
                        "url": str(page.get("_links", {}).get("webui", "")),
                    },
                )
                yield ref
                if not self.settings.include_attachments:
                    continue
                start = 0
                while True:
                    response = await http.get(
                        f"/rest/api/content/{page_id}/child/attachment",
                        params={"start": str(start), "limit": str(PAGE_LIMIT)},
                    )
                    data = response.json()
                    attachments = data.get("results", [])
                    for attachment in attachments:
                        attachment_id = str(attachment.get("id", ""))
                        if not attachment_id:
                            continue
                        title = str(attachment.get("title", attachment_id))
                        download = str(attachment.get("_links", {}).get("download", ""))
                        media_type = str(
                            attachment.get("metadata", {}).get(
                                "mediaType", "application/octet-stream"
                            )
                        )
                        yield ItemRef(
                            external_id=attachment_id,
                            path=f"{self._page_path(page).rstrip('/')}/{title}",
                            mime_type=media_type,
                            updated_at=None,
                            extra={
                                "kind": "attachment",
                                "parent_id": page_id,
                                "download": download,
                                "title": title,
                            },
                        )
                    size = len(attachments)
                    start += size
                    if not size or size < PAGE_LIMIT:
                        break

    async def list_all_ids(self) -> AsyncIterator[str]:
        """List every current page ID for the daily deletion check."""
        await self._validate_base_url()
        async with self._http() as http:
            async for page in self._search_pages(http, None):
                page_id = str(page.get("id", ""))
                if page_id:
                    yield page_id

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        """Fetch a page or attachment."""
        await self._validate_base_url()
        async with self._http() as http:
            if ref.extra.get("kind") == "attachment":
                download = str(ref.extra.get("download", ""))
                if not download:
                    raise ConnectorError("Confluence attachment did not provide a download URL")
                download_url = urljoin(
                    self.settings.base_url + "/",
                    download,
                )
                if urlsplit(download_url).netloc != urlsplit(self.settings.base_url).netloc:
                    raise ConnectorError("Confluence attachment URL left the configured server")
                response = await http.get(download_url)
                return FetchedItem(
                    external_id=ref.external_id,
                    title=str(ref.extra.get("title", ref.external_id)),
                    content=response.content,
                    mime_type=ref.mime_type or "application/octet-stream",
                    url=download_url,
                    path=ref.path,
                )
            response = await http.get(
                f"/rest/api/content/{ref.external_id}",
                params={"expand": "ancestors,body.storage,version,metadata.labels,space"},
            )
            page = response.json()
            storage = page.get("body", {}).get("storage", {}).get("value", "")
            webui = str(page.get("_links", {}).get("webui", ""))
            url = urljoin(self.settings.base_url + "/", webui.lstrip("/"))
            return FetchedItem(
                external_id=ref.external_id,
                title=str(page.get("title", ref.extra.get("title", ""))),
                text=_strip_storage_format(storage),
                mime_type="text/html",
                url=url,
                path=ref.path,
                updated_at=self._page_updated_at(page),
            )

    def new_cursor(self) -> dict[str, Any]:
        """Save the sync start so an interrupted sync cannot lose newer pages."""
        return {
            "updated_at": (self._sync_started_at or datetime.now(UTC))
            .isoformat()
            .replace("+00:00", "Z")
        }
