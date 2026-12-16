"""The `process_document` job (DESIGN §8.1): fetch → extract → hash check → screen →
access decision → chunk → embed → save in one transaction.

Extraction, screening and chunking run in the process pool (`steps.py`); embedding runs
in a thread, one batch at a time, so the worker's event loop stays free. Each document
ends `indexed`, `held` or `failed` with a readable error (no file content in it).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import time
import uuid
import weakref
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import asyncpg
import structlog

from lumen.access.decide import decide_access
from lumen.config import Settings
from lumen.crypto.box import Box, CryptoError, load_box
from lumen.errors import LumenError
from lumen.ids import uuid7
from lumen.ingest import steps
from lumen.jobs import pool
from lumen.jobs.pool import ProcessingTimeout
from lumen.jobs.registry import JobContext, job
from lumen.log import redact_personal, redact_text
from lumen.plugins.registry import ExtractionError, start_embedder
from lumen.plugins.types import Chunk, Embedder, Findings, ReviewPreview, embedding_text
from lumen.runtime_settings import load_runtime_settings
from lumen.storage import FileStore, StorageError

log = structlog.get_logger(__name__)

MAX_ROUNDS = 3  # start again this often if the file is replaced while being processed
# Errors that will not go away by trying again: the document fails at once.
PERMANENT = (ExtractionError, StorageError, CryptoError, ProcessingTimeout, MemoryError)
POSITIONS_PER_TYPE = 20  # sample positions kept per entity type (§5.2)
WORK_FOLDER = ".work"  # decrypted copies being read, under storage.files_path
EMBEDDING_STEP = "Creating embeddings"

_embedders: dict[tuple[str, str, int], Embedder] = {}
_embed_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)


@dataclass(frozen=True)
class Loaded:
    """The document as it was when processing started."""

    id: uuid.UUID
    title: str
    mime_type: str
    file_path: str
    content_hash: str | None
    pii_status: str
    pii_policy: str
    decision: dict[str, Any] | None  # a reviewer's decision (pii_findings.decision)


class Step:
    """Remembers which step is running, for readable errors."""

    name = "Starting"


@job("process_document")
async def process_document(payload: dict[str, Any], ctx: JobContext) -> None:
    """Process one document; see the module docstring."""
    document_id = uuid.UUID(payload["document_id"])
    lock_key = f"process_document:{document_id}"
    async with ctx.db.acquire() as conn:
        # Re-embedding holds the exclusive form of this lock while replacing vectors.
        await conn.execute("SELECT pg_advisory_lock_shared(hashtext('lumen:reembed'))")
        try:
            runtime = JobContext(await load_runtime_settings(conn, ctx.settings), ctx.db, ctx.job)
            # One job per document at a time (a follow-up job waits for the running one), so
            # the same file is never extracted and embedded twice at once.
            await conn.execute("SELECT pg_advisory_lock(hashtextextended($1, 0))", lock_key)
            try:
                for _ in range(MAX_ROUNDS):
                    if await _process_once(conn, document_id, runtime) != "changed":
                        return
                raise LumenError("the file kept changing while it was processed")
            finally:
                await conn.execute("SELECT pg_advisory_unlock(hashtextextended($1, 0))", lock_key)
        finally:
            await conn.execute("SELECT pg_advisory_unlock_shared(hashtext('lumen:reembed'))")


def on_worker_start(settings: Settings) -> None:
    """Remove decrypted copies left behind by a worker that was killed while reading a
    file (normally each copy is removed as soon as it has been read)."""
    work = Path(settings.storage.files_path) / WORK_FOLDER
    if not work.is_dir():
        return
    # Older than any read can take: never a copy another worker is still reading.
    cutoff = time.time() - max(3600, 2 * settings.jobs.process_timeout_seconds)
    for entry in work.iterdir():
        if entry.stat().st_mtime < cutoff:
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
            log.info("work_copy_removed")


async def _process_once(conn: asyncpg.Connection, document_id: uuid.UUID, ctx: JobContext) -> str:
    """One pass; returns done, gone (deleted or missing), failed or changed."""
    step = Step()
    try:
        doc = await _start(conn, document_id)
        if doc is None:
            return "gone"
        box = await load_box(conn, ctx.settings)
        store = FileStore(ctx.settings.storage.files_path, box)
        step.name = "Reading the stored file"
        content = await asyncio.to_thread(store.open, doc.file_path)
        step.name = "Extracting text"
        blocks = await _extract(content, doc, ctx.settings)
        text_hash = steps.content_hash(doc.title, blocks)
        if text_hash == doc.content_hash:
            step.name = "Updating access"
            preview = (
                steps.review_preview(steps.full_text(blocks)) if doc.pii_status == "held" else None
            )
            return await _save_unchanged(conn, doc, preview, box)
        step.name = "Checking for personal data"
        decision = applicable_decision(doc.decision, text_hash)
        prepared = await pool.run_in_process(
            steps.prepare,
            blocks,
            doc.title,
            policy_for(doc.pii_policy, decision),
            ctx.settings,
            time_limit=ctx.settings.jobs.process_timeout_seconds,
        )
        step.name = EMBEDDING_STEP
        vectors = await _embed(ctx.settings, doc.title, prepared.chunks)
        step.name = "Saving"
        return await _save(conn, doc, text_hash, prepared, vectors, box, decision)
    except PERMANENT as error:
        reason = str(error)
        if isinstance(error, MemoryError):
            limit = ctx.settings.jobs.process_memory_mb
            reason = f"the file needs more memory than allowed (jobs.process_memory_mb = {limit})"
        await _finish_failed(ctx.db, document_id, f"{step.name} failed: {reason}")
        return "failed"
    except Exception as error:
        message = f"{step.name} failed: {explain(error, step.name)}"
        if ctx.last_attempt:
            await _finish_failed(ctx.db, document_id, f"{message} (gave up)")
        else:
            await _set_status(ctx.db, document_id, "queued", f"{message}; trying again")
        raise


def applicable_decision(decision: dict[str, Any] | None, text_hash: str) -> dict[str, Any] | None:
    """A reviewer's decision counts only for the content it was made on (decided by the
    developer, 2026-12-02): a changed file is screened again."""
    if decision and decision.get("content_hash") == text_hash:
        return decision
    return None


def policy_for(source_policy: str, decision: dict[str, Any] | None) -> str:
    """The screening policy for this run: the source's, or the reviewer's choice (§8.4).
    Approve and Restrict index the text as is; Redact replaces the findings."""
    if decision is None:
        return source_policy
    return "redact" if decision["choice"] == "redact" else "reviewed"


def findings_record(findings: Findings | None, decision: dict[str, Any] | None) -> str | None:
    """`pii_findings`: entity types, counts, sensitive combinations and a sample of
    positions in the extracted text (§5.2; never the values), plus the decision used."""
    if findings is None:
        return json.dumps({"decision": decision}) if decision else None
    positions: list[dict[str, Any]] = []
    per_type: dict[str, int] = {}
    for item in sorted(findings.items, key=lambda f: f.start):
        if per_type.get(item.entity_type, 0) < POSITIONS_PER_TYPE:
            per_type[item.entity_type] = per_type.get(item.entity_type, 0) + 1
            positions.append({"type": item.entity_type, "start": item.start, "end": item.end})
    record: dict[str, Any] = {
        "counts": findings.counts(),
        "sensitive": list(findings.sensitive_combinations),
        "positions": positions,
    }
    if decision:
        record["decision"] = decision
    return json.dumps(record)


def explain(error: Exception, step: str) -> str:
    """A plain reason for an unexpected error, with a fix where there is a known one.
    Never the error's own text for others' exceptions: it could quote the file."""
    if isinstance(error, LumenError):
        return str(error)
    if isinstance(
        error, asyncpg.PostgresConnectionError | asyncpg.InterfaceError | ConnectionError
    ):
        return "the database could not be reached; it is tried again automatically"
    if step == EMBEDDING_STEP and isinstance(error, OSError):
        return (
            "the embedding model could not be loaded (files missing or not downloaded); "
            "run `lumen doctor` to see how to fix it"
        )
    return f"unexpected error ({type(error).__name__})"


async def _start(conn: asyncpg.Connection, document_id: uuid.UUID) -> Loaded | None:
    """Mark the document `processing` and load it; None if it is deleted or missing."""
    row = await conn.fetchrow(
        """
        UPDATE documents d SET status = 'processing', review_preview_enc = NULL
        FROM connectors c
        WHERE d.id = $1 AND c.id = d.connector_id AND d.status NOT IN ('deleted', 'excluded')
          AND d.file_path IS NOT NULL
        RETURNING d.id, d.title, d.mime_type, d.file_path, d.content_hash, d.pii_status,
                  c.pii_policy, d.pii_findings -> 'decision' AS decision
        """,
        document_id,
    )
    if row is None:
        return None
    return Loaded(
        id=row["id"],
        title=row["title"],
        mime_type=row["mime_type"] or "",
        file_path=row["file_path"],
        content_hash=row["content_hash"],
        pii_status=row["pii_status"],
        pii_policy=row["pii_policy"],
        decision=json.loads(row["decision"]) if row["decision"] else None,
    )


async def _extract(content: bytes, doc: Loaded, settings: Settings) -> list[Any]:
    """Blocks of the file. The extractors read files, so the decrypted original is
    written to a private temporary folder next to the files and removed straight after."""
    work = Path(settings.storage.files_path) / WORK_FOLDER
    work.mkdir(mode=0o700, parents=True, exist_ok=True)  # this user only (Unix)
    with tempfile.TemporaryDirectory(dir=work) as folder:
        path = Path(folder) / f"original{PurePosixPath(doc.file_path).suffix}"
        await asyncio.to_thread(path.write_bytes, content)
        return await pool.run_in_process(
            steps.extract,
            str(path),
            doc.mime_type,
            settings,
            time_limit=settings.jobs.process_timeout_seconds,
        )


def _embedder(settings: Settings) -> Embedder:
    """One embedder per worker process (loading a model is slow)."""
    search = settings.search
    if search.embedder == "litellm":
        return start_embedder(settings)
    key = (search.embedder, search.embedding_model, search.embedding_dimensions)
    if key not in _embedders:
        _embedders[key] = start_embedder(settings)
    return _embedders[key]


async def _embed(settings: Settings, title: str, chunks: list[Chunk]) -> list[list[float]]:
    """One vector per chunk, from title + heading + text (§8.5)."""
    if not chunks:
        return []
    texts = [embedding_text(title, chunk) for chunk in chunks]
    loop = asyncio.get_running_loop()
    lock = _embed_locks.setdefault(loop, asyncio.Lock())
    async with lock:  # one document at a time: the model already uses every core
        embedder = await asyncio.to_thread(_embedder, settings)
        return await asyncio.to_thread(embedder.embed_documents, texts)


async def _lock_for_save(conn: asyncpg.Connection, doc: Loaded) -> str | None:
    """Lock the row; None if it may be saved, else why not (gone or changed)."""
    row = await conn.fetchrow(
        "SELECT status, file_path FROM documents WHERE id = $1 FOR UPDATE", doc.id
    )
    if row is None or row["status"] in ("deleted", "excluded"):
        return "gone"
    if row["file_path"] != doc.file_path:
        return "changed"  # a newer copy was uploaded meanwhile: start again
    return None


async def _save_unchanged(
    conn: asyncpg.Connection, doc: Loaded, preview: ReviewPreview | None, box: Box
) -> str:
    """The text is the same as last time: only the access may have changed (§8.1 step 3)."""
    async with conn.transaction():
        if reason := await _lock_for_save(conn, doc):
            return reason
        access = await decide_access(conn, doc.id)
        status = "held" if doc.pii_status == "held" else "indexed"
        await conn.execute(
            "UPDATE documents SET access = $2, status = $3, error = NULL, "
            "review_preview_enc = $4 WHERE id = $1",
            doc.id,
            access,
            status,
            seal_review_preview(box, preview) if status == "held" else None,
        )
        await conn.execute("UPDATE chunks SET access = $2 WHERE document_id = $1", doc.id, access)
    log.info("document_unchanged", document=str(doc.id), status=status)
    return "done"


async def _save(
    conn: asyncpg.Connection,
    doc: Loaded,
    text_hash: str,
    prepared: steps.Prepared,
    vectors: list[list[float]],
    box: Box,
    decision: dict[str, Any] | None = None,
) -> str:
    """Replace the document's chunks in ONE transaction (§8.7): readers see the old
    version or the new one, never a mix."""
    findings = findings_record(prepared.findings, decision)
    held = prepared.pii_status == "held"
    async with conn.transaction():
        if reason := await _lock_for_save(conn, doc):
            return reason
        access = await decide_access(conn, doc.id)
        await conn.execute("DELETE FROM chunks WHERE document_id = $1", doc.id)
        if not held:
            await conn.executemany(
                """
                INSERT INTO chunks (id, document_id, position, heading, page, text,
                                    token_count, access, embedding)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::halfvec)
                """,
                [
                    (
                        uuid7(),
                        doc.id,
                        chunk.position,
                        chunk.heading,
                        chunk.page,
                        chunk.text,
                        chunk.token_count,
                        access,
                        _vector_text(vector),
                    )
                    for chunk, vector in zip(prepared.chunks, vectors, strict=True)
                ],
            )
        await conn.execute(
            """
            UPDATE documents
            SET status = $2, pii_status = $3, pii_findings = $4::jsonb, content_hash = $5,
                access = $6, error = NULL, review_preview_enc = $7,
                version = version + (CASE WHEN $2 = 'indexed' THEN 1 ELSE 0 END),
                indexed_at = CASE WHEN $2 = 'indexed' THEN now() ELSE indexed_at END
            WHERE id = $1
            """,
            doc.id,
            "held" if held else "indexed",
            prepared.pii_status,
            findings,
            text_hash,
            access,
            seal_review_preview(box, prepared.review_preview) if held else None,
        )
    log.info(
        "document_processed",
        document=str(doc.id),
        status="held" if held else "indexed",
        chunks=len(prepared.chunks) if not held else 0,
    )
    return "done"


def _vector_text(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.6g}" for value in vector) + "]"


def seal_review_preview(box: Box, preview: ReviewPreview | None) -> bytes | None:
    """Encrypt the capped review excerpt; it is available only while a document is held."""
    if preview is None:
        return None
    content = json.dumps({"text": preview.text, "truncated": preview.truncated}).encode()
    return box.encrypt("files", content)


async def _set_status(
    db: asyncpg.Pool, document_id: uuid.UUID, status: str, error: str | None
) -> None:
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE documents SET status = $2, error = $3 WHERE id = $1 AND status <> 'deleted'",
            document_id,
            status,
            redact_personal(redact_text(error)) if error else None,  # shown in the portal
        )


async def _finish_failed(db: asyncpg.Pool, document_id: uuid.UUID, error: str) -> None:
    """Status `failed` with the error. Chunks of an earlier good version are kept."""
    log.warning("document_failed", document=str(document_id))
    await _set_status(db, document_id, "failed", error)
