"""Step 6: the `small` size profile (DESIGN §21.4) and its peak memory.

Runs, at the same time and limited to `--cpus` CPUs, what a small-profile worker holds:
- `--workers` parsing processes (2 for `small`), each with Docling + Presidio,
  parsing and screening the step 2 sample files `--rounds` times;
- the main process with the embedding model and the small-profile reranker
  (`ms-marco-MiniLM-L6-v2`), embedding all spike chunks and reranking each
  question's top 20 while the parsing runs.
A sampler records the total memory of all these processes every 0.5 s.

Run make_samples.py first (step 2), and step 4 (to pick the embedder) if you can.

    uv run python step6_profile.py
    uv run python step6_profile.py --embedder Qwen/Qwen3-Embedding-0.6B --rounds 1
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np
import psutil

import common

SMALL_RERANKER = "cross-encoder/ms-marco-MiniLM-L6-v2"  # DESIGN §21.4, `small`
SAMPLE_FILES = ["handbook.pdf", "scanned.pdf", "policies.docx"]
# A `small` server has 16 GB: Postgres takes 4 GB (shared_buffers, DESIGN §21.4) and the
# OS, web server and page cache about 2 GB, which leaves about 10 GB for the worker.
WORKER_BUDGET_GB = 10

# --- memory sampling --------------------------------------------------------------------


class MemorySampler:
    """Samples the resident memory of this process and all its children."""

    def __init__(self, interval: float = 0.5) -> None:
        self.interval = interval
        self.peak_total_mb = 0.0
        self.peak_by_pid: dict[int, float] = {}
        self.min_available_mb = float("inf")
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def sample_once(self) -> None:
        """Add one sample of every process's memory and the machine's free memory."""
        root = psutil.Process()
        total = 0.0
        for process in [root, *root.children(recursive=True)]:
            try:
                mb = process.memory_info().rss / 1024 / 1024
            except psutil.Error:  # the process ended between listing and reading
                continue
            total += mb
            self.peak_by_pid[process.pid] = max(self.peak_by_pid.get(process.pid, 0.0), mb)
        self.peak_total_mb = max(self.peak_total_mb, total)
        available = psutil.virtual_memory().available / 1024 / 1024
        self.min_available_mb = min(self.min_available_mb, available)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.sample_once()

    def __enter__(self) -> MemorySampler:
        self.sample_once()
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()
        self.sample_once()


def limit_cpus(count: int) -> list[int] | None:
    """Pin this process (and the processes it starts) to `count` CPUs. Linux only."""
    if not hasattr(os, "sched_setaffinity"):
        return None
    chosen = sorted(os.sched_getaffinity(0))[:count]
    os.sched_setaffinity(0, chosen)
    return chosen


# --- parsing processes --------------------------------------------------------------------

_converter: Any = None
_analyzer: Any = None


def init_worker(threads: int) -> None:
    """Load Docling and Presidio once per parsing process."""
    global _converter, _analyzer  # noqa: PLW0603 (one set of models per process)
    from docling.datamodel.accelerator_options import AcceleratorOptions  # noqa: PLC0415
    from docling.datamodel.base_models import InputFormat  # noqa: PLC0415
    from docling.datamodel.pipeline_options import (  # noqa: PLC0415
        PdfPipelineOptions,
        RapidOcrOptions,
    )
    from docling.document_converter import DocumentConverter, PdfFormatOption  # noqa: PLC0415
    from presidio_analyzer import AnalyzerEngine  # noqa: PLC0415

    options = PdfPipelineOptions(
        do_ocr=True,
        do_table_structure=True,
        ocr_options=RapidOcrOptions(),
        accelerator_options=AcceleratorOptions(num_threads=threads),
    )
    _converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )
    _analyzer = AnalyzerEngine()


def parse_and_screen(path: str) -> dict[str, Any]:
    """Parse one file with Docling, then screen its text with Presidio."""
    start = time.perf_counter()
    text = _converter.convert(path).document.export_to_markdown()
    parsed = time.perf_counter()
    findings = _analyzer.analyze(text=text, language="en")
    return {
        "file": Path(path).name,
        "pid": os.getpid(),
        "parse_seconds": round(parsed - start, 2),
        "screen_seconds": round(time.perf_counter() - parsed, 2),
        "characters": len(text),
        "findings": len(findings),
    }


# --- embedding and reranking in the main process ------------------------------------------


def embed_and_rerank(embedder: str, reranker: str, batch_size: int) -> dict[str, Any]:
    """Embed all chunks and questions, then rerank each question's top 20."""
    from sentence_transformers import CrossEncoder, SentenceTransformer  # noqa: PLC0415

    spec = common.EMBEDDERS[embedder]
    docs, questions = common.load_documents(), common.load_questions()
    chunks = [c for d in docs for c in common.chunk_document(d)]
    with common.timer() as load:
        model = SentenceTransformer(embedder, device="cpu")
        model.max_seq_length = 512
        cross = CrossEncoder(reranker, device="cpu", max_length=512)
    with common.timer() as embed:
        chunk_vectors = model.encode(
            [common.document_text(spec, c.text) for c in chunks],
            batch_size=batch_size,
            normalize_embeddings=True,
        )
    question_vectors = model.encode(
        [common.query_text(spec, q.question) for q in questions],
        batch_size=batch_size,
        normalize_embeddings=True,
    )
    scores = np.asarray(question_vectors) @ np.asarray(chunk_vectors).T
    timings = []
    for qi, question in enumerate(questions):
        top = np.argsort(-scores[qi])[:20]
        start = time.perf_counter()
        cross.predict([(question.question, chunks[i].text) for i in top], batch_size=20)
        timings.append((time.perf_counter() - start) * 1000)
    timings.sort()
    return {
        "models_load_seconds": load["seconds"],
        "chunks": len(chunks),
        "embed_seconds": embed["seconds"],
        "chunks_per_second": round(len(chunks) / embed["seconds"], 1),
        "rerank_ms_per_question_p50": round(statistics.median(timings), 1),
        "rerank_ms_per_question_p95": round(timings[int(len(timings) * 0.95) - 1], 1),
    }


def default_embedder() -> str:
    """Step 4's best model on this platform, or the design default."""
    path = common.RESULTS_DIR / common.platform_tag() / "step4_embeddings.json"
    if path.exists():
        return str(json.loads(path.read_text(encoding="utf-8"))["best_by_top5"])
    return "microsoft/harrier-oss-v1-0.6b"


def main() -> None:
    """Run the profile and save results/<platform>/step6_profile.json."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--embedder", choices=sorted(common.EMBEDDERS))
    parser.add_argument("--reranker", choices=sorted(common.RERANKERS), default=SMALL_RERANKER)
    parser.add_argument("--cpus", type=int, default=4)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--rounds", type=int, default=2, help="times each sample file is parsed")
    parser.add_argument("--batch-size", type=int, default=32)
    args = parser.parse_args()

    samples = common.WORK_DIR / "samples"
    missing = [f for f in SAMPLE_FILES if not (samples / f).exists()]
    if missing:
        raise SystemExit(f"Missing {missing}: run `uv run python make_samples.py` first.")
    embedder = args.embedder or default_embedder()
    cpus = limit_cpus(args.cpus)
    os.environ["OMP_NUM_THREADS"] = str(args.cpus)
    print(f"CPUs: {cpus or 'not limited (only on Linux)'}; workers: {args.workers}")
    print(f"Embedder: {embedder}; reranker: {args.reranker}")

    jobs = [str(samples / name) for _ in range(args.rounds) for name in SAMPLE_FILES]
    threads = max(1, args.cpus // args.workers)
    with common.timer() as total, MemorySampler() as memory:
        with ProcessPoolExecutor(
            max_workers=args.workers,
            mp_context=get_context("spawn"),
            initializer=init_worker,
            initargs=(threads,),
        ) as pool:
            futures = [pool.submit(parse_and_screen, job) for job in jobs]
            search = embed_and_rerank(embedder, args.reranker, args.batch_size)
            print("Embedding and reranking finished:", search, flush=True)
            parsed = []
            for future in as_completed(futures):
                parsed.append(future.result())
                print(parsed[-1], flush=True)

    worker_pids = sorted({row["pid"] for row in parsed})
    peak_gb = round(memory.peak_total_mb / 1024, 2)
    common.save_result(
        "step6_profile",
        {
            "profile": "small",
            "cpus_used": cpus or psutil.cpu_count(),
            "parsing_workers": args.workers,
            "threads_per_worker": threads,
            "embedder": embedder,
            "reranker": args.reranker,
            "batch_size": args.batch_size,
            "total_seconds": total["seconds"],
            "peak_total_memory_gb": peak_gb,
            "peak_main_process_mb": round(memory.peak_by_pid.get(os.getpid(), 0.0)),
            "peak_worker_mb": [round(memory.peak_by_pid.get(pid, 0.0)) for pid in worker_pids],
            "min_machine_available_mb": round(memory.min_available_mb),
            "worker_budget_gb": WORKER_BUDGET_GB,
            "fits_small_profile": peak_gb <= WORKER_BUDGET_GB,
            "search": search,
            "parsed": sorted(parsed, key=lambda row: (row["file"], row["pid"])),
            "python": sys.version.split()[0],
        },
    )


if __name__ == "__main__":
    main()
