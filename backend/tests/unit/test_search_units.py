"""Search pieces that need no database (task 1.11): the access filter (DESIGN §6.4
locks 1 and 3), the reranking rules (§10.3) and the reranker plugins."""

from __future__ import annotations

import math
import uuid
from typing import Any

import pytest

from lumen.access.decide import Rule, access_reason
from lumen.access.filters import AccessViolation, check_visible, visible_chunks, why_visible
from lumen.access.principals import PrincipalError
from lumen.config import Settings
from lumen.plugins import registry
from lumen.plugins.types import Reranker
from lumen.search.hybrid import Hit
from lumen.search.rerank import rerank_hits


def hit(text: str, rank: int) -> Hit:
    return Hit(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        title=f"Doc {rank}",
        external_id=f"doc{rank}",
        heading=None,
        page=None,
        position=0,
        text=text,
        access=["everyone"],
        score=1 / (60 + rank),
        vector_rank=rank,
        keyword_rank=None,
    )


# The access filter: the only place access conditions are written.


def test_visible_chunks_writes_the_overlap_condition() -> None:
    visible = visible_chunks(["role:finance", "everyone", "everyone"])
    assert visible.sql("c.access", 3) == "c.access && $3::text[]"
    assert visible.param == ["everyone", "role:finance"]


def test_no_principals_match_nothing() -> None:
    assert visible_chunks([]).param == []  # `access && '{}'` is never true


def test_admin_search_can_include_indexed_chunks_without_access_principals() -> None:
    visible = visible_chunks([], admin=True)
    assert visible.sql("c.access", 3) == "($3::text[] IS NULL OR c.access && $3::text[])"
    assert visible.param is None


def test_bad_principals_and_column_names_are_refused() -> None:
    with pytest.raises(PrincipalError, match="not a valid principal"):
        visible_chunks(["finance"])
    with pytest.raises(ValueError, match="column"):
        visible_chunks(["everyone"]).sql("access; DROP TABLE chunks", 1)


def test_check_visible_raises_for_a_chunk_the_person_may_not_see() -> None:
    check_visible([["everyone"], ["role:hr", "everyone"]], ["everyone"])
    with pytest.raises(AccessViolation):
        check_visible([["everyone"], ["role:finance"]], ["everyone"])


def test_why_visible_names_the_matching_principals() -> None:
    assert why_visible(["role:finance", "role:hr"], ["everyone", "role:hr"]) == ["role:hr"]


def test_access_reason_names_where_access_came_from() -> None:
    rules = [Rule("/HR/", ("role:hr",)), Rule("/HR/Pay/", ("role:payroll",))]
    common: dict[str, Any] = {"access_mode": "portal_roles", "default_access": ["everyone"]}
    assert access_reason(override=["user:x"], rules=rules, path="/HR/a", **common) == (
        "set on this document"
    )
    assert access_reason(override=None, rules=rules, path="/HR/Pay/b", **common) == (
        "rule /HR/Pay/"
    )
    assert access_reason(override=None, rules=rules, path="/Other", **common) == (
        "the source's default access"
    )
    assert (
        access_reason(
            override=None,
            rules=rules,
            path="/HR/a",
            access_mode="source_permissions",
            default_access=[],
        )
        == "source permissions"
    )


# Reranking (§10.3): top `rerank_top`, scores 0-1, drop below `min_rerank_score`,
# keep at most `max_sources`.


class ScriptedReranker(Reranker):
    """Scores passages by how often the word 'hotel' appears."""

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        return [min(1.0, p.count("hotel") / 3) for p in passages]


def test_reranking_reorders_drops_low_scores_and_keeps_max_sources() -> None:
    settings = Settings.model_validate(
        {"search": {"rerank_top": 4, "min_rerank_score": 0.2, "max_sources": 2}}
    )
    hits = [
        hit("canteen", 1),
        hit("hotel", 2),
        hit("hotel hotel hotel", 3),
        hit("hotel hotel", 4),
        hit("hotel hotel hotel hotel", 5),  # outside rerank_top: never considered
    ]
    ranked = rerank_hits(ScriptedReranker(settings), "hotels?", hits, settings)
    assert [r.hit.title for r in ranked] == ["Doc 3", "Doc 4"]
    assert [round(r.rerank_score or 0, 2) for r in ranked] == [1.0, 0.67]


def test_without_a_reranker_the_rrf_order_is_kept() -> None:
    registry.load_plugins()
    settings = Settings.model_validate({"search": {"reranker": "none", "max_sources": 3}})
    reranker = registry.make_reranker(settings)
    ranked = rerank_hits(
        reranker, "q", [hit("a", 1), hit("b", 2), hit("c", 3), hit("d", 4)], settings
    )
    assert [r.hit.title for r in ranked] == ["Doc 1", "Doc 2", "Doc 3"]
    assert {r.rerank_score for r in ranked} == {None}


def test_reranker_plugins_are_registered() -> None:
    registry.load_plugins()
    assert {"none", "sentence_transformers", "litellm"} <= set(registry.RERANKERS.names())
    assert registry.plugin_setting_problems(Settings()) == []  # `none` is the default (ADR 0001)


def test_hosted_reranker_through_litellm(monkeypatch: pytest.MonkeyPatch) -> None:
    import litellm  # noqa: PLC0415

    calls: list[dict[str, Any]] = []

    def fake_rerank(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return {
            "results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.2}]
        }

    monkeypatch.setattr(litellm, "rerank", fake_rerank)
    registry.load_plugins()
    settings = Settings.model_validate(
        {"search": {"reranker": "litellm", "reranker_model": "cohere/rerank-v3.5"}}
    )
    scores = registry.make_reranker(settings).rerank("q", ["first", "second"])
    assert scores == [0.2, 0.9]  # back in the passages' order
    assert calls[0]["model"] == "cohere/rerank-v3.5" and calls[0]["documents"] == [
        "first",
        "second",
    ]


@pytest.mark.models
def test_local_cross_encoder_scores_are_between_0_and_1() -> None:
    registry.load_plugins()
    settings = Settings.model_validate(
        {
            "search": {
                "reranker": "sentence_transformers",
                "reranker_model": "cross-encoder/ms-marco-MiniLM-L6-v2",
            }
        }
    )
    reranker = registry.make_reranker(settings)
    good, bad = reranker.rerank(
        "How much can I spend on a hotel?",
        ["Hotels cost up to 120 EUR per night.", "The canteen opens at noon."],
    )
    assert 0 <= bad < good <= 1
    assert not math.isnan(good)
