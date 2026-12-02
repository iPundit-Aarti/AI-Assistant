"""Reranking and choosing sources (DESIGN §10.3): rerank the top `search.rerank_top`
results, drop those scoring below `search.min_rerank_score`, keep at most
`search.max_sources`. With the reranker off (`none`, ADR 0001 D2) the RRF order is kept.

The token budget and adding neighbouring chunks (§10.3, bullets 2-3) depend on the chat
model's context window and come with answering (phase 5).
"""

from __future__ import annotations

from dataclasses import dataclass

from lumen.config import Settings
from lumen.plugins.types import Reranker
from lumen.search.hybrid import Hit


@dataclass(frozen=True)
class Ranked:
    """A search hit with its reranker score (0-1; None when reranking is off)."""

    hit: Hit
    rerank_score: float | None


def passage_text(hit: Hit) -> str:
    """What the reranker reads: title, heading path and text (as embedded, §8.5)."""
    return f"{hit.title}\n{hit.heading or ''}\n\n{hit.text}"


def rerank_hits(
    reranker: Reranker, query: str, hits: list[Hit], settings: Settings
) -> list[Ranked]:
    """The sources to show, best first."""
    search = settings.search
    top = hits[: search.rerank_top]
    if not reranker.reorders:
        return [Ranked(hit, None) for hit in top[: search.max_sources]]
    scores = reranker.rerank(query, [passage_text(hit) for hit in top]) if top else []
    ranked = sorted(
        (Ranked(hit, score) for hit, score in zip(top, scores, strict=True)),
        key=lambda item: -(item.rerank_score or 0.0),
    )
    kept = [item for item in ranked if (item.rerank_score or 0.0) >= search.min_rerank_score]
    return kept[: search.max_sources]
