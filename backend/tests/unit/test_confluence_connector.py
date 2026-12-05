"""Recorded-response tests for the Confluence content connector (task 3.4)."""

from __future__ import annotations

import httpx
import pytest
import respx
from pydantic import SecretStr

from lumen.config import Settings
from lumen.connectors.base import ConnectorContext, FetchedItem, ItemRef
from lumen.connectors.confluence import ConfluenceConnector
from lumen.plugins import registry
from lumen.plugins.registry import CONNECTORS

BASE = "https://wiki.example.com"


def connector() -> ConfluenceConnector:
    settings = ConfluenceConnector.Settings(
        base_url=BASE,
        deployment="cloud",
        spaces=["FIN", "HR"],
        include_attachments=True,
        excluded_labels=["internal-only"],
        allow_private_network=True,
    )
    secrets = ConfluenceConnector.Secrets(
        username="test-user",
        token=SecretStr("secret"),  # noqa: S106
    )
    return ConfluenceConnector(settings, secrets, ConnectorContext(Settings()))


def search_response(
    *pages: dict[str, object],
    next_url: str | None = None,
) -> dict[str, object]:
    return {
        "results": list(pages),
        "_links": {"next": next_url} if next_url else {},
        "size": len(pages),
        "start": 0,
        "limit": 25,
    }


def page(
    page_id: str,
    title: str,
    *,
    modified: str = "2026-12-02T10:00:00.000Z",
    labels: tuple[str, ...] = (),
) -> dict[str, object]:
    return {
        "id": page_id,
        "type": "page",
        "title": title,
        "status": "current",
        "_expandable": {},
        "space": {"key": "FIN"},
        "ancestors": [
            {"id": "p1", "title": "Finance"},
            {"id": "p2", "title": "Policies"},
        ],
        "body": {
            "storage": {
                "value": f"<p>{title}</p>",
                "representation": "storage",
            }
        },
        "version": {"when": modified},
        "metadata": {"labels": {"results": [{"name": label} for label in labels]}},
        "_links": {"webui": f"/pages/viewpage.action?pageId={page_id}"},
    }


def test_confluence_is_registered() -> None:
    registry.load_plugins()
    assert "confluence" in CONNECTORS.names()


def test_settings_validate_cloud_and_datacenter() -> None:
    cloud = ConfluenceConnector.Settings(
        base_url=BASE,
        deployment="cloud",
    )
    dc = ConfluenceConnector.Settings(
        base_url=BASE,
        deployment="datacenter",
    )

    assert cloud.spaces == []
    assert dc.include_attachments is True

    with pytest.raises(ValueError, match="extra"):
        ConfluenceConnector.Settings.model_validate(
            {
                "base_url": BASE,
                "deployment": "cloud",
                "surprise": True,
            }
        )


@respx.mock
async def test_test_connection_checks_the_confluence_api() -> None:
    route = respx.get(f"{BASE}/rest/api/content").mock(
        return_value=httpx.Response(
            200,
            json={"results": [], "size": 0},
        )
    )

    result = await connector().test()

    assert result.ok
    assert route.call_count == 1
    assert route.calls.last.request.headers["Authorization"].startswith("Basic ")


@respx.mock
async def test_datacenter_uses_bearer_auth() -> None:
    settings = ConfluenceConnector.Settings(
        base_url=BASE,
        deployment="datacenter",
        allow_private_network=True,
    )

    confluence = ConfluenceConnector(
        settings,
        ConfluenceConnector.Secrets(
            token=SecretStr("secret"),  # noqa: S106
        ),
        ConnectorContext(Settings()),
    )

    route = respx.get(f"{BASE}/rest/api/content").mock(
        return_value=httpx.Response(
            200,
            json={"results": [], "size": 0},
        )
    )

    await confluence.test()

    assert route.calls.last.request.headers["Authorization"] == "Bearer secret"


@respx.mock
async def test_full_sync_lists_three_level_pages_and_attachments() -> None:
    confluence = connector()

    respx.get(f"{BASE}/rest/api/content/search").mock(
        return_value=httpx.Response(
            200,
            json=search_response(
                page("1", "Root"),
                page("2", "Child"),
                page("3", "Grandchild"),
                page("4", "Excluded", labels=("internal-only",)),
            ),
        )
    )

    respx.get(f"{BASE}/rest/api/content/1/child/attachment").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "att-1",
                        "title": "plan.pdf",
                        "metadata": {"mediaType": "application/pdf"},
                        "_links": {"download": "/download/attachments/1/plan.pdf"},
                    }
                ],
                "_links": {},
            },
        )
    )

    respx.get(url__regex=r"https://wiki\.example\.com/rest/api/content/[23]/child/attachment").mock(
        return_value=httpx.Response(
            200,
            json={"results": [], "_links": {}},
        )
    )

    refs = [item async for item in confluence.list_changes(None)]

    pages = [
        item for item in refs if isinstance(item, ItemRef) and item.extra.get("kind") == "page"
    ]

    attachments = [
        item
        for item in refs
        if isinstance(item, ItemRef) and item.extra.get("kind") == "attachment"
    ]

    assert [item.external_id for item in pages] == ["1", "2", "3"]

    assert [item.path for item in pages] == [
        "space:FIN/Finance/Policies/Root",
        "space:FIN/Finance/Policies/Child",
        "space:FIN/Finance/Policies/Grandchild",
    ]

    assert [item.external_id for item in attachments] == ["att-1"]
    assert attachments[0].extra["parent_id"] == "1"


@respx.mock
async def test_incremental_sync_fetches_only_updated_page() -> None:
    confluence = connector()

    route = respx.get(f"{BASE}/rest/api/content/search").mock(
        return_value=httpx.Response(
            200,
            json=search_response(page("2", "Updated")),
        )
    )

    respx.get(f"{BASE}/rest/api/content/2/child/attachment").mock(
        return_value=httpx.Response(
            200,
            json={"results": [], "_links": {}},
        )
    )

    items = [item async for item in confluence.list_changes({"updated_at": "2026-12-02T09:00:00Z"})]

    assert [item.external_id for item in items if isinstance(item, ItemRef)] == ["2"]

    assert route.called

    cql = route.calls.last.request.url.params["cql"]

    assert 'lastModified >= "2026-12-02 09:00"' in cql
    assert 'space in ("FIN","HR")' in cql


@respx.mock
async def test_deleted_pages_are_found_by_listing_all_ids() -> None:
    confluence = connector()

    respx.get(f"{BASE}/rest/api/content/search").mock(
        return_value=httpx.Response(
            200,
            json=search_response(page("1", "Current")),
        )
    )

    ids = [item async for item in confluence.list_all_ids()]

    assert ids == ["1"]


@respx.mock
async def test_fetch_converts_storage_format_and_attaches_page() -> None:
    confluence = connector()

    page_detail = page("1", "Root")

    page_detail["body"] = {
        "storage": {
            "value": (
                "<p>Hello <strong>world</strong></p>"
                "<ac:structured-macro>"
                "<ac:parameter>note</ac:parameter>"
                "</ac:structured-macro>"
            ),
            "representation": "storage",
        }
    }

    respx.get(f"{BASE}/rest/api/content/1").mock(return_value=httpx.Response(200, json=page_detail))

    fetched = await confluence.fetch(
        ItemRef(
            "1",
            path="space:FIN/Finance/Policies/Root",
            mime_type="text/html",
            extra={"kind": "page"},
        )
    )

    assert isinstance(fetched, FetchedItem)
    assert fetched.text is not None
    assert "<strong>world</strong>" in fetched.text
    assert "ac:" not in fetched.text
    assert fetched.path == "space:FIN/Finance/Policies/Root"


@respx.mock
async def test_fetches_attachment_bytes() -> None:
    confluence = connector()

    respx.get(f"{BASE}/download/attachments/1/plan.pdf").mock(
        return_value=httpx.Response(
            200,
            content=b"%PDF-1.4",
        )
    )

    fetched = await confluence.fetch(
        ItemRef(
            "att-1",
            path="space:FIN/Finance/Policies/Root/plan.pdf",
            mime_type="application/pdf",
            extra={
                "kind": "attachment",
                "download": "/download/attachments/1/plan.pdf",
            },
        )
    )

    assert fetched.content == b"%PDF-1.4"
    assert fetched.mime_type == "application/pdf"
