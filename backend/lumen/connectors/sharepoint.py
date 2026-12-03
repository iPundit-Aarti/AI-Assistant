"""SharePoint and OneDrive content connector (task 3.6, DESIGN §9.6).

# Ported from onyx-dot-app/onyx @ 0d4a5a3cccf8bb8862f89fab07b19eecb4c97de3
# Original: Copyright (c) DanswerAI / Onyx contributors, MIT License (see _vendor/onyx/LICENSE).
# Changes: reduced to configured sites, Graph drive delta, and file content.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from msal import ConfidentialClientApplication
from msal.exceptions import MsalError
from pydantic import Field, SecretStr, field_validator, model_validator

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
from lumen.connectors.common import ConnectorHttp
from lumen.plugins.registry import register_connector

GRAPH_API = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"


def _graph_link(value: Any) -> str:
    if not isinstance(value, str):
        raise ConnectorError("Microsoft Graph returned an invalid continuation link")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or parsed.netloc.lower() != "graph.microsoft.com"
        or not parsed.path.startswith("/v1.0/")
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ConnectorError("Microsoft Graph returned an invalid continuation link")
    return value


def _updated_at(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConnectorError("Microsoft Graph returned an invalid file timestamp")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ConnectorError("Microsoft Graph returned an invalid file timestamp") from None


def _item_path(site_name: str, drive_name: str, item: dict[str, Any]) -> str:
    parent = item.get("parentReference")
    parent_path = parent.get("path", "") if isinstance(parent, dict) else ""
    relative = parent_path.partition("root:")[2] if isinstance(parent_path, str) else ""
    folders = [unquote(part) for part in relative.strip("/").split("/") if part]
    name = item.get("name")
    if not isinstance(name, str) or not name:
        raise ConnectorError("Microsoft Graph returned a file without a name")
    return "/".join((f"site:{site_name}", drive_name, *folders, name))


@register_connector("sharepoint")
class SharePointConnector(Connector):
    """Read configured SharePoint sites and OneDrive personal sites through Graph."""

    type = "sharepoint"
    display_name = "SharePoint / OneDrive"

    class Settings(Connector.Settings):
        tenant_id: str = Field(min_length=1)
        client_id: str = Field(min_length=1)
        sites: list[str] = Field(min_length=1)
        libraries: list[str] = Field(default_factory=list)

        @field_validator("sites")
        @classmethod
        def _validate_sites(cls, sites: list[str]) -> list[str]:
            normalized: list[str] = []
            for site in sites:
                site = site.strip().rstrip("/")
                try:
                    parsed = urlsplit(site)
                    _ = parsed.port
                    valid = (
                        parsed.scheme == "https"
                        and parsed.hostname is not None
                        and parsed.port is None
                        and parsed.username is None
                        and parsed.password is None
                        and not parsed.query
                        and not parsed.fragment
                    )
                except ValueError:
                    valid = False
                if not valid:
                    raise ValueError("sites must contain HTTPS SharePoint or OneDrive URLs")
                normalized.append(site)
            if len(set(normalized)) != len(normalized):
                raise ValueError("sites must be unique")
            return normalized

        @field_validator("libraries")
        @classmethod
        def _validate_libraries(cls, libraries: list[str]) -> list[str]:
            normalized = [library.strip() for library in libraries]
            if any(not library for library in normalized):
                raise ValueError("libraries cannot contain empty names")
            if len({library.casefold() for library in normalized}) != len(normalized):
                raise ValueError("libraries must be unique")
            return normalized

    class Secrets(Connector.Secrets):
        client_secret: SecretStr | None = None
        certificate_private_key: SecretStr | None = None
        certificate_thumbprint: str | None = None
        certificate_password: SecretStr | None = None

        @model_validator(mode="after")
        def _validate_authentication(self) -> SharePointConnector.Secrets:
            has_secret = self.client_secret is not None
            has_certificate = self.certificate_private_key is not None
            if has_secret == has_certificate:
                raise ValueError("provide exactly one of client_secret or certificate_private_key")
            if has_certificate and not self.certificate_thumbprint:
                raise ValueError("certificate_thumbprint is required with certificate_private_key")
            if not has_certificate and (
                self.certificate_thumbprint is not None or self.certificate_password is not None
            ):
                raise ValueError("certificate settings require certificate_private_key")
            return self

    settings: SharePointConnector.Settings
    secrets: SharePointConnector.Secrets

    def __init__(
        self,
        settings: SharePointConnector.Settings,
        secrets: SharePointConnector.Secrets,
        ctx: ConnectorContext,
    ) -> None:
        super().__init__(settings, secrets, ctx)
        if secrets.client_secret is not None:
            credential: str | dict[str, str] = secrets.client_secret.get_secret_value()
        else:
            private_key = secrets.certificate_private_key
            thumbprint = secrets.certificate_thumbprint
            if private_key is None or thumbprint is None:
                raise ConnectorError("Microsoft Graph certificate credentials are incomplete")
            credential = {
                "private_key": private_key.get_secret_value(),
                "thumbprint": thumbprint,
            }
            if secrets.certificate_password is not None:
                credential["passphrase"] = secrets.certificate_password.get_secret_value()
        self._client_credential = credential
        self._msal: ConfidentialClientApplication | None = None
        self._msal_lock = threading.Lock()
        self._delta_links: dict[str, str] = {}

    def _acquire_token(self) -> dict[str, Any]:
        with self._msal_lock:
            if self._msal is None:
                self._msal = ConfidentialClientApplication(
                    client_id=self.settings.client_id,
                    client_credential=self._client_credential,
                    authority=f"https://login.microsoftonline.com/{self.settings.tenant_id}",
                )
            result = self._msal.acquire_token_for_client(scopes=[GRAPH_SCOPE])
            if not isinstance(result, dict):
                raise ConnectorError("Microsoft Graph authentication returned an invalid response")
            token_response: dict[str, Any] = {}
            for key, value in result.items():
                if not isinstance(key, str):
                    raise ConnectorError(
                        "Microsoft Graph authentication returned an invalid response"
                    )
                token_response[key] = value
            return token_response

    async def _http(self) -> ConnectorHttp:
        try:
            result = await asyncio.to_thread(self._acquire_token)
        except (MsalError, OSError, ValueError) as error:
            raise ConnectorError("Microsoft Graph authentication failed") from error
        token = result.get("access_token")
        if not isinstance(token, str) or not token:
            raise ConnectorError("Microsoft Graph authentication failed")
        secrets = [
            token,
            self.secrets.client_secret.get_secret_value()
            if self.secrets.client_secret is not None
            else "",
            self.secrets.certificate_private_key.get_secret_value()
            if self.secrets.certificate_private_key is not None
            else "",
            self.secrets.certificate_password.get_secret_value()
            if self.secrets.certificate_password is not None
            else "",
        ]
        return ConnectorHttp(
            base_url=GRAPH_API,
            headers={"Authorization": f"Bearer {token}"},
            secrets=secrets,
        )

    async def _json(self, http: ConnectorHttp, url: str) -> dict[str, Any]:
        response = await http.get(url)
        try:
            data = response.json()
        except ValueError:
            raise ConnectorError("Microsoft Graph returned invalid JSON") from None
        if not isinstance(data, dict):
            raise ConnectorError("Microsoft Graph returned an invalid response")
        return data

    async def _site(self, http: ConnectorHttp, site_url: str) -> tuple[str, str]:
        parsed = urlsplit(site_url)
        path = quote(unquote(parsed.path).strip("/"), safe="/")
        data = await self._json(http, f"/sites/{parsed.netloc}:/{path}")
        site_id = data.get("id")
        site_name = data.get("displayName") or data.get("name")
        if not isinstance(site_id, str) or not site_id or not isinstance(site_name, str):
            raise ConnectorError("Microsoft Graph returned incomplete site metadata")
        return site_id, site_name

    async def _paged_values(self, http: ConnectorHttp, url: str) -> AsyncIterator[dict[str, Any]]:
        next_url: str | None = url
        while next_url is not None:
            data = await self._json(http, next_url)
            values = data.get("value", [])
            if not isinstance(values, list):
                raise ConnectorError("Microsoft Graph returned an invalid page")
            for item in values:
                if not isinstance(item, dict):
                    raise ConnectorError("Microsoft Graph returned an invalid page item")
                yield item
            link = data.get("@odata.nextLink")
            next_url = _graph_link(link) if link is not None else None

    async def _targets(self, http: ConnectorHttp) -> list[tuple[str, str, str]]:
        targets: list[tuple[str, str, str]] = []
        found_libraries: set[str] = set()
        configured_libraries = {name.casefold() for name in self.settings.libraries}
        for site_url in self.settings.sites:
            site_id, site_name = await self._site(http, site_url)
            drives_url = f"/sites/{quote(site_id, safe='')}/drives"
            async for drive in self._paged_values(http, drives_url):
                drive_id = drive.get("id")
                drive_name = drive.get("name")
                if not isinstance(drive_id, str) or not drive_id or not isinstance(drive_name, str):
                    raise ConnectorError("Microsoft Graph returned incomplete drive metadata")
                if configured_libraries and drive_name.casefold() not in configured_libraries:
                    continue
                found_libraries.add(drive_name.casefold())
                targets.append((site_name, drive_id, drive_name))
        missing = configured_libraries - found_libraries
        if missing:
            names = ", ".join(sorted(missing))
            raise ConnectorError(f"Configured document libraries were not found: {names}")
        return targets

    def _load_cursor(self, cursor: dict[str, Any] | None) -> None:
        raw_links = cursor.get("drives", {}) if cursor else {}
        if not isinstance(raw_links, dict):
            raise ConnectorError("SharePoint sync cursor is invalid")
        links: dict[str, str] = {}
        for drive_id, link in raw_links.items():
            if not isinstance(drive_id, str) or not drive_id:
                raise ConnectorError("SharePoint sync cursor contains an invalid drive ID")
            links[drive_id] = _graph_link(link)
        self._delta_links = links

    async def _drive_changes(
        self,
        http: ConnectorHttp,
        site_name: str,
        drive_id: str,
        drive_name: str,
    ) -> AsyncIterator[ItemRef | Deleted | Skipped]:
        start_url = f"/drives/{quote(drive_id, safe='')}/root/delta"
        next_url = self._delta_links.get(drive_id, start_url)
        while True:
            data = await self._json(http, next_url)
            values = data.get("value", [])
            if not isinstance(values, list):
                raise ConnectorError("Microsoft Graph returned an invalid delta page")
            for item in values:
                if not isinstance(item, dict):
                    raise ConnectorError("Microsoft Graph returned an invalid delta item")
                item_id = item.get("id")
                if not isinstance(item_id, str) or not item_id:
                    raise ConnectorError("Microsoft Graph returned a delta item without an ID")
                external_id = f"{drive_id}:{item_id}"
                if "deleted" in item:
                    yield Deleted(external_id)
                    continue
                if not isinstance(item.get("file"), dict):
                    if "folder" not in item:
                        yield Skipped(external_id, "Unsupported SharePoint item")
                    continue
                size = item.get("size")
                if size is not None and (
                    not isinstance(size, int) or isinstance(size, bool) or size < 0
                ):
                    raise ConnectorError("Microsoft Graph returned an invalid file size")
                file_info = item["file"]
                mime_type = file_info.get("mimeType")
                if mime_type is not None and not isinstance(mime_type, str):
                    raise ConnectorError("Microsoft Graph returned an invalid file type")
                yield ItemRef(
                    external_id=external_id,
                    path=_item_path(site_name, drive_name, item),
                    mime_type=mime_type,
                    size_bytes=size,
                    updated_at=_updated_at(item.get("lastModifiedDateTime")),
                    extra={
                        "drive_id": drive_id,
                        "item_id": item_id,
                        "name": item["name"],
                        "web_url": item.get("webUrl"),
                    },
                )
            next_link = data.get("@odata.nextLink")
            if next_link is not None:
                next_url = _graph_link(next_link)
                continue
            delta_link = data.get("@odata.deltaLink")
            self._delta_links[drive_id] = _graph_link(delta_link)
            return

    async def test(self) -> TestResult:
        """Check Graph authentication and access to every configured site."""
        try:
            async with await self._http() as http:
                await self._targets(http)
        except ConnectorError as error:
            return TestResult(ok=False, message=f"Microsoft Graph connection failed: {error}")
        return TestResult(ok=True, message="Connected to Microsoft Graph.")

    async def list_changes(
        self, cursor: dict[str, Any] | None
    ) -> AsyncIterator[ItemRef | Deleted | Skipped]:
        """Yield changed files from each configured site's selected drives."""
        self._load_cursor(cursor)
        async with await self._http() as http:
            targets = await self._targets(http)
            for site_name, drive_id, drive_name in targets:
                async for change in self._drive_changes(http, site_name, drive_id, drive_name):
                    yield change

    async def list_all_ids(self) -> AsyncIterator[str]:
        """List every current file through a full drive delta walk."""
        async for change in self.list_changes(None):
            if isinstance(change, ItemRef):
                yield change.external_id

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        """Download a file through Graph; redirects use pre-authenticated links."""
        drive_id = ref.extra.get("drive_id")
        item_id = ref.extra.get("item_id")
        name = ref.extra.get("name")
        if (
            not isinstance(drive_id, str)
            or not drive_id
            or not isinstance(item_id, str)
            or not item_id
            or not isinstance(name, str)
            or not name
        ):
            raise ConnectorError("SharePoint item reference is incomplete")
        async with await self._http() as http:
            response = await http.get(
                f"/drives/{quote(drive_id, safe='')}/items/{quote(item_id, safe='')}/content",
                follow_redirects=True,
            )
        web_url = ref.extra.get("web_url")
        return FetchedItem(
            external_id=ref.external_id,
            title=name,
            content=response.content,
            mime_type=ref.mime_type or "application/octet-stream",
            url=web_url if isinstance(web_url, str) else None,
            path=ref.path,
            updated_at=ref.updated_at,
        )

    def new_cursor(self) -> dict[str, Any]:
        """Return the last completed Graph delta link for each drive."""
        return {"drives": self._delta_links.copy()}


@register_connector("onedrive")
class OneDriveConnector(SharePointConnector):
    """Read configured OneDrive personal sites through the same Graph delta API."""

    type = "onedrive"
    display_name = "OneDrive"
