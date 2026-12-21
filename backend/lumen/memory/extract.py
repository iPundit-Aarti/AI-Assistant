"""Creating memories (task 9.2, DESIGN §14.2). Security critical.

After each answer the chat queues `extract_memories` for the conversation; it runs
`EXTRACT_DELAY` after the conversation's last message (a later message moves it). The job:

1. checks the gate again (memory on, the conversation remembers, the person consented to
   at least one category of the current policy); anything else and it does nothing;
2. gives the helper model the conversation and the person's current memories, and gets
   back JSON operations: `add`, `update` (by id) or `delete` (by id), each with
   `category`, `text` and `from_messages`;
3. drops operations for categories without consent, texts where the personal-data
   screener finds anything, and `update`/`delete` of ids that aren't the person's; an
   `add` whose embedding is more than `DUPLICATE_SIMILARITY` like an existing memory
   updates that one instead;
4. sets `needs_access` from the restricted documents the conversation cited
   (`memory_needs_access`, §14.2). Every citation in the conversation counts, not only
   the model's `from_messages`: the model reads document text, so its pointers can't be
   trusted to leave one out (fail closed). A cited document that no longer exists, or
   that the person can no longer read, means nothing from this conversation is kept.

The worker writes as `lumen_worker` (it bypasses row-level security), so every query
names the person. Memory text is encrypted with the `messages` key and never logged or
audited.
"""

from __future__ import annotations

import asyncio
import json
import string
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from importlib import resources
from typing import Any

import asyncpg
import structlog
from pydantic import BaseModel, Field

from lumen import audit
from lumen.access.filters import combine_needs_access, memory_needs_access
from lumen.access.principals import load_principals
from lumen.config import Settings
from lumen.crypto.box import Box, load_box
from lumen.ids import uuid7
from lumen.jobs import pool, queue
from lumen.jobs.registry import JobContext, job
from lumen.llm.gateway import Gateway
from lumen.llm.store import load_profile, load_providers, record_usage
from lumen.llm.types import ModelError, Profile, Usage
from lumen.memory.consent import CATEGORIES, consented_categories
from lumen.plugins.registry import load_plugins, make_pii_screener, start_embedder
from lumen.plugins.types import Embedder
from lumen.runtime_settings import load_runtime_settings

log = structlog.get_logger(__name__)

KIND = "extract_memories"
EXTRACT_DELAY = timedelta(minutes=10)  # §14.2: after the conversation's last message
EXTRACT_PROMPT = "extract_v1.txt"
DUPLICATE_SIMILARITY = 0.92  # §14.2: more alike than this → update instead of add
MAX_OPERATIONS = 20  # per run; the rest are dropped
MAX_TEXT_CHARACTERS = 300
MAX_MESSAGES = 40  # the most recent messages given to the model
MAX_MESSAGE_CHARACTERS = 2000


class Operation(BaseModel):
    """One change the helper model asks for."""

    op: str = ""
    id: str | None = None
    category: str = ""
    text: str = ""
    from_messages: list[str] = Field(default_factory=list)


class Operations(BaseModel):
    """The helper model's answer."""

    operations: list[Operation] = Field(default_factory=list)


@dataclass(frozen=True)
class Extractor:
    """What a run needs besides the database: settings, keys and models."""

    settings: Settings
    box: Box
    gateway: Gateway
    profile: Profile
    embedder: Embedder


@dataclass(frozen=True)
class Outcome:
    """What a run did (counts only: no text)."""

    added: int = 0
    updated: int = 0
    deleted: int = 0
    dropped: int = 0


@dataclass(frozen=True)
class _Existing:
    id: uuid.UUID
    category: str
    text: str
    needs_access: frozenset[str] | None


# --- Queueing (from the chat, as lumen_app) ---------------------------------------------------


async def queue_extraction(conn: asyncpg.Connection, conversation_id: uuid.UUID) -> None:
    """Run `extract_memories` for the conversation `EXTRACT_DELAY` from now; a run still
    waiting for this conversation moves to the new time."""
    await queue.enqueue_or_delay(
        conn,
        KIND,
        {"conversation_id": str(conversation_id)},
        unique_key=f"{KIND}:{conversation_id}",
        run_after=datetime.now(UTC) + EXTRACT_DELAY,
    )


# --- The job (in the worker, as lumen_worker) -------------------------------------------------


@job(KIND)
async def extract_memories(payload: dict[str, Any], ctx: JobContext) -> None:
    """Make, update or delete the person's memories from one conversation."""
    conversation_id = uuid.UUID(str(payload["conversation_id"]))
    async with ctx.db.acquire() as conn:
        extractor = await _extractor(conn, ctx)
        outcome = await extract(conn, extractor, conversation_id)
    log.info(
        "memories_extracted",
        added=outcome.added,
        updated=outcome.updated,
        deleted=outcome.deleted,
        dropped=outcome.dropped,
    )


async def extract(
    conn: asyncpg.Connection, extractor: Extractor, conversation_id: uuid.UUID
) -> Outcome:
    """One run for one conversation (see the module docstring)."""
    settings = extractor.settings
    conversation = await conn.fetchrow(
        "SELECT user_id, remember FROM conversations WHERE id = $1", conversation_id
    )
    if conversation is None or not settings.memory.enabled or not conversation["remember"]:
        return Outcome()
    user_id: uuid.UUID = conversation["user_id"]
    granted = await consented_categories(conn, user_id)
    if not granted:
        return Outcome()
    principals = await load_principals(conn, user_id)
    if not principals:
        return Outcome()  # suspended or deleted: nothing new

    messages = await _messages(conn, extractor.box, conversation_id)
    if not messages:
        return Outcome()
    existing = await _existing(conn, extractor.box, user_id)
    prompt = _prompt(granted, existing, messages)
    try:
        answer = await extractor.gateway.complete_json(extractor.profile, prompt, Operations)
    except ModelError as error:
        log.warning("memory_extraction_failed", error=error.code)
        raise

    needs = await _needs_access(conn, conversation_id, principals)
    outcome = await _apply(
        conn, extractor, user_id, conversation_id, granted, existing, answer.operations, needs
    )
    if outcome.added or outcome.updated or outcome.deleted:
        await audit.write(
            conn,
            user_id,
            "memory.extract",
            target=f"conversation:{conversation_id}",
            details={  # never the text
                "added": outcome.added,
                "updated": outcome.updated,
                "deleted": outcome.deleted,
                "dropped": outcome.dropped,
            },
        )
    return outcome


async def _extractor(conn: asyncpg.Connection, ctx: JobContext) -> Extractor:
    settings = await load_runtime_settings(conn, ctx.settings)
    box = await load_box(conn, settings)
    db = ctx.db

    async def on_usage(usage: Usage) -> None:
        async with db.acquire() as usage_conn:
            await record_usage(usage_conn, usage)

    gateway = Gateway(
        await load_providers(conn), box, settings.models.chat_timeout_seconds, on_usage
    )
    embedder = await asyncio.to_thread(_embedder, settings)
    return Extractor(settings, box, gateway, await load_profile(conn), embedder)


_embedders: dict[tuple[str, str, int], Embedder] = {}


def _embedder(settings: Settings) -> Embedder:
    """One embedder per worker process (loading a model is slow)."""
    search = settings.search
    key = (search.embedder, search.embedding_model, search.embedding_dimensions)
    if key not in _embedders:
        _embedders[key] = start_embedder(settings)
    return _embedders[key]


# --- Reading -----------------------------------------------------------------------------------


async def _messages(
    conn: asyncpg.Connection, box: Box, conversation_id: uuid.UUID
) -> list[tuple[uuid.UUID, str, str]]:
    """The most recent user and assistant messages, oldest first: (id, role, text)."""
    rows = await conn.fetch(
        "SELECT id, role, content_enc FROM messages "
        "WHERE conversation_id = $1 AND role IN ('user', 'assistant') "
        "ORDER BY created_at DESC, id DESC LIMIT $2",
        conversation_id,
        MAX_MESSAGES,
    )
    return [
        (row["id"], row["role"], box.decrypt("messages", row["content_enc"]).decode("utf-8"))
        for row in reversed(rows)
    ]


async def _existing(conn: asyncpg.Connection, box: Box, user_id: uuid.UUID) -> list[_Existing]:
    rows = await conn.fetch(
        "SELECT id, category, content_enc, needs_access FROM memories "
        "WHERE user_id = $1 AND expires_at > now() ORDER BY created_at",
        user_id,
    )
    return [
        _Existing(
            row["id"],
            row["category"],
            box.decrypt("messages", row["content_enc"]).decode("utf-8"),
            None if row["needs_access"] is None else frozenset(row["needs_access"]),
        )
        for row in rows
    ]


async def _needs_access(
    conn: asyncpg.Connection, conversation_id: uuid.UUID, principals: frozenset[str]
) -> frozenset[str] | None:
    """`needs_access` from every document cited in the conversation (chat files are the
    person's own and don't count). A cited document that is gone counts as one the person
    can't read: an empty set."""
    rows = await conn.fetch(
        "SELECT citations FROM messages WHERE conversation_id = $1 AND role = 'assistant'",
        conversation_id,
    )
    cited: set[uuid.UUID] = set()
    for row in rows:
        citations = row["citations"]
        if isinstance(citations, str):
            citations = json.loads(citations)
        for citation in citations or []:
            if citation.get("origin") == "chat_file" or not citation.get("document_id"):
                continue
            cited.add(uuid.UUID(str(citation["document_id"])))
    if not cited:
        return None
    found = await conn.fetch(
        "SELECT id, access FROM documents WHERE id = ANY($1::uuid[])", list(cited)
    )
    access_lists: list[list[str]] = [list(row["access"]) for row in found]
    if len(found) < len(cited):
        access_lists.append([])  # gone: nobody may rely on it
    return memory_needs_access(access_lists, principals)


@cache
def _template() -> string.Template:
    text = resources.files("lumen.memory").joinpath("prompts", EXTRACT_PROMPT)
    return string.Template(text.read_text(encoding="utf-8"))


def _data(text: str) -> str:
    """Text that can't open or close a tag in the prompt."""
    return text.replace("<", "&lt;")


def _prompt(
    granted: frozenset[str],
    existing: list[_Existing],
    messages: list[tuple[uuid.UUID, str, str]],
) -> str:
    memories = "\n".join(
        json.dumps({"id": str(m.id), "category": m.category, "text": _data(m.text)})
        for m in existing
        if m.category in granted
    )
    conversation = "\n".join(
        json.dumps({"id": str(m_id), "role": role, "text": _data(text[:MAX_MESSAGE_CHARACTERS])})
        for m_id, role, text in messages
    )
    return _template().safe_substitute(
        categories=", ".join(sorted(granted)),
        memories=memories or "(none)",
        conversation=conversation,
    )


# --- Filtering and writing ---------------------------------------------------------------------


def personal_data_in(texts: list[str], settings: Settings) -> list[bool]:
    """For each text, whether the screener finds any personal data in it. Runs in the
    process pool (the screener is CPU-heavy)."""
    load_plugins()
    screener = make_pii_screener(settings)
    return [bool(screener.screen(text).items) for text in texts]


async def _personal_data(texts: list[str], settings: Settings) -> list[bool]:
    if not texts:
        return []
    return await pool.run_in_process(
        personal_data_in, texts, settings, time_limit=settings.jobs.process_timeout_seconds
    )


def _clean(text: str) -> str:
    return " ".join(text.split())[:MAX_TEXT_CHARACTERS]


def _vector_text(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.6g}" for value in vector) + "]"


async def _apply(
    conn: asyncpg.Connection,
    extractor: Extractor,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    granted: frozenset[str],
    existing: list[_Existing],
    operations: list[Operation],
    needs: frozenset[str] | None,
) -> Outcome:
    by_id = {str(m.id): m for m in existing}
    dropped = max(0, len(operations) - MAX_OPERATIONS)
    deletes: list[uuid.UUID] = []
    writes: list[tuple[str, str, str, _Existing | None]] = []  # (op, category, text, target)
    for operation in operations[:MAX_OPERATIONS]:
        kind = operation.op.strip().lower()
        target = by_id.get(str(operation.id or "").strip())
        if kind == "delete" and target is not None:
            deletes.append(target.id)
            continue
        text = _clean(operation.text)
        valid = (
            kind in ("add", "update")
            and operation.category in CATEGORIES
            and operation.category in granted
            and bool(text)
            and (kind == "add" or target is not None)
            and (needs is None or bool(needs))  # restricted sources the person can't read
        )
        if not valid:
            dropped += 1
            continue
        writes.append((kind, operation.category, text, target))

    flagged = await _personal_data([text for _, _, text, _ in writes], extractor.settings)
    writes = [write for write, personal in zip(writes, flagged, strict=True) if not personal]
    dropped += sum(flagged)
    vectors = await asyncio.to_thread(
        extractor.embedder.embed_documents, [text for _, _, text, _ in writes]
    )

    added = updated = 0
    months = extractor.settings.memory.expire_months
    async with conn.transaction():
        deleted = len(
            await conn.fetch(
                "DELETE FROM memories WHERE user_id = $1 AND id = ANY($2::uuid[]) RETURNING id",
                user_id,
                deletes,
            )
        )
        for (kind, category, text, target), vector in zip(writes, vectors, strict=True):
            vector_text = _vector_text(vector)
            if kind == "add":
                target_id = await _near_duplicate(conn, user_id, vector_text)
                target = by_id.get(str(target_id)) if target_id else None
                if target_id and target is None:  # added earlier in this run
                    target = _Existing(target_id, category, text, needs)
            content = extractor.box.encrypt("messages", text.encode("utf-8"))
            if target is None:
                await conn.execute(
                    """
                    INSERT INTO memories (id, user_id, category, content_enc, embedding,
                        needs_access, source_conversation_id, expires_at)
                    VALUES ($1, $2, $3, $4, $5::halfvec, $6, $7,
                            now() + make_interval(months => $8))
                    """,
                    uuid7(),
                    user_id,
                    category,
                    content,
                    vector_text,
                    None if needs is None else sorted(needs),
                    conversation_id,
                    months,
                )
                added += 1
                continue
            combined = combine_needs_access(target.needs_access, needs)
            if combined is not None and not combined:
                dropped += 1  # the two sources share no principal: keep the old memory
                continue
            await conn.execute(
                """
                UPDATE memories SET category = $3, content_enc = $4, embedding = $5::halfvec,
                    needs_access = $6, source_conversation_id = $7,
                    expires_at = now() + make_interval(months => $8)
                WHERE id = $1 AND user_id = $2
                """,
                target.id,
                user_id,
                category,
                content,
                vector_text,
                None if combined is None else sorted(combined),
                conversation_id,
                months,
            )
            updated += 1
    return Outcome(added=added, updated=updated, deleted=deleted, dropped=dropped)


async def _near_duplicate(
    conn: asyncpg.Connection, user_id: uuid.UUID, vector_text: str
) -> uuid.UUID | None:
    """The person's memory most like this one, if more alike than `DUPLICATE_SIMILARITY`."""
    row = await conn.fetchrow(
        "SELECT id, 1 - (embedding <=> $2::halfvec) AS similarity FROM memories "
        "WHERE user_id = $1 AND embedding IS NOT NULL "
        "ORDER BY embedding <=> $2::halfvec LIMIT 1",
        user_id,
        vector_text,
    )
    if row is None or row["similarity"] <= DUPLICATE_SIMILARITY:
        return None
    memory_id: uuid.UUID = row["id"]
    return memory_id
