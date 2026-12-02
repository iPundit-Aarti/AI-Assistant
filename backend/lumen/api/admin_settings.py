"""Administrator settings for search and ingestion (task 2.7)."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from lumen import audit
from lumen.api.deps import Conflict, SignedIn, admin_connection, require_admin, settings_of
from lumen.config import IngestSettings, SearchSettings, Settings
from lumen.crypto.box import load_box
from lumen.errors import LumenError
from lumen.jobs import queue
from lumen.plugins.registry import (
    CHUNKERS,
    EMBEDDERS,
    PII_SCREENERS,
    RERANKERS,
    check_plugin_settings,
    load_plugins,
    make_reranker,
    start_embedder,
)
from lumen.runtime_settings import (
    PORTAL_CREDENTIALS_KEY,
    PORTAL_SETTINGS_KEY,
    load_runtime_settings,
    read_portal_settings,
)

router = APIRouter(prefix="/api/admin/settings/search-ingest", tags=["admin: settings"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]
EMBEDDING_FIELDS = ("embedder", "embedding_model", "query_instruction")
REEMBED_KIND = "reembed_all"


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    search: SearchSettings
    ingest: IngestSettings
    provider_api_key: str | None = None


class EmbedderTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    embedder: str
    embedding_model: str


class RerankerTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reranker: str
    reranker_model: str


class PendingEmbedding(BaseModel):
    embedder: str
    embedding_model: str
    query_instruction: str


class ReembedStatus(BaseModel):
    job_id: int
    status: Literal["queued", "running", "done", "failed"]
    processed: int = 0
    total: int = 0
    error: str | None = None


class SettingsOut(BaseModel):
    search: SearchSettings
    ingest: IngestSettings
    plugins: dict[str, list[str]]
    has_provider_api_key: bool
    pending_embedding: PendingEmbedding | None
    reembed: ReembedStatus | None


class ModelTestOut(BaseModel):
    elapsed_ms: int
    output_size: int


class ReembedQueued(BaseModel):
    job_id: int
    status: Literal["queued"]


class ModelTestFailed(LumenError):
    code = "model_test_failed"


def _settings_with_search(base: Settings, updates: dict[str, Any]) -> Settings:
    """Return validated settings with a proposed search configuration."""
    data = base.model_dump(mode="python")
    data["search"].update(updates)
    candidate = Settings.model_validate(data)
    candidate._provider_api_key = base._provider_api_key
    return candidate


async def _has_provider_api_key(conn: asyncpg.Connection) -> bool:
    return (
        await conn.fetchval(
            "SELECT value ? 'api_key' FROM settings WHERE key = $1", PORTAL_CREDENTIALS_KEY
        )
    ) is True


async def _active_reembed(conn: asyncpg.Connection) -> bool:
    return (
        await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM jobs WHERE kind = $1 "
            "AND status IN ('queued', 'running'))",
            REEMBED_KIND,
        )
    ) is True


async def _latest_reembed(conn: asyncpg.Connection) -> ReembedStatus | None:
    row = await conn.fetchrow(
        "SELECT id, status, payload, last_error FROM jobs WHERE kind = $1 "
        "ORDER BY id DESC LIMIT 1",
        REEMBED_KIND,
    )
    if row is None:
        return None
    payload = json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]
    return ReembedStatus(
        job_id=row["id"],
        status=row["status"],
        processed=payload.get("processed", 0),
        total=payload.get("total", 0),
        error=row["last_error"],
    )


async def _out(conn: asyncpg.Connection, base: Settings) -> SettingsOut:
    load_plugins()
    settings = await load_runtime_settings(conn, base)
    saved = await read_portal_settings(conn)
    pending = saved.get("pending_embedding")
    return SettingsOut(
        search=settings.search,
        ingest=settings.ingest,
        plugins={
            "embedders": EMBEDDERS.names(),
            "rerankers": RERANKERS.names(),
            "chunkers": CHUNKERS.names(),
            "pii_screeners": PII_SCREENERS.names(),
        },
        has_provider_api_key=await _has_provider_api_key(conn),
        pending_embedding=PendingEmbedding.model_validate(pending) if pending else None,
        reembed=await _latest_reembed(conn),
    )


@router.get("")
async def get_settings(_: Admin, conn: Conn, request: Request) -> SettingsOut:
    """Current effective settings and the latest re-embedding progress."""
    return await _out(conn, settings_of(request))


@router.put("")
async def update_settings(
    body: SettingsIn, admin: Admin, conn: Conn, request: Request
) -> SettingsOut:
    """Save portal settings; embedding changes remain pending until re-embedding completes."""
    base = settings_of(request)
    candidate = Settings.model_validate(
        {
            **base.model_dump(mode="python"),
            "search": body.search.model_dump(mode="python"),
            "ingest": body.ingest.model_dump(mode="python"),
        }
    )
    load_plugins()
    check_plugin_settings(candidate)

    async with conn.transaction():
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtext($1))", PORTAL_SETTINGS_KEY
        )
        current = await load_runtime_settings(conn, base)
        active_search = body.search.model_dump(mode="json")
        active_values = current.search.model_dump(mode="json")
        pending = {
            key: active_search[key]
            for key in EMBEDDING_FIELDS
            if active_search[key] != active_values[key]
        }
        for key in EMBEDDING_FIELDS:
            active_search[key] = active_values[key]

        saved = await read_portal_settings(conn)
        old_pending = saved.get("pending_embedding")
        if await _active_reembed(conn) and pending != (old_pending or {}):
            raise Conflict("Embedding settings cannot change while re-embedding is running.")

        saved["search"] = active_search
        saved["ingest"] = body.ingest.model_dump(mode="json")
        saved["pending_embedding"] = pending or None
        changed_fields = [
            f"search.{field}"
            for field in SearchSettings.model_fields
            if getattr(current.search, field) != getattr(body.search, field)
        ]
        changed_fields.extend(
            f"ingest.{field}"
            for field in IngestSettings.model_fields
            if getattr(current.ingest, field) != getattr(body.ingest, field)
        )

        credential_value: str | None = None
        clear_credentials = False
        if "provider_api_key" in body.model_fields_set:
            changed_fields.append("hosted_credentials")
            if body.provider_api_key:
                box = await load_box(conn, base)
                credential_value = base64.b64encode(
                    box.encrypt("secrets", body.provider_api_key.encode("utf-8"))
                ).decode("ascii")
            else:
                clear_credentials = True

        await conn.execute(
            """
            INSERT INTO settings (key, value, updated_by) VALUES ($1, $2::jsonb, $3)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
                updated_by = EXCLUDED.updated_by, updated_at = now()
            """,
            PORTAL_SETTINGS_KEY,
            json.dumps(saved),
            admin.id,
        )
        if credential_value is not None:
            await conn.execute(
                """
                INSERT INTO settings (key, value, updated_by) VALUES ($1, $2::jsonb, $3)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
                    updated_by = EXCLUDED.updated_by, updated_at = now()
                """,
                PORTAL_CREDENTIALS_KEY,
                json.dumps({"api_key": credential_value}),
                admin.id,
            )
        elif clear_credentials:
            await conn.execute("DELETE FROM settings WHERE key = $1", PORTAL_CREDENTIALS_KEY)
        await audit.write(
            conn,
            admin.id,
            "settings.update",
            target="settings:search-ingest",
            details={"fields": sorted(changed_fields)},
        )
    return await _out(conn, base)


@router.post("/test-embedder")
async def test_embedder(
    body: EmbedderTestIn, _: Admin, conn: Conn, request: Request
) -> ModelTestOut:
    """Run one sample through the selected embedder without saving the settings."""
    settings = await load_runtime_settings(conn, settings_of(request))
    candidate = _settings_with_search(
        settings, {"embedder": body.embedder, "embedding_model": body.embedding_model}
    )
    load_plugins()
    check_plugin_settings(candidate)
    started = time.perf_counter()
    try:
        embedder = await asyncio.to_thread(start_embedder, candidate)
        vectors = await asyncio.to_thread(embedder.embed_documents, ["Lumen model test"])
    except Exception as error:
        raise ModelTestFailed(
            f"The embedder test failed ({type(error).__name__}). "
            "Check the model and provider settings."
        ) from None
    if not vectors:
        raise ModelTestFailed("The embedder returned no vector for the test text.")
    return ModelTestOut(
        elapsed_ms=round((time.perf_counter() - started) * 1000),
        output_size=len(vectors[0]),
    )


@router.post("/test-reranker")
async def test_reranker(
    body: RerankerTestIn, _: Admin, conn: Conn, request: Request
) -> ModelTestOut:
    """Run two sample passages through the selected reranker without saving settings."""
    settings = await load_runtime_settings(conn, settings_of(request))
    candidate = _settings_with_search(
        settings, {"reranker": body.reranker, "reranker_model": body.reranker_model}
    )
    load_plugins()
    check_plugin_settings(candidate)
    started = time.perf_counter()
    try:
        reranker = make_reranker(candidate)
        scores = await asyncio.to_thread(
            reranker.rerank,
            "What is Lumen?",
            ["Lumen is a knowledge assistant.", "This passage is unrelated."],
        )
    except Exception as error:
        raise ModelTestFailed(
            f"The reranker test failed ({type(error).__name__}). "
            "Check the model and provider settings."
        ) from None
    return ModelTestOut(
        elapsed_ms=round((time.perf_counter() - started) * 1000),
        output_size=len(scores),
    )


@router.post("/re-embed", status_code=202)
async def start_reembed(admin: Admin, conn: Conn) -> ReembedQueued:
    """Queue a full re-embedding; the current model remains active until it finishes."""
    async with conn.transaction():
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtext($1))", PORTAL_SETTINGS_KEY
        )
        saved = await read_portal_settings(conn)
        pending = saved.get("pending_embedding")
        if not pending:
            raise Conflict("Choose and save a different embedding model first.")
        job_id = await queue.enqueue(
            conn,
            REEMBED_KIND,
            {
                "embedder": pending["embedder"],
                "embedding_model": pending["embedding_model"],
                "query_instruction": pending["query_instruction"],
                "processed": 0,
                "total": 0,
            },
            priority=10,
            unique_key=REEMBED_KIND,
        )
        if job_id is None:
            raise Conflict("Re-embedding is already queued or running.")
        await audit.write(
            conn,
            admin.id,
            "settings.reembed",
            target="settings:search-ingest",
            details={
                "embedder": pending["embedder"],
                "embedding_model": pending["embedding_model"],
            },
        )
    return ReembedQueued(job_id=job_id, status="queued")
