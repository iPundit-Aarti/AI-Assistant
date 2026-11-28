"""Step 5: reranker bake-off on the top 20 chunks from step 4.

Uses the candidates of the best embedding model from step 4 (or --candidates-from),
reranks the 20 chunks of every question with each reranker, and reports the
top-5 accuracy before and after, and the time per question.

Each reranker runs in its own process (memory measured per model).

    uv run python step5_rerankers.py
    uv run python step5_rerankers.py --reranker cross-encoder/ms-marco-MiniLM-L6-v2
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess  # noqa: S404  (runs this same script with fixed arguments)
import sys
import time

import common
from step4_embeddings import candidates_file

MAX_LENGTH = 512


def default_candidates_model() -> str:
    """The best embedding model by top-5 accuracy, from step 4's results."""
    path = common.RESULTS_DIR / common.platform_tag() / "step4_embeddings.json"
    if not path.exists():
        raise SystemExit("Run step4_embeddings.py first.")
    return str(json.loads(path.read_text(encoding="utf-8"))["best_by_top5"])


def evaluate_reranker(reranker: str, candidates_model: str) -> dict[str, object]:
    """Rerank every question's 20 candidates with one reranker (own process)."""
    from sentence_transformers import CrossEncoder  # noqa: PLC0415 (heavy import)

    docs, questions = common.load_documents(), common.load_questions()
    chunks = [c for d in docs for c in common.chunk_document(d)]
    candidates: dict[str, list[int]] = json.loads(
        open(candidates_file(candidates_model), encoding="utf-8").read()
    )
    answers = {q.id: q.answer_doc for q in questions}

    with common.timer() as load:
        model = CrossEncoder(reranker, device="cpu", max_length=MAX_LENGTH)
    model.predict([("warm up", "warm up")])

    before: dict[str, list[str]] = {}
    after: dict[str, list[str]] = {}
    timings = []
    for question in questions:
        ids = candidates[question.id]
        before[question.id] = [chunks[i].doc_id for i in ids]
        start = time.perf_counter()
        scores = model.predict([(question.question, chunks[i].text) for i in ids], batch_size=20)
        timings.append((time.perf_counter() - start) * 1000)
        order = sorted(range(len(ids)), key=lambda j: -float(scores[j]))
        after[question.id] = [chunks[ids[j]].doc_id for j in order]

    timings.sort()
    top5_before = common.hit_rate(before, answers, 5)
    top5_after = common.hit_rate(after, answers, 5)
    return {
        "reranker": reranker,
        "license": common.RERANKERS[reranker].license,
        "candidates_from": candidates_model,
        "load_seconds": load["seconds"],
        "top1_before": round(common.hit_rate(before, answers, 1), 3),
        "top1_after": round(common.hit_rate(after, answers, 1), 3),
        "top5_before": round(top5_before, 3),
        "top5_after": round(top5_after, 3),
        "top5_change": round(top5_after - top5_before, 3),
        "ms_per_question_p50": round(statistics.median(timings), 1),
        "ms_per_question_p95": round(timings[int(len(timings) * 0.95) - 1], 1),
        "peak_memory_mb": common.peak_memory_mb(),
    }


def main() -> None:
    """Run one reranker (--reranker) or every reranker, each in a fresh process."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reranker", choices=sorted(common.RERANKERS))
    parser.add_argument("--candidates-from", choices=sorted(common.EMBEDDERS))
    args = parser.parse_args()
    candidates_model = args.candidates_from or default_candidates_model()

    if args.reranker:
        result = evaluate_reranker(args.reranker, candidates_model)
        out = common.WORK_DIR / f"step5_{args.reranker.replace('/', '__')}.json"
        out.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))
        return

    results = []
    for reranker in common.RERANKERS:
        print(f"\n=== {reranker} ===", flush=True)
        command = [
            sys.executable,
            __file__,
            "--reranker",
            reranker,
            "--candidates-from",
            candidates_model,
        ]
        subprocess.run(command, check=True)  # noqa: S603
        out = common.WORK_DIR / f"step5_{reranker.replace('/', '__')}.json"
        results.append(json.loads(out.read_text(encoding="utf-8")))
    common.save_result(
        "step5_rerankers", {"candidates_from": candidates_model, "rerankers": results}
    )


if __name__ == "__main__":
    main()
