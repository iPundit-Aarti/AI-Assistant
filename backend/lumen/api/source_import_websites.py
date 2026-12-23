"""Website sources from the chat (pilot part B, 2026-12-23).

A website added in the chat is an ordinary `connectors` row of type `website`, made through
the same functions as the portal's Sources page, so validation, access, audit and delete
behave the same. Live: settings only (pages are read when someone asks, part C2). Indexed:
synced now and daily. Nothing from a page is stored here.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from urllib.parse import urlsplit

import asyncpg
from fastapi import Request

from lumen.api.admin_sources import (
    InvalidSettings,
    SourceIn,
    SourceUpdate,
    check_type_and_settings,
    create_source,
    delete_preview,
    delete_source,
    update_source,
)
from lumen.api.deps import SignedIn
from lumen.errors import LumenError
from lumen.ingest.sync import queue_sync

WebsiteMode = Literal["indexed", "live"]
DAILY = "0 3 * * *"  # Indexed websites sync every night; changeable in the portal.
MODE_LABELS = {"indexed": "Indexed", "live": "Live"}


class InvalidWebsite(LumenError):
    code = "source_import_invalid"
    status = 400


def clean_url(url: str) -> str:
    """The website's start address as the connector stores it (https:// added to bare
    names), or InvalidWebsite with the connector's plain message."""
    try:
        config = check_type_and_settings("website", {"start_urls": [url.strip()]}, {})
    except InvalidSettings as error:
        raise InvalidWebsite(str(error).split(". ", 1)[-1]) from None
    return str(config["start_urls"][0])


async def _free_name(conn: asyncpg.Connection, url: str) -> str:
    host = urlsplit(url).hostname or url
    name, number = host, 2
    while await conn.fetchval("SELECT 1 FROM connectors WHERE name = $1", name):
        name, number = f"{host} ({number})", number + 1
    return name


async def create_website(
    conn: asyncpg.Connection,
    request: Request,
    admin: SignedIn,
    url: str,
    mode: WebsiteMode,
    principals: list[str],
) -> dict[str, Any]:
    """Save the website source; an Indexed one is queued for its first sync at once."""
    body = SourceIn(
        type="website",
        name=await _free_name(conn, url),
        config={"start_urls": [url], "mode": mode},
        default_access=principals,
        schedule=DAILY if mode == "indexed" else None,
    )
    source = await create_source(body, request, admin, conn)
    queued = await queue_sync(conn, source.id) if mode == "indexed" else False
    return {
        "source_id": str(source.id),
        "source_created": True,
        "queued": int(queued),
        "name": source.name,
    }


async def website_row(conn: asyncpg.Connection, source_id: uuid.UUID) -> asyncpg.Record | None:
    """One website source, or None."""
    return await conn.fetchrow(
        "SELECT id, name, config, default_access, schedule FROM connectors "
        "WHERE id = $1 AND type = 'website'",
        source_id,
    )


def config_of(row: asyncpg.Record) -> dict[str, Any]:
    """The stored settings as a dict."""
    config = row["config"]
    return dict(json.loads(config) if isinstance(config, str) else config or {})


def mode_of(row: asyncpg.Record) -> WebsiteMode:
    """Live or Indexed (sources saved before the Mode field are Indexed)."""
    return "live" if config_of(row).get("mode") == "live" else "indexed"


async def website_items(
    conn: asyncpg.Connection,
    readable: Callable[[list[str]], Awaitable[str]],
) -> list[dict[str, Any]]:
    """One list item per website source (its pages are not listed one by one)."""
    rows = await conn.fetch(
        "SELECT c.id, c.name, c.config, c.default_access, c.enabled, "
        "(SELECT count(*) FROM documents d WHERE d.connector_id = c.id "
        " AND d.status <> 'deleted') AS pages "
        "FROM connectors c WHERE c.type = 'website' ORDER BY lower(c.name), c.id"
    )
    return [
        {
            "id": str(row["id"]),
            "name": row["name"],
            "kind": "website",
            "mode": mode_of(row),
            "mode_label": MODE_LABELS[mode_of(row)],
            "url": (config_of(row).get("start_urls") or [None])[0],
            "pages": row["pages"],
            "source_name": "Website",
            "folder_name": None,
            "audience_label": await readable(list(row["default_access"])),
            "status": "active" if row["enabled"] else "paused",
            "size_bytes": None,
            "downloadable": False,
            "download_reason": "website",
            "connector_type": "website",
        }
        for row in rows
    ]


async def update_website(
    conn: asyncpg.Connection,
    request: Request,
    admin: SignedIn,
    source_id: uuid.UUID,
    url: str,
    mode: WebsiteMode,
) -> dict[str, Any]:
    """Change the address or switch Live/Indexed. To Live: stored pages are removed and the
    schedule dropped (as on the portal). Indexed: daily schedule kept or added, sync queued."""
    row = await website_row(conn, source_id)
    if row is None:
        raise InvalidWebsite("The selected website no longer exists.")
    config = {**config_of(row), "start_urls": [url], "mode": mode}
    if config_of(row).get("start_urls") != [url]:
        config.pop("allowed_domains", None)  # a new address: its host is the default again
    changes: dict[str, Any] = {"config": config}
    if mode == "indexed" and row["schedule"] is None:
        changes["schedule"] = DAILY
    await update_source(source_id, SourceUpdate(**changes), request, admin, conn)
    queued = await queue_sync(conn, source_id) if mode == "indexed" else False
    return {"source_id": str(source_id), "queued": int(queued), "mode": mode, "url": url}


async def delete_websites(
    conn: asyncpg.Connection, admin: SignedIn, source_ids: list[uuid.UUID]
) -> tuple[int, int]:
    """Delete website sources with their stored pages. Returns (websites, pages)."""
    pages = 0
    for source_id in source_ids:
        preview = await delete_preview(source_id, admin, conn)
        await delete_source(source_id, admin, conn, documents=preview.documents)
        pages += preview.documents
    return len(source_ids), pages
