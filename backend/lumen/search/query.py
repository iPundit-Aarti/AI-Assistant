"""One search from start to end, for `lumen search` (and later the chat): embed the
question, run hybrid search as the given principals, check the results again (lock 3),
rerank, and say why each result was visible."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import asyncpg

from lumen.access.decide import explain_access
from lumen.access.filters import check_visible, visible_chunks, why_visible
from lumen.config import Settings
from lumen.db.health import dsn_for
from lumen.db.session import admin_session, user_session
from lumen.plugins.registry import make_reranker, start_embedder
from lumen.runtime_settings import load_runtime_settings
from lumen.search.hybrid import hybrid_search
from lumen.search.rerank import Ranked, rerank_hits


@dataclass(frozen=True)
class Result:
    """One source shown to the person."""

    ranked: Ranked
    visible_because: list[str]  # the person's principals that match the chunk's access
    access_from: str  # where the document's access comes from (§6.3)


async def search(
    settings: Settings, question: str, principals: list[str], *, admin: bool = False
) -> list[Result]:
    """The best sources for `question` that someone with `principals` may read."""
    visible = visible_chunks(principals, admin=admin)
    # Admin search uses the admin role; all other search uses the user-facing app role.
    database_url = settings.database.admin_url if admin else settings.database.url
    conn = await asyncpg.connect(dsn_for(database_url, settings))
    try:
        settings = await load_runtime_settings(conn, settings)
        embedder = await asyncio.to_thread(start_embedder, settings)
        vector = await asyncio.to_thread(embedder.embed_query, question)
        # Lock 2: a person's search runs in their user session (row-level security on
        # lumen_app); an admin search runs as lumen_admin, which sees every row.
        session = admin_session(conn) if admin else user_session(conn, visible.principals)
        async with session:
            hits = await hybrid_search(
                conn, vector, question, visible, language=settings.search.language
            )
            if not admin:
                check_visible((hit.access for hit in hits), visible.principals)
            reasons = {
                document_id: await explain_access(conn, document_id)
                for document_id in {hit.document_id for hit in hits}
            }
    finally:
        await conn.close()
    reranker = make_reranker(settings)
    ranked = await asyncio.to_thread(rerank_hits, reranker, question, hits, settings)
    return [
        Result(
            item,
            why_visible(item.hit.access, visible.principals),
            reasons[item.hit.document_id],
        )
        for item in ranked
    ]
