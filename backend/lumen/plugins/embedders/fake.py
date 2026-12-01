"""A fake embedder for tests (AGENTS.md: everyday tests use the fake embedder).

Returns fixed unit vectors of `search.embedding_dimensions` numbers, worked out from a
hash of the text: the same text always gives the same vector, no model is loaded.
Queries carry the instruction like real models, so they differ from documents.
"""

from __future__ import annotations

import hashlib
import math
import random

from lumen.plugins.embedders.instructions import query_prefix
from lumen.plugins.registry import register_embedder
from lumen.plugins.types import Embedder


@register_embedder("fake")
class FakeEmbedder(Embedder):
    """Tests only: deterministic vectors, no model."""

    @property
    def dimensions(self) -> int:
        """`search.embedding_dimensions`."""
        return self.settings.search.embedding_dimensions

    def _vector(self, text: str) -> list[float]:
        rng = random.Random(hashlib.sha256(text.encode("utf-8")).digest())  # noqa: S311 (not security)
        values = [rng.gauss(0.0, 1.0) for _ in range(self.dimensions)]
        norm = math.sqrt(sum(v * v for v in values))
        return [v / norm for v in values]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """One fixed vector per text."""
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        """A fixed vector for the question with its instruction."""
        search = self.settings.search
        return self._vector(query_prefix(search.embedding_model, search.query_instruction) + text)
