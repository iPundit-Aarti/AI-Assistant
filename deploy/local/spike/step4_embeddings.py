"""Step 4: embedding bake-off on the spike documents and questions.

For each model: embed every chunk (no instruction) and every question (with the
model's instruction), rank chunks by cosine similarity, and report whether the
right document is in the top 5 / top 10, chunks per second and peak memory.

Each model runs in its own process, so memory is measured per model and freed
before the next one loads. The top 20 chunks per question are saved for step 5.

    uv run python step4_embeddings.py                  # all three models
    uv run python step4_embeddings.py --model BAAI/bge-m3
    uv run python step4_embeddings.py --batch-size 8   # less memory, same scores
"""

from __future__ import annotations

import argparse
import json
import subprocess  # noqa: S404  (runs this same script with fixed arguments)
import sys

import numpy as np

import common

BATCH_SIZE = 32  # DESIGN §8.6: batches of 32 texts on CPU
MAX_SEQ_LENGTH = 512  # chunks are at most ~250 words


def candidates_file(model: str) -> str:
    """Where the top-20 chunks per question are saved for step 5."""
    return str(common.WORK_DIR / f"candidates_{model.replace('/', '__')}.json")


def evaluate_model(model_name: str, batch_size: int = BATCH_SIZE) -> dict[str, object]:
    """Embed, rank and score one model (runs inside its own process)."""
    from sentence_transformers import SentenceTransformer  # noqa: PLC0415 (heavy import)

    spec = common.EMBEDDERS[model_name]
    docs, questions = common.load_documents(), common.load_questions()
    chunks = [c for d in docs for c in common.chunk_document(d)]

    with common.timer() as load:
        model = SentenceTransformer(model_name, device="cpu")
        model.max_seq_length = MAX_SEQ_LENGTH
    dims = model.get_sentence_embedding_dimension()

    with common.timer() as doc_time:
        chunk_vectors = model.encode(
            [common.document_text(spec, c.text) for c in chunks],
            batch_size=batch_size,
            normalize_embeddings=True,
            show_progress_bar=True,
        )
    with common.timer() as query_time:
        question_vectors = model.encode(
            [common.query_text(spec, q.question) for q in questions],
            batch_size=batch_size,
            normalize_embeddings=True,
        )

    scores = np.asarray(question_vectors) @ np.asarray(chunk_vectors).T
    rankings: dict[str, list[str]] = {}
    candidates: dict[str, list[int]] = {}
    for qi, question in enumerate(questions):
        order = np.argsort(-scores[qi])
        rankings[question.id] = [chunks[i].doc_id for i in order]
        candidates[question.id] = [int(i) for i in order[:20]]
    answers = {q.id: q.answer_doc for q in questions}

    with open(candidates_file(model_name), "w", encoding="utf-8") as handle:
        json.dump(candidates, handle)

    misses = [q.id for q in questions if not common.hit_at_k(rankings[q.id], q.answer_doc, 10)]
    return {
        "model": model_name,
        "license": spec.license,
        "dimensions": dims,
        "query_instruction": spec.query_prompt or None,
        "chunks": len(chunks),
        "batch_size": batch_size,
        "questions": len(questions),
        "load_seconds": load["seconds"],
        "embed_seconds": doc_time["seconds"],
        "chunks_per_second": round(len(chunks) / doc_time["seconds"], 1),
        "query_ms_each": round(query_time["seconds"] * 1000 / len(questions), 1),
        "top1": round(common.hit_rate(rankings, answers, 1), 3),
        "top5": round(common.hit_rate(rankings, answers, 5), 3),
        "top10": round(common.hit_rate(rankings, answers, 10), 3),
        "missed_top10": misses,
        "peak_memory_mb": common.peak_memory_mb(),
    }


def main() -> None:
    """Run one model (--model) or every model, each in a fresh process."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", choices=sorted(common.EMBEDDERS))
    parser.add_argument(
        "--batch-size", type=int, default=BATCH_SIZE, help="texts per batch (less = less memory)"
    )
    args = parser.parse_args()
    common.WORK_DIR.mkdir(parents=True, exist_ok=True)

    if args.model:
        result = evaluate_model(args.model, args.batch_size)
        out = common.WORK_DIR / f"step4_{args.model.replace('/', '__')}.json"
        out.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps({k: v for k, v in result.items() if k != "missed_top10"}, indent=2))
        return

    results = []
    for model in common.EMBEDDERS:
        print(f"\n=== {model} ===", flush=True)
        command = [sys.executable, __file__, "--model", model, "--batch-size", str(args.batch_size)]
        subprocess.run(command, check=True)  # noqa: S603
        out = common.WORK_DIR / f"step4_{model.replace('/', '__')}.json"
        results.append(json.loads(out.read_text(encoding="utf-8")))
    best = max(results, key=lambda r: (r["top5"], r["top10"], r["chunks_per_second"]))
    common.save_result("step4_embeddings", {"models": results, "best_by_top5": best["model"]})


if __name__ == "__main__":
    main()
