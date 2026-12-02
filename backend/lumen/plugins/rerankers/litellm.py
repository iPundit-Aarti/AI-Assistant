"""A hosted reranker through LiteLLM's core library (for example Cohere
`cohere/rerank-v3.5`), DESIGN §2.1. Hosted rerankers already return 0-1 relevance
scores. Credentials come from LiteLLM's standard environment variables until the portal
stores them encrypted (as for hosted embeddings, task 1.7)."""

from __future__ import annotations

import os
from typing import Any

from lumen.plugins.registry import register_reranker
from lumen.plugins.types import Reranker


@register_reranker("litellm")
class LiteLLMReranker(Reranker):
    """Sends the question and passages to the hosted model."""

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        """One score 0-1 per passage, in the passages' order."""
        if not passages:
            return []
        # Slow import, only when used; its built-in price list, never a download (offline
        # servers and tests must not call out), as for the hosted embedder.
        os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
        import litellm  # noqa: PLC0415

        arguments: dict[str, Any] = dict(
            model=self.settings.search.reranker_model,
            query=query,
            documents=passages,
            top_n=len(passages),
        )
        if self.settings._provider_api_key:
            arguments["api_key"] = self.settings._provider_api_key
        response: Any = litellm.rerank(**arguments)
        results = response["results"] if isinstance(response, dict) else response.results
        scores = [0.0] * len(passages)
        for result in results:
            item = result if isinstance(result, dict) else result.model_dump()
            scores[int(item["index"])] = float(item["relevance_score"])
        return scores
