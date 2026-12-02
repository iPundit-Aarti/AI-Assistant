"""Re-embed all indexed chunks without replacing the active vectors until completion."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import asyncpg

from lumen.config import Settings
from lumen.errors import LumenError
from lumen.jobs.registry import JobContext, job
from lumen.plugins.registry import check_plugin_settings, load_plugins, start_embedder
from lumen.plugins.types import Chunk, embedding_text
from lumen.runtime_settings import PORTAL_SETTINGS_KEY, load_runtime_settings

BATCH_SIZE = 64
LOCK_KEY = "lumen:reembed"


@job("reembed_all", concurrency=1)
async def reembed_all(payload: dict[str, Any], ctx: JobContext) -> None:
    """Fill staging vectors in batches, then swap vectors and settings in one transaction."""
    async with ctx.db.acquire() as conn:
        await conn.execute("SELECT pg_advisory_lock(hashtext($1))", LOCK_KEY)
        try:
            await _reembed(conn, payload, ctx)
        finally:
            await conn.execute("SELECT pg_advisory_unlock(hashtext($1))", LOCK_KEY)


async def _reembed(conn: asyncpg.Connection, payload: dict[str, Any], ctx: JobContext) -> None:
    settings = await load_runtime_settings(conn, ctx.settings)
    candidate = _with_pending_embedding(settings, payload)
    load_plugins()
    check_plugin_settings(candidate)
    embedder = await asyncio.to_thread(start_embedder, candidate)
    total = await conn.fetchval("SELECT count(*) FROM chunks WHERE embedding IS NOT NULL")
    await conn.execute("UPDATE chunks SET embedding_next = NULL")
    processed = 0
    await _save_progress(conn, ctx.job.id, payload, processed, total)
    last_id = None

    while True:
        rows = await conn.fetch(
            """
            SELECT c.id, c.position, c.heading, c.page, c.text, c.token_count, d.title
            FROM chunks c JOIN documents d ON d.id = c.document_id
            WHERE c.embedding IS NOT NULL AND ($1::uuid IS NULL OR c.id > $1)
            ORDER BY c.id
            LIMIT $2
            """,
            last_id,
            BATCH_SIZE,
        )
        if not rows:
            break
        texts = [
            embedding_text(
                row["title"],
                Chunk(
                    position=row["position"],
                    heading=row["heading"],
                    page=row["page"],
                    text=row["text"],
                    token_count=row["token_count"],
                ),
            )
            for row in rows
        ]
        vectors = await asyncio.to_thread(embedder.embed_documents, texts)
        if len(vectors) != len(rows):
            raise LumenError("the embedding model returned an unexpected number of vectors")
        await conn.executemany(
            "UPDATE chunks SET embedding_next = $2::halfvec WHERE id = $1",
            [(row["id"], _vector_text(vector)) for row, vector in zip(rows, vectors, strict=True)],
        )
        processed += len(rows)
        last_id = rows[-1]["id"]
        await _save_progress(conn, ctx.job.id, payload, processed, total)

    async with conn.transaction():
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtext($1))", PORTAL_SETTINGS_KEY
        )
        saved = await _read_saved_settings(conn)
        pending = saved.get("pending_embedding")
        expected = {
            key: payload[key] for key in ("embedder", "embedding_model", "query_instruction")
        }
        if pending != expected:
            raise LumenError("the pending embedding settings changed; re-embedding was stopped")
        await conn.execute(
            "UPDATE chunks SET embedding = embedding_next, embedding_next = NULL "
            "WHERE embedding_next IS NOT NULL"
        )
        search = saved.setdefault("search", {})
        search.update(expected)
        saved["pending_embedding"] = None
        await conn.execute(
            """
            INSERT INTO settings (key, value) VALUES ($1, $2::jsonb)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
            """,
            PORTAL_SETTINGS_KEY,
            json.dumps(saved),
        )
        await _save_progress(conn, ctx.job.id, payload, total, total)


def _with_pending_embedding(settings: Settings, payload: dict[str, Any]) -> Settings:
    data = settings.model_dump(mode="python")
    data["search"].update(
        {
            "embedder": payload["embedder"],
            "embedding_model": payload["embedding_model"],
            "query_instruction": payload["query_instruction"],
        }
    )
    candidate = Settings.model_validate(data)
    candidate._provider_api_key = settings._provider_api_key
    return candidate


async def _read_saved_settings(conn: asyncpg.Connection) -> dict[str, Any]:
    value = await conn.fetchval("SELECT value FROM settings WHERE key = $1", PORTAL_SETTINGS_KEY)
    if isinstance(value, str):
        decoded: Any = json.loads(value)
    else:
        decoded = value
    return decoded if isinstance(decoded, dict) else {}


async def _save_progress(
    conn: asyncpg.Connection,
    job_id: int,
    payload: dict[str, Any],
    processed: int,
    total: int,
) -> None:
    updated = {**payload, "processed": processed, "total": total}
    await conn.execute(
        "UPDATE jobs SET payload = $2::jsonb WHERE id = $1", job_id, json.dumps(updated)
    )


def _vector_text(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.6g}" for value in vector) + "]"
