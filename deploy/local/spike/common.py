"""Shared helpers for the task 0.4 spike: dataset, chunking, metrics, results.

The spike is research code: it measures, it is not part of the product.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

SPIKE_DIR = Path(__file__).resolve().parent
REPO = SPIKE_DIR.parents[2]
DATASET_DIR = REPO / "eval" / "datasets" / "spike"
WORK_DIR = SPIKE_DIR / "work"  # generated files, models output, databases (git-ignored)
RESULTS_DIR = SPIKE_DIR / "results"

# DESIGN §8.6: one short instruction in front of questions only.
TASK = "Given a question from an employee, retrieve company documents that answer it"


@dataclass(frozen=True)
class Document:
    """One test document."""

    id: str
    title: str
    text: str


@dataclass(frozen=True)
class Question:
    """One test question and the id of the document that answers it."""

    id: str
    question: str
    answer_doc: str


@dataclass(frozen=True)
class Chunk:
    """A piece of a document that gets its own embedding."""

    doc_id: str
    text: str


@dataclass(frozen=True)
class EmbedderSpec:
    """How to call one embedding model (from its model card)."""

    name: str
    query_prompt: str  # put in front of questions; "" for none
    license: str


@dataclass(frozen=True)
class RerankerSpec:
    """One reranker for the bake-off."""

    name: str
    license: str


EMBEDDERS: dict[str, EmbedderSpec] = {
    # Model card: prompts end with "Query: " (with a space).
    "microsoft/harrier-oss-v1-0.6b": EmbedderSpec(
        "microsoft/harrier-oss-v1-0.6b", f"Instruct: {TASK}\nQuery: ", "MIT"
    ),
    # Model card: prompts end with "Query:" (no space).
    "Qwen/Qwen3-Embedding-0.6B": EmbedderSpec(
        "Qwen/Qwen3-Embedding-0.6B", f"Instruct: {TASK}\nQuery:", "Apache-2.0"
    ),
    # Model card: no instruction needed.
    "BAAI/bge-m3": EmbedderSpec("BAAI/bge-m3", "", "MIT"),
}

RERANKERS: dict[str, RerankerSpec] = {
    "BAAI/bge-reranker-v2-m3": RerankerSpec("BAAI/bge-reranker-v2-m3", "Apache-2.0"),
    # Renamed on Hugging Face from ms-marco-MiniLM-L-6-v2 (the old name redirects).
    "cross-encoder/ms-marco-MiniLM-L6-v2": RerankerSpec(
        "cross-encoder/ms-marco-MiniLM-L6-v2", "Apache-2.0"
    ),
    "Qwen/Qwen3-Reranker-0.6B": RerankerSpec("Qwen/Qwen3-Reranker-0.6B", "Apache-2.0"),
}


# --- dataset --------------------------------------------------------------------


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def load_documents() -> list[Document]:
    """All spike documents, sorted by id."""
    rows = [
        r
        for path in sorted((DATASET_DIR / "parts").glob("*.jsonl"))
        if not path.name.endswith(".questions.jsonl")
        for r in _read_jsonl(path)
    ]
    return sorted((Document(r["id"], r["title"], r["text"]) for r in rows), key=lambda d: d.id)


def load_questions() -> list[Question]:
    """All spike questions, sorted by id."""
    rows = [
        r
        for path in sorted((DATASET_DIR / "parts").glob("*.questions.jsonl"))
        for r in _read_jsonl(path)
    ]
    return sorted(
        (Question(r["id"], r["question"], r["answer_doc"]) for r in rows), key=lambda q: q.id
    )


def chunk_document(doc: Document, max_words: int = 200) -> list[Chunk]:
    """Split a document on blank lines into chunks of at most about max_words words.

    The title goes in front of the first chunk, like the structured chunker will do.
    """
    paragraphs = [p.strip() for p in doc.text.split("\n\n") if p.strip()] or [doc.text]
    chunks: list[str] = []
    current: list[str] = []
    for paragraph in paragraphs:
        words = len(" ".join(current + [paragraph]).split())
        if current and words > max_words:
            chunks.append("\n\n".join(current))
            current = []
        current.append(paragraph)
    if current:
        chunks.append("\n\n".join(current))
    chunks[0] = f"{doc.title}\n\n{chunks[0]}"
    return [Chunk(doc.id, text) for text in chunks]


# --- query instructions ---------------------------------------------------------------


def query_text(spec: EmbedderSpec, question: str) -> str:
    """The text to embed for a question (instruction + question)."""
    return spec.query_prompt + question


def document_text(spec: EmbedderSpec, text: str) -> str:
    """The text to embed for a document chunk (never an instruction)."""
    del spec
    return text


# --- metrics ---------------------------------------------------------------------------


def distinct_in_order(items: list[str]) -> list[str]:
    """Items with duplicates removed, keeping the first occurrence."""
    seen: set[str] = set()
    return [x for x in items if not (x in seen or seen.add(x))]


def hit_at_k(ranked_doc_ids: list[str], answer: str, k: int) -> bool:
    """True if the answer is among the first k distinct documents."""
    return answer in distinct_in_order(ranked_doc_ids)[:k]


def hit_rate(rankings: dict[str, list[str]], answers: dict[str, str], k: int) -> float:
    """Share of questions whose answer document is in the top k."""
    hits = sum(hit_at_k(rankings[q], answers[q], k) for q in rankings)
    return hits / len(rankings)


# --- measuring and saving --------------------------------------------------------------


def peak_memory_mb() -> float:
    """Peak memory (resident set) of this process so far, in MB."""
    info = psutil.Process().memory_info()
    peak = getattr(info, "peak_wset", None)  # Windows
    if peak is None:
        import resource  # noqa: PLC0415 (POSIX only)

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
            1 if sys.platform == "darwin" else 1024
        )
    return round(peak / 1024 / 1024, 1)


@contextmanager
def timer() -> Iterator[dict[str, float]]:
    """Measure wall-clock seconds: `with timer() as t: ...; t["seconds"]`."""
    result: dict[str, float] = {}
    start = time.perf_counter()
    try:
        yield result
    finally:
        result["seconds"] = round(time.perf_counter() - start, 3)


def machine() -> dict[str, Any]:
    """A short description of the machine the spike ran on."""
    return {
        "os": platform.platform(),
        "python": platform.python_version(),
        "cpu": platform.processor() or platform.machine(),
        "logical_cpus": psutil.cpu_count(),
        "physical_cpus": psutil.cpu_count(logical=False),
        "ram_gb": round(psutil.virtual_memory().total / 1024**3, 1),
        "torch_threads": os.environ.get("OMP_NUM_THREADS", "default"),
    }


def platform_tag() -> str:
    """windows, macos or linux: the folder results are saved in."""
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


def save_result(step: str, data: dict[str, Any]) -> Path:
    """Write results/<platform>/<step>.json and return the path."""
    folder = RESULTS_DIR / platform_tag()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{step}.json"
    payload = {"step": step, "machine": machine(), **data}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {path.relative_to(REPO)}")
    return path
