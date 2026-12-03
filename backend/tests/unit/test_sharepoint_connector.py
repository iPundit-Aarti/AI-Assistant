"""Recorded-response tests for SharePoint and OneDrive content sync (task 3.6)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from lumen.config import Settings
from lumen.connectors.base import ConnectorContext, Deleted, FetchedItem, ItemRef
from lumen.connectors.sharepoint import OneDriveConnector, SharePointConnector
from lumen.plugins import registry
from lumen.plugins.registry import CONNECTORS

GRAPH = "https://graph.microsoft.com/v1.0"
SITE_URL = "https://contoso.sharepoint.com/sites/Engineering"
SITE_LOOKUP = f"{GRAPH}/sites/contoso.sharepoint.com:/sites/Engineering"
SITE_DRIVES = f"{GRAPH}/sites/site-1/drives"
DELTA_START = f"{GRAPH}/drives/drive-1/root/delta"
DELTA_PAGE = f"{GRAPH}/drives/drive-1/root/delta?token=page-2"
DELTA_LINK = f"{GRAPH}/drives/drive-1/root/delta?token=cursor-1"
DELTA_NEXT = f"{GRAPH}/drives/drive-1/root/delta?token=cursor-2"


class FakeMsalApp:
    """Return a recorded access token without contacting Entra ID."""

    instances: list[FakeMsalApp] = []

    def __init__(self, client_id: str, **kwargs: Any) -> None:
        self.client_id = client_id
        self.kwargs = kwargs
        self.scopes: list[str] | None = None
        self.instances.append(self)

    def acquire_token_for_client(self, scopes: list[str]) -> dict[str, str]:
        self.scopes = scopes
        return {"access_token": "recorded-graph-token"}


def patch_msal(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeMsalApp.instances.clear()
    monkeypatch.setattr("lumen.connectors.sharepoint.ConfidentialClientApplication", FakeMsalApp)


def connector() -> SharePointConnector:
    settings = SharePointConnector.Settings(
        tenant_id="tenant-id",
        client_id="client-id",
        sites=[SITE_URL],
        libraries=["Shared Documents"],
    )
    secrets = SharePointConnector.Secrets(client_secret="app-secret")  # noqa: S106
    return SharePointConnector(settings, secrets, ConnectorContext(Settings()))


def file_item(
    item_id: str,
    name: str,
    *,
    folder: str,
    updated: str = "2026-12-03T08:00:00Z",
) -> dict[str, Any]:
    return {
        "id": item_id,
        "name": name,
        "size": 128,
        "webUrl": f"{SITE_URL}/{folder}/{name}",
        "lastModifiedDateTime": updated,
        "parentReference": {"path": f"/drives/drive-1/root:/{folder}", "driveId": "drive-1"},
        "file": {"mimeType": "text/plain"},
    }


def mock_site_and_drive() -> None:
    respx.get(SITE_LOOKUP).mock(
        return_value=httpx.Response(
            200,
            json={"id": "site-1", "name": "Engineering", "webUrl": SITE_URL},
        )
    )
    respx.get(SITE_DRIVES).mock(
        return_value=httpx.Response(
            200,
            json={"value": [{"id": "drive-1", "name": "Shared Documents"}]},
        )
    )


def test_sharepoint_and_onedrive_are_registered() -> None:
    registry.load_plugins()
    assert {"sharepoint", "onedrive"} <= set(CONNECTORS.names())


def test_settings_support_secret_or_certificate_auth() -> None:
    secret_connector = connector()
    certificate = SharePointConnector.Secrets(
        certificate_private_key="-----BEGIN PRIVATE KEY-----\nkey\n-----END PRIVATE KEY-----",
        certificate_thumbprint="thumbprint",
    )
    assert secret_connector.secrets.client_secret is not None
    assert certificate.certificate_thumbprint == "thumbprint"
    with pytest.raises(ValueError, match="exactly one"):
        SharePointConnector.Secrets(
            client_secret=SecretStr("test"),
            certificate_private_key=SecretStr("test"),
        )
    with pytest.raises(ValueError, match="certificate_thumbprint"):
        SharePointConnector.Secrets(certificate_private_key="key")


def test_certificate_auth_is_passed_to_msal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_msal(monkeypatch)
    certificate = SharePointConnector.Secrets(
        certificate_private_key="private-key",
        certificate_thumbprint="thumbprint",
        certificate_password="passphrase",  # noqa: S106
    )
    graph = SharePointConnector(
        SharePointConnector.Settings(
            tenant_id="tenant-id",
            client_id="client-id",
            sites=[SITE_URL],
        ),
        certificate,
        ConnectorContext(Settings()),
    )

    graph._acquire_token()

    assert FakeMsalApp.instances[0].kwargs["client_credential"] == {
        "private_key": "private-key",
        "thumbprint": "thumbprint",
        "passphrase": "passphrase",
    }


@respx.mock
async def test_delta_sync_yields_added_changed_and_deleted_files_and_reuses_delta_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_msal(monkeypatch)
    graph = connector()
    mock_site_and_drive()
    respx.get(DELTA_PAGE, params={"token": "page-2"}).mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [
                    file_item(
                        "changed",
                        "updated.txt",
                        folder="HR",
                        updated="2026-12-03T09:00:00Z",
                    ),
                    {"id": "deleted", "deleted": {"state": "deleted"}},
                ],
                "@odata.deltaLink": DELTA_LINK,
            },
        )
    )
    respx.get(DELTA_LINK, params={"token": "cursor-1"}).mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [file_item("added", "new.txt", folder="Finance")],
                "@odata.deltaLink": DELTA_NEXT,
            },
        )
    )
    respx.get(DELTA_START, params={}).mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [file_item("added", "new.txt", folder="Finance")],
                "@odata.nextLink": DELTA_PAGE,
            },
        )
    )

    changes = [change async for change in graph.list_changes(None)]

    assert [change.external_id for change in changes] == [
        "drive-1:added",
        "drive-1:changed",
        "drive-1:deleted",
    ]
    assert isinstance(changes[0], ItemRef)
    assert isinstance(changes[1], ItemRef)
    assert isinstance(changes[-1], Deleted)
    assert changes[0].path == "site:Engineering/Shared Documents/Finance/new.txt"
    assert graph.new_cursor() == {"drives": {"drive-1": DELTA_LINK}}
    assert FakeMsalApp.instances[0].scopes == ["https://graph.microsoft.com/.default"]

    next_changes = [change async for change in graph.list_changes(graph.new_cursor())]
    assert [change.external_id for change in next_changes] == ["drive-1:added"]
    assert graph.new_cursor() == {"drives": {"drive-1": DELTA_NEXT}}


@respx.mock
async def test_fetch_downloads_file_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_msal(monkeypatch)
    mock_site_and_drive()
    respx.get(DELTA_START, params={}).mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [file_item("file-1", "policy.txt", folder="Finance")],
                "@odata.deltaLink": DELTA_LINK,
            },
        )
    )
    download = respx.get("https://download.example/policy?sig=recorded").mock(
        return_value=httpx.Response(200, content=b"Policy text")
    )
    content = respx.get(f"{GRAPH}/drives/drive-1/items/file-1/content").mock(
        return_value=httpx.Response(
            302, headers={"Location": "https://download.example/policy?sig=recorded"}
        )
    )
    graph = connector()
    changes = [change async for change in graph.list_changes(None)]
    ref = next(change for change in changes if isinstance(change, ItemRef))

    fetched = await graph.fetch(ref)

    assert isinstance(fetched, FetchedItem)
    assert fetched.content == b"Policy text"
    assert fetched.path == "site:Engineering/Shared Documents/Finance/policy.txt"
    assert content.calls.last.request.headers["Authorization"] == ("Bearer recorded-graph-token")
    assert "Authorization" not in download.calls.last.request.headers


@respx.mock
async def test_onedrive_connector_uses_configured_personal_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_msal(monkeypatch)
    personal_site = "https://contoso-my.sharepoint.com/personal/alex_contoso_com"
    lookup = f"{GRAPH}/sites/contoso-my.sharepoint.com:/personal/alex_contoso_com"
    drive_list = f"{GRAPH}/sites/personal-site/drives"
    respx.get(lookup).mock(
        return_value=httpx.Response(
            200,
            json={"id": "personal-site", "name": "Alex OneDrive", "webUrl": personal_site},
        )
    )
    respx.get(drive_list).mock(
        return_value=httpx.Response(
            200,
            json={"value": [{"id": "personal-drive", "name": "Documents"}]},
        )
    )
    respx.get(f"{GRAPH}/drives/personal-drive/root/delta", params={}).mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [
                    {
                        **file_item("personal-file", "notes.txt", folder=""),
                        "parentReference": {
                            "path": "/drives/personal-drive/root:",
                            "driveId": "personal-drive",
                        },
                    }
                ],
                "@odata.deltaLink": f"{GRAPH}/drives/personal-drive/root/delta?token=personal",
            },
        )
    )
    settings = SharePointConnector.Settings(
        tenant_id="tenant-id",
        client_id="client-id",
        sites=[personal_site],
    )
    onedrive = OneDriveConnector(
        settings,
        SharePointConnector.Secrets(client_secret="app-secret"),  # noqa: S106
        ConnectorContext(Settings()),
    )

    refs = [ref async for ref in onedrive.list_changes(None)]

    assert refs[0].path == "site:Alex OneDrive/Documents/notes.txt"
