"""No reranking (the default on CPU, ADR 0001 D2): the hybrid search's RRF order stays."""

from __future__ import annotations

from typing import ClassVar

from lumen.plugins.registry import register_reranker
from lumen.plugins.types import Reranker


@register_reranker("none")
class NoReranker(Reranker):
    """Keeps the order it is given."""

    reorders: ClassVar[bool] = False

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        """Every passage scores 1.0, so nothing is dropped or moved."""
        return [1.0] * len(passages)
