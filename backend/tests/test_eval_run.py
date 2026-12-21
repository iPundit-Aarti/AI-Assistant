"""Task 5.7: the reference test set and the scores of `eval/run.py`."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from eval.run import (
    EmbeddingCache,
    GatewayJudge,
    citation_accuracy,
    faithfulness,
    first_hit_within,
    load_dataset,
    summarise,
)
from lumen.llm.types import Profile


def test_reference_dataset_has_documents_questions_and_sources() -> None:
    documents, questions = load_dataset("reference")
    ids = {d["id"] for d in documents}
    assert len(documents) >= 200
    assert len(questions) >= 100
    assert len({q["id"] for q in questions}) == len(questions)
    for question in questions:
        assert question["expected_docs"], question["id"]
        assert set(question["expected_docs"]) <= ids, question["id"]
    sources = Path(__file__).resolve().parents[2] / "eval/datasets/reference/SOURCES.md"
    assert "License" in sources.read_text(encoding="utf-8")


def test_right_source_in_top_k() -> None:
    ranked = ["a", "b", "c", "d"]
    assert first_hit_within(ranked, {"c"}, 3)
    assert not first_hit_within(ranked, {"d"}, 3)
    assert not first_hit_within([], {"a"}, 8)


def test_citation_accuracy() -> None:
    assert citation_accuracy(["a", "a", "b"], {"a"}) == 2 / 3
    assert citation_accuracy(["a"], {"a", "x"}) == 1.0
    assert citation_accuracy([], {"a"}) == 0.0  # an answer that cites nothing scores 0


def test_summarise_skips_missing_scores() -> None:
    rows: list[dict[str, Any]] = [
        {"top8": True, "faithfulness": 1.0, "citation_accuracy": 1.0},
        {"top8": False, "faithfulness": None, "citation_accuracy": 0.0},
        {"top8": True, "faithfulness": 0.5, "citation_accuracy": None},
    ]
    summary = summarise(rows)
    assert summary["top8"] == 2 / 3
    assert summary["faithfulness"] == 0.75
    assert summary["citation_accuracy"] == 0.5
    assert (
        summarise([{"top8": True, "faithfulness": None, "citation_accuracy": None}])["faithfulness"]
        is None
    )


def test_embedding_cache_reuses_vectors(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def embed(texts: list[str]) -> list[list[float]]:
        calls.append(texts)
        return [[float(len(t))] for t in texts]

    cache = EmbeddingCache(tmp_path / "cache.jsonl")
    assert cache.embed(["ab", "c"], embed) == [[2.0], [1.0]]
    again = EmbeddingCache(tmp_path / "cache.jsonl")
    assert again.embed(["c", "xyz"], embed) == [[1.0], [3.0]]
    assert calls == [["ab", "c"], ["xyz"]]
    assert all(json.loads(line) for line in (tmp_path / "cache.jsonl").read_text().splitlines())


class _FakeGateway:
    """Answers Ragas' two steps: split into statements, then judge each one."""

    def __init__(self, verdicts: list[int]) -> None:
        self.verdicts = verdicts
        self.models: list[str] = []

    async def complete_json(self, profile: Profile, prompt: str, schema: type[BaseModel]) -> Any:
        self.models.append(profile.helper_model)
        if schema.__name__ == "StatementGeneratorOutput":
            return schema.model_validate({"statements": ["s1", "s2"]})
        statements = [
            {"statement": f"s{i + 1}", "reason": "r", "verdict": v}
            for i, v in enumerate(self.verdicts)
        ]
        return schema.model_validate({"statements": statements})


def _profile() -> Profile:
    return Profile(
        id=uuid.uuid4(),
        name="default",
        chat_model="ollama/qwen3:8b",
        fallback_models=[],
        helper_model="ollama/small",
        vision_model=None,
        temperature=0.2,
        max_answer_tokens=800,
        capabilities={},
        is_default=True,
    )


async def test_faithfulness_uses_ragas_with_lumens_chat_model() -> None:
    gateway = _FakeGateway([1, 0])
    judge = GatewayJudge(gateway, _profile())  # type: ignore[arg-type]
    score = await faithfulness(judge, "q?", "Answer one. Answer two.", ["context"])
    assert score == 0.5
    assert set(gateway.models) == {"ollama/qwen3:8b"}  # the judge is the chat model


async def test_faithfulness_is_none_when_the_judge_fails() -> None:
    class Broken(_FakeGateway):
        async def complete_json(self, profile: Profile, prompt: str, schema: Any) -> Any:
            raise RuntimeError("model down")

    judge = GatewayJudge(Broken([]), _profile())  # type: ignore[arg-type]
    assert await faithfulness(judge, "q?", "An answer.", ["context"]) is None
