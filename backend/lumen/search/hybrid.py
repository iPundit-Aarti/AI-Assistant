"""Hybrid search (DESIGN §10.2): a vector search and a keyword search, each limited to
the chunks the person may read, combined with Reciprocal Rank Fusion (each result
scores 1 / (60 + rank) in each list, and the scores are added).

Run it inside `lumen.db.session.user_session(...)`: it sets `hnsw.*` with SET LOCAL, which needs a
transaction, and the session tells Postgres who is asking.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg

from lumen.access.filters import Visible

RRF_K = 60
PER_LIST = 40  # results taken from each of the two searches
LIMIT = 20  # results after fusion (the reranker's input, §10.3)


@dataclass(frozen=True)
class Hit:
    """One chunk found by hybrid search."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    external_id: str
    heading: str | None
    page: int | None
    position: int
    text: str
    access: list[str]
    score: float  # RRF score
    vector_rank: int | None  # 1 = closest; None = not in the vector list
    keyword_rank: int | None  # 1 = best keyword match; None = no keyword match
    url: str | None = None  # the document's link, for citations
    updated_at: datetime | None = None  # when the source last changed it


def _vector_text(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.6g}" for value in vector) + "]"


async def hybrid_search(
    conn: asyncpg.Connection,
    query_vector: list[float],
    query_text: str,
    visible: Visible,
    *,
    language: str,
    limit: int = LIMIT,
    per_list: int = PER_LIST,
) -> list[Hit]:
    """The best `limit` chunks for the question that `visible` allows, best first."""
    # pgvector >= 0.8: keep scanning the HNSW index when the access filter removes rows.
    await conn.execute("SET LOCAL hnsw.ef_search = 100")
    await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
    rows = await conn.fetch(
        # Only the access condition from `visible_chunks` (a checked column and a parameter
        # number) and a constant are put into the text; every value is a parameter.
        f"""
        WITH vector_hits AS (
          SELECT id, row_number() OVER (ORDER BY embedding <=> $1::halfvec) AS rank
          FROM chunks
          WHERE {visible.sql("access", 3)} AND embedding IS NOT NULL
          ORDER BY embedding <=> $1::halfvec
          LIMIT $5
        ),
        keyword_hits AS (
          SELECT id, row_number() OVER (ORDER BY ts_rank_cd(search_text, q) DESC) AS rank
          FROM chunks, websearch_to_tsquery($4::regconfig, $2) q
          WHERE {visible.sql("access", 3)} AND search_text @@ q
          ORDER BY ts_rank_cd(search_text, q) DESC
          LIMIT $5
        ),
        fused AS (
          SELECT id,
                 sum(1.0 / ({RRF_K} + rank)) AS score,
                 max(rank) FILTER (WHERE list = 'vector') AS vector_rank,
                 max(rank) FILTER (WHERE list = 'keyword') AS keyword_rank
          FROM (SELECT id, rank, 'vector' AS list FROM vector_hits
                UNION ALL
                SELECT id, rank, 'keyword' AS list FROM keyword_hits) both_lists
          GROUP BY id
          ORDER BY score DESC
          LIMIT $6
        )
        SELECT f.score, f.vector_rank, f.keyword_rank,
               c.id AS chunk_id, c.document_id, c.heading, c.page, c.position, c.text,
               c.access, d.title, d.external_id, d.url, d.source_updated_at
        FROM fused f
        JOIN chunks c ON c.id = f.id
        JOIN documents d ON d.id = c.document_id
        ORDER BY f.score DESC, c.id
        """,  # noqa: S608
        _vector_text(query_vector),
        query_text,
        visible.param,
        language,
        per_list,
        limit,
    )
    return [
        Hit(
            chunk_id=row["chunk_id"],
            document_id=row["document_id"],
            title=row["title"],
            external_id=row["external_id"],
            heading=row["heading"],
            page=row["page"],
            position=row["position"],
            text=row["text"],
            access=list(row["access"]),
            score=float(row["score"]),
            vector_rank=row["vector_rank"],
            keyword_rank=row["keyword_rank"],
            url=row["url"],
            updated_at=row["source_updated_at"],
        )
        for row in rows
    ]
