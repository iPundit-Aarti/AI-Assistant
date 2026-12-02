"""A cross-encoder reranker on this server's CPU (sentence-transformers), for example
`cross-encoder/ms-marco-MiniLM-L6-v2` (fast, English) or `BAAI/bge-reranker-v2-m3`.

Scores are the model's raw output passed through a sigmoid (DESIGN §10.3), so every
model gives 0-1 and `search.min_rerank_score` means the same thing. Model files come
from `models.cache_path/hf` when `lumen init` downloaded them there.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

from lumen.plugins.registry import register_reranker
from lumen.plugins.types import Reranker

MAX_TOKENS = 512  # question + one passage
BATCH_SIZE = 20  # §10.3 reranks 20 passages: one batch


@lru_cache(maxsize=2)
def load_model(name: str, threads: int, cache_folder: str | None) -> Any:
    """Load a cross-encoder once per process."""
    import torch  # noqa: PLC0415 (heavy: only when reranking is switched on)
    from sentence_transformers import CrossEncoder  # noqa: PLC0415

    torch.set_num_threads(threads)
    return CrossEncoder(name, device="cpu", max_length=MAX_TOKENS, cache_folder=cache_folder)


def sigmoid(value: float) -> float:
    """1 / (1 + e^-value), without overflow for large negative values."""
    if value < 0:
        exp = math.exp(value)
        return exp / (1 + exp)
    return 1 / (1 + math.exp(-value))


@register_reranker("sentence_transformers")
class CrossEncoderReranker(Reranker):
    """Reads the question and each passage together (slower than embeddings, sharper)."""

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        """One score 0-1 per passage, in the passages' order."""
        if not passages:
            return []
        import torch  # noqa: PLC0415

        folder = self.settings.models.cache_path / "hf"
        model = load_model(
            self.settings.search.reranker_model,
            self.settings.models.cpu_threads,
            str(folder) if folder.is_dir() else None,
        )
        raw = model.predict(
            [(query, passage) for passage in passages],
            batch_size=BATCH_SIZE,
            activation_fn=torch.nn.Identity(),  # raw scores: the sigmoid is ours
            show_progress_bar=False,
        )
        return [sigmoid(float(value)) for value in raw]
