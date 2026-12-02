"""One search from start to end, for `lumen search` (and later the chat): embed the
question, run hybrid search as the given principals, check the results again (lock 3),
rerank, and say why each result was visible."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import asyncpg

from lumen.access.decide import explain_access
from lumen.access.filters import check_visible, visible_chunks, why_visible
from lumen.access.session import user_session
from lumen.config import Settings
from lumen.db.health import dsn_for
from lumen.plugins.registry import make_reranker, start_embedder
from lumen.search.hybrid import hybrid_search
from lumen.search.rerank import Ranked, rerank_hits


@dataclass(frozen=True)
class Result:
    """One source shown to the person."""

    ranked: Ranked
    visible_because: list[str]  # the person's principals that match the chunk's access
    access_from: str  # where the document's access comes from (§6.3)


async def search(settings: Settings, question: str, principals: list[str]) -> list[Result]:
    """The best sources for `question` that someone with `principals` may read."""
    visible = visible_chunks(principals)
    embedder = await asyncio.to_thread(start_embedder, settings)
    vector = await asyncio.to_thread(embedder.embed_query, question)
    # lumen_app: the login for answering people (DESIGN §5.6).
    conn = await asyncpg.connect(dsn_for(settings.database.url, settings))
    try:
        async with user_session(conn, visible.param):
            hits = await hybrid_search(
                conn, vector, question, visible, language=settings.search.language
            )
            check_visible((hit.access for hit in hits), visible.param)
            reasons = {
                document_id: await explain_access(conn, document_id)
                for document_id in {hit.document_id for hit in hits}
            }
    finally:
        await conn.close()
    reranker = make_reranker(settings)
    ranked = await asyncio.to_thread(rerank_hits, reranker, question, hits, settings)
    return [
        Result(item, why_visible(item.hit.access, visible.param), reasons[item.hit.document_id])
        for item in ranked
    ]
