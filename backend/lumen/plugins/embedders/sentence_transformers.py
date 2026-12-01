"""Local embeddings on the CPU with sentence-transformers (default, ADR 0001: harrier).

The model loads once per process, in its own number format (bfloat16 for harrier,
which ADR 0001 measured as faster than float32), with `models.cpu_threads` threads.
Model files come from `models.cache_path/hf` when `lumen init` downloaded them there,
otherwise from the usual Hugging Face cache.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from lumen.plugins.embedders.instructions import query_prefix
from lumen.plugins.registry import register_embedder
from lumen.plugins.types import Embedder

BATCH_SIZE = 32  # DESIGN §8.6: batches of 32 texts on CPU
MAX_TOKENS = 1024  # chunks are at most 800 tokens, plus title and heading


@lru_cache(maxsize=2)
def load_model(name: str, threads: int, cache_folder: str | None) -> Any:
    """Load a sentence-transformers model once per process."""
    import torch  # noqa: PLC0415 (heavy: only when the model is needed)
    from sentence_transformers import SentenceTransformer  # noqa: PLC0415

    torch.set_num_threads(threads)
    model = SentenceTransformer(name, device="cpu", cache_folder=cache_folder)
    model.max_seq_length = min(model.max_seq_length or MAX_TOKENS, MAX_TOKENS)
    return model


def _as_lists(vectors: Any) -> list[list[float]]:
    return [row.tolist() if hasattr(row, "tolist") else [float(x) for x in row] for row in vectors]


@register_embedder("sentence_transformers")
class SentenceTransformersEmbedder(Embedder):
    """An open model on this server's CPU (no text leaves the machine)."""

    def _model(self) -> Any:
        folder = self.settings.models.cache_path / "hf"
        return load_model(
            self.settings.search.embedding_model,
            self.settings.models.cpu_threads,
            str(folder) if folder.is_dir() else None,
        )

    def _encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = self._model().encode(
            texts,
            batch_size=BATCH_SIZE,
            normalize_embeddings=True,
            prompt="",  # our own instruction only; never a prompt saved with the model
            show_progress_bar=False,
        )
        return _as_lists(vectors)

    @property
    def dimensions(self) -> int:
        """The model's vector length."""
        model = self._model()
        size = (
            getattr(model, "get_embedding_dimension", None)
            or model.get_sentence_embedding_dimension
        )
        return int(size())

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Vectors for document chunks (no instruction)."""
        return self._encode(list(texts))

    def embed_query(self, text: str) -> list[float]:
        """The vector of a question, with the model's query instruction in front."""
        search = self.settings.search
        return self._encode(
            [query_prefix(search.embedding_model, search.query_instruction) + text]
        )[0]
