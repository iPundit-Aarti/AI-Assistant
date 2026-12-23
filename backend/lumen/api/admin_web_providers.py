"""Web search providers in the portal (pilot part C1): add, change, delete and test the
search services live answers use, with encrypted keys, an order, a daily limit, today's
use and the circuit breaker state.

Keys are encrypted with the `secrets` data key and never returned: the API only says which
key names are saved. Test queries and results are not stored or logged.
"""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from lumen import audit
from lumen.api.deps import (
    Conflict,
    NotFound,
    SignedIn,
    admin_connection,
    require_admin,
    settings_of,
)
from lumen.crypto.box import Box, load_box
from lumen.errors import LumenError
from lumen.ids import uuid7
from lumen.websearch import service
from lumen.websearch.providers import CONFIG_KEYS, NEEDS_ENDPOINT, NEEDS_KEY
from lumen.websearch.types import ProviderError

router = APIRouter(prefix="/api/admin/web-providers", tags=["admin: web search"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]
SECRET_NAMES = ("api_key",)


class InvalidWebProvider(LumenError):
    code = "invalid_web_provider"
    status = 400


class WebProviderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["searxng", "serper", "jina", "you", "firecrawl", "custom"]
    name: str = Field(min_length=1, max_length=60)
    enabled: bool = True
    priority: int = Field(default=100, ge=0, le=10000)
    daily_limit: int | None = Field(default=None, ge=0, le=10_000_000)
    config: dict[str, Any] = Field(default_factory=dict)
    # Left out on an update: keep the saved key; given: replace (an empty object removes it).
    secrets: dict[str, str] | None = None


class WebProviderOut(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    enabled: bool
    priority: int
    daily_limit: int | None
    config: dict[str, Any]
    secret_names: list[str]  # which keys are saved, never their values
    used_today: int
    breaker: str  # closed, open or trial


class WebProviderTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(default="Lumen test search", min_length=1, max_length=200)


class WebProviderTestHit(BaseModel):
    title: str
    url: str


class WebProviderTestOut(BaseModel):
    ok: bool
    message: str
    results: list[WebProviderTestHit] = Field(default_factory=list)


def _check(body: WebProviderIn, saved_secrets: list[str]) -> str:
    """The cleaned name; InvalidWebProvider for settings a call couldn't use."""
    name = body.name.strip()
    if not name:
        raise InvalidWebProvider("Give the provider a name.")
    unknown = sorted(set(body.config) - set(CONFIG_KEYS))
    if unknown:
        raise InvalidWebProvider("Unknown settings.", {"settings": unknown})
    endpoint = body.config.get("endpoint", "")
    if not isinstance(endpoint, str) or len(endpoint) > 500:
        raise InvalidWebProvider("The address must be a short text.")
    if endpoint and not endpoint.strip().startswith(("http://", "https://")):
        raise InvalidWebProvider("The address must start with http:// or https://.")
    if not isinstance(body.config.get("allow_private_network", False), bool):
        raise InvalidWebProvider("'Allow private network' must be on or off.")
    if body.kind in NEEDS_ENDPOINT and not endpoint.strip():
        raise InvalidWebProvider("This kind of provider needs its address (Endpoint).")
    if body.secrets is not None:
        unknown = sorted(set(body.secrets) - set(SECRET_NAMES))
        if unknown:
            raise InvalidWebProvider("Unknown key names.", {"keys": unknown})
        if any(len(value) > 2000 for value in body.secrets.values()):
            raise InvalidWebProvider("The API key is too long.")
    keys = [k for k, v in body.secrets.items() if v] if body.secrets is not None else saved_secrets
    needs_key = body.kind in NEEDS_KEY or (body.kind == "firecrawl" and not endpoint.strip())
    if needs_key and "api_key" not in keys:
        raise InvalidWebProvider("This provider needs an API key.")
    return name


def _clean_config(config: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    if endpoint := str(config.get("endpoint") or "").strip():
        cleaned["endpoint"] = endpoint
    if config.get("allow_private_network"):
        cleaned["allow_private_network"] = True
    return cleaned


def _seal(box: Box, secrets: dict[str, str]) -> bytes | None:
    kept = {key: value for key, value in secrets.items() if value}
    return box.encrypt("secrets", json.dumps(kept).encode("utf-8")) if kept else None


async def _row(conn: asyncpg.Connection, provider_id: uuid.UUID) -> asyncpg.Record:
    row = await conn.fetchrow("SELECT * FROM web_providers WHERE id = $1", provider_id)
    if row is None:
        raise NotFound("This web search provider doesn't exist.")
    return row


async def _out(conn: asyncpg.Connection, box: Box, row: asyncpg.Record) -> WebProviderOut:
    stored = service.stored_provider(box, row)
    return WebProviderOut(
        id=row["id"],
        kind=row["kind"],
        name=row["name"],
        enabled=row["enabled"],
        priority=row["priority"],
        daily_limit=row["daily_limit"],
        config=stored.config.config,
        secret_names=sorted(stored.config.secrets),
        used_today=await service.used_today(conn, row["id"]),
        breaker=service.BREAKER.state(str(row["id"])),
    )


@router.get("")
async def list_web_providers(_: Admin, conn: Conn, request: Request) -> list[WebProviderOut]:
    """Every provider in the order they are tried; keys never shown."""
    box = await load_box(conn, settings_of(request))
    rows = await conn.fetch("SELECT * FROM web_providers ORDER BY priority, name")
    return [await _out(conn, box, row) for row in rows]


@router.post("", status_code=201)
async def create_web_provider(
    body: WebProviderIn, admin: Admin, conn: Conn, request: Request
) -> WebProviderOut:
    """Add a provider; its key is stored encrypted."""
    name = _check(body, [])
    box = await load_box(conn, settings_of(request))
    provider_id = uuid7()
    async with conn.transaction():
        try:
            await conn.execute(
                "INSERT INTO web_providers (id, kind, name, enabled, priority, daily_limit, "
                "config, secrets_enc) VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8)",
                provider_id,
                body.kind,
                name,
                body.enabled,
                body.priority,
                body.daily_limit,
                json.dumps(_clean_config(body.config)),
                _seal(box, body.secrets or {}),
            )
        except asyncpg.UniqueViolationError:
            raise Conflict("A web search provider with this name already exists.") from None
        await audit.write(
            conn,
            admin.id,
            "web_provider.create",
            target=f"web_provider:{provider_id}",
            details={"kind": body.kind, "name": name, "keys": sorted(body.secrets or {})},
        )
    return await _out(conn, box, await _row(conn, provider_id))


@router.put("/{provider_id}")
async def update_web_provider(
    provider_id: uuid.UUID, body: WebProviderIn, admin: Admin, conn: Conn, request: Request
) -> WebProviderOut:
    """Change a provider; leaving out `secrets` keeps the saved key."""
    box = await load_box(conn, settings_of(request))
    async with conn.transaction():
        current = await _row(conn, provider_id)
        saved = sorted(service.open_secrets(box, current["secrets_enc"]))
        name = _check(body, saved)
        config = _clean_config(body.config)
        old_config = service.stored_provider(box, current).config.config
        changed = [
            field
            for field, old, new in (
                ("kind", current["kind"], body.kind),
                ("name", current["name"], name),
                ("enabled", current["enabled"], body.enabled),
                ("priority", current["priority"], body.priority),
                ("daily_limit", current["daily_limit"], body.daily_limit),
                ("config", old_config, config),
            )
            if old != new
        ]
        sealed = current["secrets_enc"]
        if body.secrets is not None:
            sealed = _seal(box, body.secrets)
            changed.append("keys")
        try:
            await conn.execute(
                "UPDATE web_providers SET kind = $2, name = $3, enabled = $4, priority = $5, "
                "daily_limit = $6, config = $7::jsonb, secrets_enc = $8 WHERE id = $1",
                provider_id,
                body.kind,
                name,
                body.enabled,
                body.priority,
                body.daily_limit,
                json.dumps(config),
                sealed,
            )
        except asyncpg.UniqueViolationError:
            raise Conflict("A web search provider with this name already exists.") from None
        await audit.write(
            conn,
            admin.id,
            "web_provider.update",
            target=f"web_provider:{provider_id}",
            details={"fields": sorted(changed)},
        )
    service.BREAKER.succeeded(str(provider_id))  # changed settings get a fresh start
    return await _out(conn, box, await _row(conn, provider_id))


@router.delete("/{provider_id}", status_code=204)
async def delete_web_provider(provider_id: uuid.UUID, admin: Admin, conn: Conn) -> Response:
    """Delete a provider and its usage counts."""
    async with conn.transaction():
        row = await _row(conn, provider_id)
        await conn.execute("DELETE FROM web_providers WHERE id = $1", provider_id)
        await audit.write(
            conn,
            admin.id,
            "web_provider.delete",
            target=f"web_provider:{provider_id}",
            details={"name": row["name"]},
        )
    service.BREAKER.succeeded(str(provider_id))
    return Response(status_code=204)


@router.post("/{provider_id}/test")
async def test_web_provider(
    provider_id: uuid.UUID, body: WebProviderTestIn, _: Admin, conn: Conn, request: Request
) -> WebProviderTestOut:
    """Run one search with this provider (counted like any call) and show the titles."""
    box = await load_box(conn, settings_of(request))
    provider = service.stored_provider(box, await _row(conn, provider_id))
    try:
        results = await service.search_with(conn, provider, body.query, 5)
    except ProviderError as error:
        return WebProviderTestOut(ok=False, message=str(error))
    return WebProviderTestOut(
        ok=True,
        message=f"{len(results)} results.",
        results=[WebProviderTestHit(title=r.title, url=r.url) for r in results],
    )
