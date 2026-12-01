"""Embedders (task 1.7 Check, DESIGN §8.6, ADR 0001).

Everyday tests use fakes; the real local model runs in one slow test marked `models`.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from lumen.config import Settings
from lumen.plugins import registry
from lumen.plugins.embedders import litellm as litellm_module
from lumen.plugins.embedders import sentence_transformers as st_module
from lumen.plugins.embedders.fake import FakeEmbedder
from lumen.plugins.embedders.instructions import query_prefix
from lumen.plugins.embedders.litellm import LiteLLMEmbedder
from lumen.plugins.embedders.ollama import OllamaEmbedder
from lumen.plugins.embedders.sentence_transformers import SentenceTransformersEmbedder
from lumen.plugins.registry import EmbeddingDimensionError, start_embedder

TASK = "Given a question from an employee, retrieve company documents that answer it"
HARRIER_PREFIX = f"Instruct: {TASK}\nQuery: "


def settings(**search: object) -> Settings:
    return Settings.model_validate({"search": search})


# --- fakes standing in for the real libraries ---------------------------------------------


class FakeModel:
    """Stands in for a SentenceTransformer: records what it was asked to encode."""

    def __init__(self, dims: int = 1024) -> None:
        self.dims = dims
        self.calls: list[dict[str, Any]] = []

    def get_embedding_dimension(self) -> int:
        return self.dims

    def encode(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
        self.calls.append({"texts": list(texts), **kwargs})
        return [[0.0] * self.dims for _ in texts]


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    model = FakeModel()
    monkeypatch.setattr(st_module, "load_model", lambda *args: model)
    return model


def ollama_client(seen: list[dict[str, Any]], dims: int = 1024) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"url": str(request.url), **body})
        return httpx.Response(200, json={"embeddings": [[0.1] * dims for _ in body["input"]]})

    return httpx.Client(transport=httpx.MockTransport(handler))


# --- The Check: the instruction goes on queries, never on documents ------------------------


def test_check_sentence_transformers_instruction_on_queries_only(fake_model: FakeModel) -> None:
    embedder = SentenceTransformersEmbedder(Settings())
    embedder.embed_documents(["Hotel limit is 140 EUR."])
    embedder.embed_query("What is the hotel limit?")
    documents, query = fake_model.calls
    assert documents["texts"] == ["Hotel limit is 140 EUR."]
    assert query["texts"] == [HARRIER_PREFIX + "What is the hotel limit?"]
    # sentence-transformers must not add its own prompt on top of ours
    assert documents["prompt"] == "" and query["prompt"] == ""


def test_check_ollama_instruction_on_queries_only() -> None:
    seen: list[dict[str, Any]] = []
    embedder = OllamaEmbedder(settings(embedder="ollama", embedding_model="qwen3-embedding:0.6b"))
    embedder.client = ollama_client(seen)
    embedder.embed_documents(["Hotel limit is 140 EUR."])
    embedder.embed_query("What is the hotel limit?")
    assert seen[0]["input"] == ["Hotel limit is 140 EUR."]
    assert seen[1]["input"] == [f"Instruct: {TASK}\nQuery:What is the hotel limit?"]
    assert seen[0]["model"] == "qwen3-embedding:0.6b"
    assert seen[0]["url"].endswith("/api/embed")


def test_check_litellm_has_no_instruction_and_asks_for_1024(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    def fake_embedding(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {"data": [{"embedding": [0.0] * 1024} for _ in kwargs["input"]]}

    monkeypatch.setattr(litellm_module, "_embedding", fake_embedding)
    embedder = LiteLLMEmbedder(
        settings(embedder="litellm", embedding_model="text-embedding-3-small")
    )
    embedder.embed_documents(["Hotel limit is 140 EUR."])
    embedder.embed_query("What is the hotel limit?")
    assert calls[0]["input"] == ["Hotel limit is 140 EUR."]
    assert calls[1]["input"] == ["What is the hotel limit?"]  # hosted models take no instruction
    assert all(call["dimensions"] == 1024 for call in calls)


@pytest.mark.parametrize(
    ("model", "prefix"),
    [
        ("microsoft/harrier-oss-v1-0.6b", HARRIER_PREFIX),
        ("Qwen/Qwen3-Embedding-0.6B", f"Instruct: {TASK}\nQuery:"),
        ("qwen3-embedding:0.6b", f"Instruct: {TASK}\nQuery:"),
        ("BAAI/bge-m3", ""),
        ("bge-m3", ""),
        ("text-embedding-3-small", ""),
        ("azure/my-embedding-deployment", ""),
    ],
)
def test_query_prefix_per_model(model: str, prefix: str) -> None:
    assert query_prefix(model, TASK) == prefix


def test_empty_instruction_means_no_prefix() -> None:
    assert query_prefix("microsoft/harrier-oss-v1-0.6b", "") == ""


# --- The Check: 1024 numbers per text ------------------------------------------------------


def test_check_every_embedder_returns_1024_numbers(
    fake_model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        litellm_module,
        "_embedding",
        lambda **kw: {"data": [{"embedding": [0.0] * 1024} for _ in kw["input"]]},
    )
    ollama = OllamaEmbedder(settings(embedder="ollama", embedding_model="bge-m3"))
    ollama.client = ollama_client([])
    embedders = [
        SentenceTransformersEmbedder(Settings()),
        ollama,
        LiteLLMEmbedder(settings(embedder="litellm", embedding_model="text-embedding-3-small")),
        FakeEmbedder(Settings()),
    ]
    for embedder in embedders:
        vectors = embedder.embed_documents(["one", "two"])
        assert [len(v) for v in vectors] == [1024, 1024], type(embedder).__name__
        assert len(embedder.embed_query("three")) == 1024
        assert embedder.dimensions == 1024


# --- The Check: wrong dimensions give a clear start-up error --------------------------------


def test_check_wrong_dimensions_fail_at_start_up(monkeypatch: pytest.MonkeyPatch) -> None:
    registry.load_plugins()
    monkeypatch.setattr(st_module, "load_model", lambda *args: FakeModel(dims=768))
    with pytest.raises(EmbeddingDimensionError) as error:
        start_embedder(Settings())
    message = str(error.value)
    assert "768" in message and "1024" in message
    assert "search.embedding_dimensions" in message
    assert "microsoft/harrier-oss-v1-0.6b" in message


def test_right_dimensions_start(fake_model: FakeModel) -> None:
    registry.load_plugins()
    embedder = start_embedder(Settings())
    assert isinstance(embedder, SentenceTransformersEmbedder)


# --- The Check: in CI a fake embedder returns fixed vectors ---------------------------------


def test_check_fake_embedder_returns_fixed_vectors() -> None:
    fake = FakeEmbedder(Settings())
    first = fake.embed_documents(["Hotel limit is 140 EUR."])[0]
    again = FakeEmbedder(Settings()).embed_documents(["Hotel limit is 140 EUR."])[0]
    other = fake.embed_documents(["Something else"])[0]
    assert first == again  # fixed: the same text always gives the same vector
    assert first != other
    assert math.isclose(math.sqrt(sum(x * x for x in first)), 1.0, rel_tol=1e-6)
    assert fake.embed_query("Hotel limit is 140 EUR.") != first  # queries carry the instruction


def test_fake_embedder_is_registered_and_selectable() -> None:
    registry.load_plugins()
    assert {"sentence_transformers", "ollama", "litellm", "fake"} <= set(registry.EMBEDDERS.names())
    assert isinstance(start_embedder(settings(embedder="fake")), FakeEmbedder)


# --- Batching, threads, retries ----------------------------------------------------------


def test_sentence_transformers_batches_of_32_and_normalises(fake_model: FakeModel) -> None:
    SentenceTransformersEmbedder(Settings()).embed_documents(["x"] * 70)
    call = fake_model.calls[0]
    assert call["batch_size"] == 32
    assert call["normalize_embeddings"] is True


def test_sentence_transformers_loads_with_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[tuple[Any, ...]] = []
    monkeypatch.setattr(st_module, "load_model", lambda *args: seen.append(args) or FakeModel())
    (tmp_path / "hf").mkdir()
    embedder = SentenceTransformersEmbedder(
        Settings.model_validate({"models": {"cache_path": str(tmp_path), "cpu_threads": 3}})
    )
    embedder.embed_query("x")
    assert seen == [("microsoft/harrier-oss-v1-0.6b", 3, str(tmp_path / "hf"))]


def test_litellm_batches_of_64(monkeypatch: pytest.MonkeyPatch) -> None:
    sizes: list[int] = []

    def fake_embedding(**kw: Any) -> dict[str, Any]:
        sizes.append(len(kw["input"]))
        return {"data": [{"embedding": [0.0] * 1024} for _ in kw["input"]]}

    monkeypatch.setattr(litellm_module, "_embedding", fake_embedding)
    LiteLLMEmbedder(
        settings(embedder="litellm", embedding_model="text-embedding-3-small")
    ).embed_documents(["x"] * 100)
    assert sizes == [64, 36]


def test_litellm_retries_on_rate_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[int] = []

    def flaky(**kw: Any) -> dict[str, Any]:
        attempts.append(1)
        if len(attempts) < 3:
            raise litellm_module.RateLimitError("slow down", "openai", "text-embedding-3-small")
        return {"data": [{"embedding": [0.0] * 1024} for _ in kw["input"]]}

    monkeypatch.setattr(litellm_module, "_embedding", flaky)
    monkeypatch.setattr(litellm_module.time, "sleep", lambda seconds: None)
    vectors = LiteLLMEmbedder(
        settings(embedder="litellm", embedding_model="text-embedding-3-small")
    ).embed_documents(["x"])
    assert len(attempts) == 3 and len(vectors) == 1


def test_litellm_gives_up_after_several_rate_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    def always_limited(**kw: Any) -> dict[str, Any]:
        raise litellm_module.RateLimitError("slow down", "openai", "text-embedding-3-small")

    monkeypatch.setattr(litellm_module, "_embedding", always_limited)
    monkeypatch.setattr(litellm_module.time, "sleep", lambda seconds: None)
    with pytest.raises(litellm_module.RateLimitError):
        LiteLLMEmbedder(
            settings(embedder="litellm", embedding_model="text-embedding-3-small")
        ).embed_documents(["x"])


def test_ollama_address_from_ollama_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_HOST", "http://ollama.internal:11434")
    seen: list[dict[str, Any]] = []
    embedder = OllamaEmbedder(settings(embedder="ollama", embedding_model="bge-m3"))
    embedder.client = ollama_client(seen)
    embedder.embed_documents(["x"])
    assert seen[0]["url"] == "http://ollama.internal:11434/api/embed"


# --- 02-REUSE: LiteLLM core only, never its proxy or enterprise parts --------------------


def test_lumen_never_imports_litellm_proxy_or_enterprise_code() -> None:
    source = Path(__file__).parents[2] / "lumen"
    offenders = [
        str(path.relative_to(source))
        for path in source.rglob("*.py")
        if re.search(
            r"(from|import)\s+litellm\.(proxy|enterprise)|litellm_enterprise",
            path.read_text(encoding="utf-8"),
        )
    ]
    assert offenders == []


# --- The Check: the real local model (slow) ----------------------------------------------


@pytest.mark.models
def test_real_harrier_model() -> None:
    embedder = start_embedder(Settings())
    documents = embedder.embed_documents(
        ["The hotel limit is 140 EUR per night.", "Laptops are replaced every four years."]
    )
    query = embedder.embed_query("How much can I spend on a hotel?")
    assert [len(v) for v in documents] == [1024, 1024] and len(query) == 1024
    score = [sum(a * b for a, b in zip(query, doc, strict=True)) for doc in documents]
    assert score[0] > score[1]  # the hotel document is closer to the hotel question


def test_loading_plugins_does_not_import_litellm() -> None:
    """LiteLLM takes about 7 s to import: only the hosted embedder may load it, on first use."""
    import subprocess  # noqa: PLC0415, S404
    import sys  # noqa: PLC0415

    code = (
        "import sys; from lumen.plugins import registry; registry.load_plugins(); "
        "print('litellm' in sys.modules)"
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "False"
