"""Embeddings from a local Ollama server (for example `qwen3-embedding:0.6b`, `bge-m3`).

The address comes from OLLAMA_HOST (Ollama's own setting), default
http://127.0.0.1:11434. Uses Ollama's /api/embed endpoint.
"""

from __future__ import annotations

import os

import httpx

from lumen.config import Settings
from lumen.plugins.embedders.instructions import query_prefix
from lumen.plugins.registry import register_embedder
from lumen.plugins.types import Embedder

DEFAULT_HOST = "http://127.0.0.1:11434"
BATCH_SIZE = 32


def ollama_url() -> str:
    """Ollama's base address from OLLAMA_HOST (which may leave out the scheme)."""
    host = os.environ.get("OLLAMA_HOST", DEFAULT_HOST).strip().rstrip("/")
    return host if host.startswith(("http://", "https://")) else f"http://{host}"


@register_embedder("ollama")
class OllamaEmbedder(Embedder):
    """A model served by Ollama on this machine or the local network."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.client = httpx.Client(timeout=120)
        self._dimensions: int | None = None

    def _embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            response = self.client.post(
                f"{ollama_url()}/api/embed",
                json={
                    "model": self.settings.search.embedding_model,
                    "input": texts[start : start + BATCH_SIZE],
                },
            )
            response.raise_for_status()
            vectors += response.json()["embeddings"]
        return vectors

    @property
    def dimensions(self) -> int:
        """The model's vector length (asked once with a short text)."""
        if self._dimensions is None:
            self._dimensions = len(self._embed(["dimension check"])[0])
        return self._dimensions

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Vectors for document chunks (no instruction)."""
        return self._embed(list(texts))

    def embed_query(self, text: str) -> list[float]:
        """The vector of a question, with the model's query instruction in front."""
        search = self.settings.search
        return self._embed([query_prefix(search.embedding_model, search.query_instruction) + text])[
            0
        ]
