"""Finding sources for a question (task 5.2, DESIGN §10.1 steps 5-6).

Hybrid search runs in the person's `user_session` with `visible_chunks` (AGENTS §2 rules
1 and 4), the results are checked again (lock 3), then reranked. `fit_budget` keeps the
sources that fit in half the model's context window minus history and memories (§10.3).
Adding neighbouring chunks (§10.3) is not part of task 5.2.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, replace

import asyncpg

from lumen.access.filters import check_visible, visible_chunks
from lumen.chat.prompt import Source, estimate_tokens
from lumen.config import Settings
from lumen.db.session import user_session
from lumen.plugins.types import Embedder, Reranker
from lumen.search.hybrid import hybrid_search
from lumen.search.rerank import rerank_hits


@dataclass(frozen=True)
class Found:
    """Sources for one search, best first, and how long each part took."""

    sources: list[Source]
    search_ms: int
    rerank_ms: int


async def find_sources(
    conn: asyncpg.Connection,
    settings: Settings,
    embedder: Embedder,
    reranker: Reranker,
    query: str,
    principals: frozenset[str],
    user_id: uuid.UUID,
    *,
    first_number: int = 1,
) -> Found:
    """The best passages for `query` that the person may read, numbered from
    `first_number` (later search rounds continue the numbering)."""
    started = time.monotonic()
    vector = await asyncio.to_thread(embedder.embed_query, query)
    visible = visible_chunks(principals)
    async with user_session(conn, visible.principals, user_id):
        hits = await hybrid_search(conn, vector, query, visible, language=settings.search.language)
        check_visible((hit.access for hit in hits), visible.principals)
    searched = time.monotonic()
    ranked = await asyncio.to_thread(rerank_hits, reranker, query, hits, settings)
    sources = [
        Source(
            n=first_number + index,
            chunk_id=item.hit.chunk_id,
            document_id=item.hit.document_id,
            title=item.hit.title,
            heading=item.hit.heading,
            url=item.hit.url,
            updated_at=item.hit.updated_at,
            text=item.hit.text,
            rrf_score=item.hit.score,
            rerank_score=item.rerank_score,
        )
        for index, item in enumerate(ranked)
    ]
    return Found(
        sources=sources,
        search_ms=int((searched - started) * 1000),
        rerank_ms=int((time.monotonic() - searched) * 1000),
    )


def fit_budget(sources: list[Source], budget_tokens: int) -> list[Source]:
    """The sources that fit in `budget_tokens`, best first, renumbered 1, 2, 3…"""
    kept: list[Source] = []
    used = 0
    for source in sources:
        size = estimate_tokens(source.text) + 30  # the tag and its attributes
        if used + size > budget_tokens:
            continue
        used += size
        kept.append(source)
    first = sources[0].n if sources else 1
    return [replace(source, n=first + index) for index, source in enumerate(kept)]
