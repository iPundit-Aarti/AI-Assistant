"""Hosted embeddings through LiteLLM (DESIGN §8.6, §12): OpenAI / Azure OpenAI
`text-embedding-3-*`, AWS Bedrock Titan v2, Cohere and others, always asking for
`search.embedding_dimensions` (1024) numbers.

Credentials come from LiteLLM's standard environment variables (OPENAI_API_KEY,
AZURE_API_KEY…) until the portal stores them encrypted (tasks 2.7, 6.2). Only the
LiteLLM core library is used, never its proxy or enterprise parts (02-REUSE §3.1).
"""

from __future__ import annotations

import os
import time
from typing import Any

from lumen.config import Settings
from lumen.plugins.registry import register_embedder
from lumen.plugins.types import Embedder

BATCH_SIZE = 64  # DESIGN §8.6: 64 for hosted models
ATTEMPTS = 5  # on rate limits: wait 1, 2, 4, 8 s between tries


def _litellm() -> Any:
    """LiteLLM, imported on first use: it takes about 7 s, and most installs embed locally.
    It downloads a price list from the internet when imported, unless told to use its
    built-in copy: offline servers and tests must never call out."""
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm  # noqa: PLC0415

    return litellm


def __getattr__(name: str) -> Any:
    """`RateLimitError` from LiteLLM, loaded lazily like the rest of LiteLLM."""
    if name == "RateLimitError":
        return _litellm().exceptions.RateLimitError
    raise AttributeError(name)


def _embedding(**kwargs: Any) -> Any:
    return _litellm().embedding(**kwargs)


@register_embedder("litellm")
class LiteLLMEmbedder(Embedder):
    """A hosted embedding model (document text leaves the server: customer's choice, A3)."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self._dimensions: int | None = None

    def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        search = self.settings.search
        for attempt in range(ATTEMPTS):
            try:
                arguments: dict[str, Any] = dict(
                    model=search.embedding_model,
                    input=batch,
                    dimensions=search.embedding_dimensions,
                    drop_params=True,  # providers with a fixed size (Cohere) ignore it
                )
                if self.settings._provider_api_key:
                    arguments["api_key"] = self.settings._provider_api_key
                response = _embedding(**arguments)
            except _litellm().exceptions.RateLimitError:
                if attempt == ATTEMPTS - 1:
                    raise
                time.sleep(2**attempt)
                continue
            return [list(item["embedding"]) for item in response["data"]]
        raise AssertionError("unreachable")  # pragma: no cover

    def _embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            vectors += self._embed_batch(texts[start : start + BATCH_SIZE])
        return vectors

    @property
    def dimensions(self) -> int:
        """The model's vector length (asked once with a short text)."""
        if self._dimensions is None:
            self._dimensions = len(self._embed(["dimension check"])[0])
        return self._dimensions

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Vectors for document chunks."""
        return self._embed(list(texts))

    def embed_query(self, text: str) -> list[float]:
        """The vector of a question (hosted models take no instruction)."""
        return self._embed([text])[0]
