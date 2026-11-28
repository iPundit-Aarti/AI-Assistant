"""Unit tests for the spike helpers: metrics, chunking and query instructions."""

import pytest

import common


def test_hit_at_k_finds_the_answer_within_k() -> None:
    """hit_at_k is True only when the answer is in the first k distinct documents."""
    ranked = ["a", "a", "b", "c", "d"]
    assert common.hit_at_k(ranked, "c", k=3)
    assert not common.hit_at_k(ranked, "d", k=3)


def test_hit_rate_averages_over_questions() -> None:
    """hit_rate is the share of questions whose answer is in the top k."""
    rankings = {"q1": ["x", "y"], "q2": ["y", "x"]}
    answers = {"q1": "x", "q2": "x"}
    assert common.hit_rate(rankings, answers, k=1) == 0.5
    assert common.hit_rate(rankings, answers, k=2) == 1.0


def test_chunks_keep_document_id_and_cover_the_text() -> None:
    """Chunking splits long texts on paragraphs and keeps every word."""
    doc = common.Document(id="d1", title="T", text="\n\n".join(["word " * 120] * 3))
    chunks = common.chunk_document(doc, max_words=200)
    assert len(chunks) > 1
    assert all(c.doc_id == "d1" for c in chunks)
    assert sum(len(c.text.split()) for c in chunks) >= 360


def test_short_document_is_one_chunk_with_its_title() -> None:
    """A short document becomes one chunk that starts with its title."""
    doc = common.Document(id="d2", title="Leave policy", text="Ten days a year.")
    [chunk] = common.chunk_document(doc)
    assert chunk.text.startswith("Leave policy")


# DESIGN §8.6: instructions go in front of questions only; getting this wrong
# quietly lowers search quality, so it has a unit test.


@pytest.mark.parametrize("model", ["microsoft/harrier-oss-v1-0.6b", "Qwen/Qwen3-Embedding-0.6B"])
def test_instruction_models_prefix_questions_only(model: str) -> None:
    """Harrier and Qwen3-Embedding get an instruction on questions, none on documents."""
    spec = common.EMBEDDERS[model]
    assert spec.query_prompt.startswith("Instruct: ")
    assert "Query:" in spec.query_prompt
    assert common.query_text(spec, "How many leave days?").endswith("How many leave days?")
    assert common.document_text(spec, "Leave policy text") == "Leave policy text"


def test_harrier_and_qwen_follow_their_model_cards() -> None:
    """Harrier's prompt ends with 'Query: ' (space); Qwen3's ends with 'Query:' (no space)."""
    assert common.EMBEDDERS["microsoft/harrier-oss-v1-0.6b"].query_prompt.endswith("Query: ")
    assert common.EMBEDDERS["Qwen/Qwen3-Embedding-0.6B"].query_prompt.endswith("Query:")


def test_bge_m3_needs_no_instruction() -> None:
    """bge-m3 takes the question as it is."""
    spec = common.EMBEDDERS["BAAI/bge-m3"]
    assert spec.query_prompt == ""
    assert common.query_text(spec, "How many leave days?") == "How many leave days?"


def test_bake_off_uses_the_three_models_and_rerankers_from_the_plan() -> None:
    """Task 0.4 names exactly these embedding models and rerankers."""
    assert set(common.EMBEDDERS) == {
        "microsoft/harrier-oss-v1-0.6b",
        "Qwen/Qwen3-Embedding-0.6B",
        "BAAI/bge-m3",
    }
    assert set(common.RERANKERS) == {
        "BAAI/bge-reranker-v2-m3",
        "cross-encoder/ms-marco-MiniLM-L6-v2",
        "Qwen/Qwen3-Reranker-0.6B",
    }
