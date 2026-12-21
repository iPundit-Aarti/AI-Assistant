"""Files and images in chat (task 5.4, DESIGN §11).

- **Images** (PNG, JPEG, WEBP, GIF first frame; max 10 MB): WEBP and GIF are turned into
  a PNG of the first frame. If the profile's model takes images, the image goes with the
  question; otherwise the text found in it (OCR, read at upload) is given as a source
  and the answer ends with `IMAGE_NOTE`.
- **Documents** (the knowledge-base formats, §8.3; max 25 MB): read with the extractors,
  screened for personal data (the text is kept; the file is flagged, decided 2026-12-04),
  split into chunks and embedded into `chat_file_chunks`, searched with the knowledge
  base **only in their conversation**.
- Originals are stored encrypted (`files` key); extracted text and chunk text with the
  `messages` key. New files expire after 24 hours; the `clean_chat_files` job also keeps
  the existing conversation-retention fallback for older rows.

Chat files are reached only through a conversation already checked to belong to the
person (§6.4); they are never in `chunks`, so the knowledge-base access rules don't apply.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

import asyncpg
import structlog

from lumen.config import Settings
from lumen.connectors.base import ItemRejected
from lumen.connectors.file_types import mime_type_for
from lumen.crypto.box import Box
from lumen.errors import LumenError
from lumen.ids import uuid7
from lumen.ingest import steps
from lumen.ingest.filetypes import check_content
from lumen.ingest.process import WORK_FOLDER
from lumen.jobs import pool
from lumen.jobs.registry import JobContext, job
from lumen.plugins.registry import (
    ExtractionError,
    load_plugins,
    make_chunker,
    make_pii_screener,
)
from lumen.plugins.types import Chunk, Embedder, embedding_text
from lumen.search.hybrid import RRF_K, Hit
from lumen.storage import FileStore

log = structlog.get_logger(__name__)

MB = 1024 * 1024
MAX_IMAGE_BYTES = 10 * MB
MAX_DOCUMENT_BYTES = 25 * MB
MAX_FILES_PER_MESSAGE = 5
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
TO_PNG = {"image/webp", "image/gif"}  # sent and stored as a PNG of the first frame
MORE_TYPES = {".webp": "image/webp", ".gif": "image/gif"}  # beyond the connectors' types
# A small file can claim a huge picture ("decompression bomb", §19.1 "Harmful uploads"):
# GIF and WEBP images are converted in the API process, so their size is checked first.
MAX_IMAGE_PIXELS = 40_000_000  # e.g. 8000 x 5000
IMAGE_NOTE = (
    "The current AI model can't view images, so this answer uses only the text found in the image."
)


class FileTooBig(LumenError):
    code = "file_too_big"
    status = 413


class UnsupportedFile(LumenError):
    code = "unsupported_file"
    status = 415


class FileNotReadable(LumenError):
    code = "file_not_readable"
    status = 422


class ChatFileNotFound(LumenError):
    code = "not_found"
    status = 404


@dataclass(frozen=True)
class ChatFileInfo:
    """A stored chat file, as the person sees it."""

    id: uuid.UUID
    name: str
    mime_type: str
    size_bytes: int
    kind: str  # image | document
    status: str


@dataclass(frozen=True)
class Attachment:
    """A chat file attached to one message, ready for the turn."""

    id: uuid.UUID
    name: str
    mime_type: str
    size_bytes: int
    kind: str
    content: bytes | None  # images only: the (PNG or JPEG) bytes
    text: str  # images: the text found in them; documents: unused here


@dataclass(frozen=True)
class ReadDocument:
    """A chat document after reading (runs in the process pool)."""

    text: str
    pii_counts: dict[str, int]
    chunks: list[Chunk]


# --- Types and limits -------------------------------------------------------------------------


def file_type(name: str, data: bytes) -> tuple[str, str]:
    """The MIME type and kind (`image` or `document`) of an upload; UnsupportedFile if it
    isn't a supported type or its content doesn't match its name."""
    suffix = PurePosixPath(name.replace("\\", "/")).suffix.lower()
    mime = mime_type_for(name) or MORE_TYPES.get(suffix)
    if mime is None:
        raise UnsupportedFile("This file type can't be attached.")
    if mime == "image/gif" and not data.startswith((b"GIF87a", b"GIF89a")):
        raise UnsupportedFile("The content is not a real .gif file (renamed?)")
    if mime == "image/webp" and not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        raise UnsupportedFile("The content is not a real .webp file (renamed?)")
    try:
        check_content(name, mime, data)
    except ItemRejected as error:
        raise UnsupportedFile(str(error)) from None
    return mime, "image" if mime in IMAGE_TYPES else "document"


def check_size(kind: str, size: int) -> None:
    """FileTooBig above 10 MB for images and 25 MB for documents (§11)."""
    limit = MAX_IMAGE_BYTES if kind == "image" else MAX_DOCUMENT_BYTES
    if size > limit:
        raise FileTooBig(f"Files of this kind can be at most {limit // MB} MB.")


def first_frame_png(data: bytes) -> bytes:
    """A PNG of the image's first frame (Pillow, which the extractors already need).
    UnsupportedFile if the picture is bigger than MAX_IMAGE_PIXELS or can't be read: only
    the header is read before that check (task 11.2)."""
    from PIL import Image  # noqa: PLC0415 (only for WEBP and GIF uploads)

    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise UnsupportedFile("The image is too large to attach.")
            image.seek(0)
            output = io.BytesIO()
            image.convert("RGBA").save(output, format="PNG")
            return output.getvalue()
    except Image.DecompressionBombError:
        raise UnsupportedFile("The image is too large to attach.") from None
    except (OSError, ValueError, EOFError):
        raise UnsupportedFile("The image can't be read.") from None


# --- Reading (in the process pool) ---------------------------------------------------------


def read_text(path: str, mime: str, settings: Settings) -> str:
    """The text found in a file (OCR for images); empty if there is none."""
    try:
        return steps.full_text(steps.extract(path, mime, settings))
    except ExtractionError:
        return ""


def read_document(path: str, mime: str, name: str, settings: Settings) -> ReadDocument:
    """Read, screen and chunk a chat document. ExtractionError if it can't be read."""
    load_plugins()
    blocks = steps.extract(path, mime, settings)
    text = steps.full_text(blocks)
    findings = make_pii_screener(settings).screen(text)
    return ReadDocument(text, findings.counts(), make_chunker(settings).split(blocks, name))


async def _on_disk(data: bytes, suffix: str, settings: Settings, function: Any, *args: Any) -> Any:
    """Run `function(path, *args)` in the process pool on a private temporary copy."""
    work = Path(settings.storage.files_path) / WORK_FOLDER
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as folder:
        path = Path(folder) / f"upload{suffix}"
        await asyncio.to_thread(path.write_bytes, data)
        return await pool.run_in_process(
            function, str(path), *args, time_limit=settings.jobs.process_timeout_seconds
        )


# --- Adding, attaching, searching ------------------------------------------------------------


async def add_chat_file(
    conn: asyncpg.Connection,
    *,
    settings: Settings,
    box: Box,
    embedder: Embedder,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    name: str,
    data: bytes,
) -> tuple[ChatFileInfo, dict[str, int]]:
    """Check, store and read an upload; returns it and its personal-data counts. The
    conversation must already be checked to belong to `user_id`."""
    owns_conversation = await conn.fetchval(
        "SELECT EXISTS(SELECT 1 FROM conversations WHERE id = $1 AND user_id = $2)",
        conversation_id,
        user_id,
    )
    if not owns_conversation:
        raise ChatFileNotFound("Conversation not found.")
    mime, kind = file_type(name, data)
    check_size(kind, len(data))
    file_hash = hashlib.sha256(data).hexdigest()
    if mime in TO_PNG:
        data = await asyncio.to_thread(first_frame_png, data)
        mime = "image/png"
    suffix = ".png" if mime == "image/png" else (PurePosixPath(name).suffix.lower() or ".bin")
    store = FileStore(Path(settings.storage.files_path), box)
    stored = await asyncio.to_thread(store.save, data, f"upload{suffix}")

    text, counts, chunks = "", {}, []
    try:
        cached = await conn.fetchrow(
            """
            SELECT f.id, f.extracted_text_enc, f.pii_findings
            FROM chat_files f
            JOIN conversations v ON v.id = f.conversation_id AND v.user_id = $2
            WHERE f.conversation_id = $1 AND f.user_id = $2 AND f.hash = $3
              AND f.status = 'ready' AND (f.expires_at IS NULL OR f.expires_at > now())
            ORDER BY f.created_at DESC LIMIT 1
            """,
            conversation_id,
            user_id,
            file_hash,
        )
        if cached is not None:
            file_id = uuid7()
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO chat_files (
                      id, conversation_id, user_id, name, mime_type, size_bytes,
                      file_path, extracted_text_enc, has_personal_data, pii_findings,
                      expires_at, hash, status
                    )
                    SELECT $1, $2, $3, $4, $5, $6, $7, extracted_text_enc,
                           has_personal_data, pii_findings, $8, $9, 'ready'
                    FROM chat_files WHERE id = $10 AND user_id = $3 AND conversation_id = $2
                    """,
                    file_id,
                    conversation_id,
                    user_id,
                    name,
                    mime,
                    len(data),
                    stored,
                    datetime.now(UTC) + timedelta(hours=24),
                    file_hash,
                    cached["id"],
                )
                previous_chunks = await conn.fetch(
                    "SELECT position, text_enc, embedding FROM chat_file_chunks "
                    "WHERE chat_file_id = $1 AND conversation_id = $2",
                    cached["id"],
                    conversation_id,
                )
                for chunk in previous_chunks:
                    await conn.execute(
                        "INSERT INTO chat_file_chunks (id, chat_file_id, conversation_id, "
                        "position, text_enc, embedding) VALUES ($1, $2, $3, $4, $5, $6::halfvec)",
                        uuid7(),
                        file_id,
                        conversation_id,
                        chunk["position"],
                        chunk["text_enc"],
                        str(chunk["embedding"]) if chunk["embedding"] is not None else None,
                    )
            findings = cached["pii_findings"]
            counts = json.loads(findings) if isinstance(findings, str) else findings
            return ChatFileInfo(file_id, name, mime, len(data), kind, "ready"), counts

        if kind == "image":
            text = await _on_disk(data, suffix, settings, read_text, mime, settings)
        else:
            read = await _on_disk(data, suffix, settings, read_document, mime, name, settings)
            text, counts, chunks = read.text, read.pii_counts, read.chunks
        vectors = (
            await asyncio.to_thread(
                embedder.embed_documents, [embedding_text(name, chunk) for chunk in chunks]
            )
            if chunks
            else []
        )
        file_id = uuid7()
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO chat_files (id, conversation_id, user_id, name, mime_type, size_bytes,
                                        file_path, extracted_text_enc, has_personal_data,
                                        pii_findings, expires_at, hash, status)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11, $12, 'ready')
                """,
                file_id,
                conversation_id,
                user_id,
                name,
                mime,
                len(data),
                stored,
                box.encrypt("messages", text.encode("utf-8")) if text else None,
                bool(counts),
                json.dumps(counts),
                datetime.now(UTC) + timedelta(hours=24),
                file_hash,
            )
            for chunk, vector in zip(chunks, vectors, strict=True):
                await conn.execute(
                    "INSERT INTO chat_file_chunks (id, chat_file_id, conversation_id, position, "
                    "text_enc, embedding) VALUES ($1, $2, $3, $4, $5, $6::halfvec)",
                    uuid7(),
                    file_id,
                    conversation_id,
                    chunk.position,
                    box.encrypt("messages", chunk.text.encode("utf-8")),
                    _vector_text(vector),
                )
    except ExtractionError:
        await asyncio.to_thread(store.delete, stored)
        raise FileNotReadable("This file couldn't be read. Is it damaged or empty?") from None
    except BaseException:
        await asyncio.to_thread(store.delete, stored)
        raise

    return ChatFileInfo(file_id, name, mime, len(data), kind, "ready"), counts


async def load_attachments(
    conn: asyncpg.Connection,
    settings: Settings,
    box: Box,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    file_ids: list[uuid.UUID],
    *,
    strict: bool = True,
    enforce_limit: bool = True,
) -> list[Attachment]:
    """The chat files `file_ids` of this conversation, images with their bytes. With
    `strict`, ChatFileNotFound if any is missing or belongs to another conversation."""
    if not file_ids:
        return []
    if enforce_limit and len(file_ids) > MAX_FILES_PER_MESSAGE:
        raise UnsupportedFile(f"At most {MAX_FILES_PER_MESSAGE} files per message.")
    rows = await conn.fetch(
        "SELECT f.id, f.name, f.mime_type, f.size_bytes, f.file_path, f.extracted_text_enc "
        "FROM chat_files f JOIN conversations v ON v.id = f.conversation_id "
        "WHERE f.conversation_id = $1 AND f.user_id = $2 AND v.user_id = $2 "
        "AND f.id = ANY($3::uuid[]) AND (f.status IS NULL OR f.status = 'ready') "
        "AND (f.expires_at IS NULL OR f.expires_at > now())",
        conversation_id,
        user_id,
        list(dict.fromkeys(file_ids)),
    )
    if strict and len(rows) != len(set(file_ids)):
        raise ChatFileNotFound("File not found.")
    store = FileStore(Path(settings.storage.files_path), box)
    found = {row["id"]: row for row in rows}
    attachments = []
    for file_id in dict.fromkeys(file_ids):
        row = found.get(file_id)
        if row is None:
            continue
        image = row["mime_type"] in IMAGE_TYPES
        sealed = row["extracted_text_enc"]
        attachments.append(
            Attachment(
                id=row["id"],
                name=row["name"],
                mime_type=row["mime_type"],
                size_bytes=row["size_bytes"],
                kind="image" if image else "document",
                content=await asyncio.to_thread(store.open, row["file_path"]) if image else None,
                text=box.decrypt("messages", sealed).decode("utf-8") if sealed else "",
            )
        )
    return attachments


async def load_active_attachments(
    conn: asyncpg.Connection,
    settings: Settings,
    box: Box,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
) -> list[Attachment]:
    """Load every unexpired, ready chat file owned by the person in this conversation."""
    rows = await conn.fetch(
        """
        SELECT f.id FROM chat_files f
        JOIN conversations v ON v.id = f.conversation_id AND v.user_id = $2
        WHERE f.conversation_id = $1 AND f.user_id = $2
          AND (f.status IS NULL OR f.status = 'ready')
          AND (f.expires_at IS NULL OR f.expires_at > now())
        ORDER BY f.created_at, f.id
        """,
        conversation_id,
        user_id,
    )
    return await load_attachments(
        conn,
        settings,
        box,
        conversation_id,
        user_id,
        [row["id"] for row in rows],
        enforce_limit=False,
    )


async def check_attachable(
    conn: asyncpg.Connection,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    file_ids: list[uuid.UUID],
) -> None:
    """ChatFileNotFound unless every file in `file_ids` belongs to this conversation
    (checked before an answer starts streaming, so the person gets a 404)."""
    if len(file_ids) > MAX_FILES_PER_MESSAGE:
        raise UnsupportedFile(f"At most {MAX_FILES_PER_MESSAGE} files per message.")
    wanted = set(file_ids)
    if not wanted:
        return
    found = await conn.fetchval(
        "SELECT count(*) FROM chat_files f "
        "JOIN conversations v ON v.id = f.conversation_id AND v.user_id = $2 "
        "WHERE f.conversation_id = $1 AND f.user_id = $2 "
        "AND f.id = ANY($3::uuid[]) AND (f.status IS NULL OR f.status = 'ready') "
        "AND (f.expires_at IS NULL OR f.expires_at > now())",
        conversation_id,
        user_id,
        list(wanted),
    )
    if found != len(wanted):
        raise ChatFileNotFound("File not found.")


def attachments_json(attachments: list[Attachment]) -> list[dict[str, Any]]:
    """What `messages.attachments` stores (§5.4): no content."""
    return [
        {"file_id": str(a.id), "name": a.name, "mime": a.mime_type, "size": a.size_bytes}
        for a in attachments
    ]


async def search_chat_files(
    conn: asyncpg.Connection,
    box: Box,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    query_vector: list[float],
    limit: int,
    file_ids: list[uuid.UUID] | None = None,
) -> list[Hit]:
    """The chunks of this conversation's chat files closest to the question, as hits with
    an RRF score like a vector-only knowledge-base result."""
    rows = await conn.fetch(
        """
        SELECT c.id, c.chat_file_id, c.position, c.text_enc, f.name
        FROM chat_file_chunks c
        JOIN chat_files f ON f.id = c.chat_file_id AND f.conversation_id = c.conversation_id
        JOIN conversations v ON v.id = c.conversation_id AND v.user_id = $2
        WHERE c.conversation_id = $1 AND f.conversation_id = $1 AND f.user_id = $2
          AND (f.status IS NULL OR f.status = 'ready')
          AND (f.expires_at IS NULL OR f.expires_at > now())
          AND ($3::uuid[] IS NULL OR f.id = ANY($3::uuid[]))
          AND c.embedding IS NOT NULL
        ORDER BY c.embedding <=> $4::halfvec
        LIMIT $5
        """,
        conversation_id,
        user_id,
        file_ids,
        _vector_text(query_vector),
        limit,
    )
    return [
        Hit(
            chunk_id=row["id"],
            document_id=row["chat_file_id"],
            title=row["name"],
            external_id=row["name"],
            heading=None,
            page=None,
            position=row["position"],
            text=box.decrypt("messages", row["text_enc"]).decode("utf-8"),
            access=[],
            score=1.0 / (RRF_K + rank),
            vector_rank=rank,
            keyword_rank=None,
        )
        for rank, row in enumerate(rows, start=1)
    ]


async def stored_paths(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> list[str]:
    """Where a conversation's chat files are stored (to remove them with it)."""
    rows = await conn.fetch(
        "SELECT f.file_path FROM chat_files f "
        "JOIN conversations v ON v.id = f.conversation_id AND v.user_id = $2 "
        "WHERE f.conversation_id = $1 AND f.user_id = $2",
        conversation_id,
        user_id,
    )
    return [row["file_path"] for row in rows]


async def remove_chat_file(
    conn: asyncpg.Connection,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    file_id: uuid.UUID,
) -> str:
    """Delete an owned chat file, its chunks and message references; return its path."""
    async with conn.transaction():
        path = await conn.fetchval(
            "DELETE FROM chat_files f USING conversations c "
            "WHERE f.id = $1 AND f.conversation_id = $2 AND f.user_id = $3 "
            "AND c.id = f.conversation_id AND c.user_id = $3 RETURNING f.file_path",
            file_id,
            conversation_id,
            user_id,
        )
        if not isinstance(path, str):
            raise ChatFileNotFound("File not found.")
        await conn.execute(
            """
            UPDATE messages AS m
            SET attachments = COALESCE((
              SELECT jsonb_agg(a)
              FROM jsonb_array_elements(m.attachments) AS a
              WHERE a->>'file_id' <> $1::text
            ), '[]'::jsonb)
            FROM conversations AS c
            WHERE m.conversation_id = c.id AND c.id = $2 AND c.user_id = $3
              AND m.role = 'user'
            """,
            str(file_id),
            conversation_id,
            user_id,
        )
    return path


def remove_stored(settings: Settings, paths: list[str]) -> None:
    """Delete stored chat files; missing ones are fine."""
    store = FileStore(Path(settings.storage.files_path))
    for path in paths:
        store.delete(path)


@job("clean_chat_files")
async def clean_chat_files(payload: dict[str, Any], ctx: JobContext) -> None:
    """Delete expired chat files and legacy files past conversation retention, daily."""
    days = ctx.settings.retention.chat_files_days
    async with ctx.db.acquire() as conn:
        async with conn.transaction():
            rows = await conn.fetch(
                """
                SELECT f.id, f.conversation_id, f.file_path
                FROM chat_files f JOIN conversations c ON c.id = f.conversation_id
                WHERE (f.expires_at IS NOT NULL AND f.expires_at <= now())
                   OR c.last_message_at < now() - make_interval(days => $1)
                """,
                days,
            )
            for row in rows:
                await conn.execute(
                    """
                    UPDATE messages AS m
                    SET attachments = COALESCE((
                      SELECT jsonb_agg(a)
                      FROM jsonb_array_elements(m.attachments) AS a
                      WHERE a->>'file_id' <> $1::text
                    ), '[]'::jsonb)
                    WHERE m.conversation_id = $2 AND m.role = 'user'
                    """,
                    str(row["id"]),
                    row["conversation_id"],
                )
            deleted = await conn.fetch(
                "DELETE FROM chat_files WHERE id = ANY($1::uuid[]) RETURNING file_path",
                [row["id"] for row in rows],
            )
    await asyncio.to_thread(remove_stored, ctx.settings, [row["file_path"] for row in deleted])
    log.info("chat_files_cleaned", deleted=len(deleted), days=days)


def _vector_text(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.6g}" for value in vector) + "]"
