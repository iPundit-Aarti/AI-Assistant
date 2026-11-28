"""Print the spike results of one platform as Markdown tables (for the ADR).

uv run python report.py            # this machine's platform
uv run python report.py linux      # results/linux/
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import common


def _load(folder: Path, step: str) -> dict[str, Any] | None:
    path = folder / f"{step}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _table(header: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def report(tag: str) -> str:
    """Markdown summary of results/<tag>/."""
    folder = common.RESULTS_DIR / tag
    out = [f"## Results: {tag}"]
    first = next(
        (
            r
            for s in ("step1_pgvector", "step2_docling", "step4_embeddings")
            if (r := _load(folder, s))
        ),
        None,
    )
    if first:
        m = first["machine"]
        out.append(
            f"Machine: {m['os']}, {m['cpu']}, {m['physical_cpus']} cores / "
            f"{m['logical_cpus']} threads, {m['ram_gb']} GB RAM, Python {m['python']}"
        )

    if s1 := _load(folder, "step1_pgvector"):
        out += [
            "",
            "### Step 1: embedded Postgres + pgvector",
            f"Postgres: {s1['postgres_version'].split(',')[0]}; "
            f"pgvector {s1['pgvector_version']}; iterative scan: "
            f"{'yes' if s1['iterative_scan_supported'] else 'no (needs pgvector >= 0.8)'}",
            f"{s1['rows']:,} rows: insert {s1['insert_seconds']} s, "
            f"HNSW build {s1['hnsw_build_seconds']} s, table {s1['table_size']}, "
            f"index {s1['hnsw_index_size']}, recall@40 vs exact {s1['recall_at_40_vs_exact']}",
            "",
            _table(
                [
                    "Roles per user",
                    "p50 ms",
                    "p95 ms",
                    "mean ms",
                    "Rows returned (of 40)",
                    "HNSW index used",
                ],
                [
                    [
                        q["roles_per_user"],
                        q["p50_ms"],
                        q["p95_ms"],
                        q["mean_ms"],
                        q.get("rows_returned_avg", "?"),
                        q.get("uses_hnsw_index", "?"),
                    ]
                    for q in s1["query_latency"]
                ],
            ),
        ]

    if s2 := _load(folder, "step2_docling"):
        out += [
            "",
            "### Step 2: Docling",
            f"Model load: {s2['model_load_seconds']} s; peak memory {s2['peak_memory_mb']} MB",
            "",
            _table(
                ["File", "Pages", "Seconds", "s/page", "Tables", "Characters"],
                [
                    [
                        f["file"],
                        f["pages"],
                        f["seconds"],
                        f["seconds_per_page"],
                        f["tables_found"],
                        f["characters"],
                    ]
                    for f in s2["files"]
                ],
            ),
        ]

    if s3 := _load(folder, "step3_presidio"):
        out += [
            "",
            "### Step 3: Presidio",
            f"Load: {s3['load_seconds']} s; peak memory {s3['peak_memory_mb']} MB; "
            f"planted fake data missed: {s3['planted_missed'] or 'none'}",
            "",
            _table(
                ["File", "Characters", "Seconds", "chars/s", "Findings"],
                [
                    [
                        f["file"],
                        f["characters"],
                        f["seconds"],
                        f["characters_per_second"],
                        f["findings"],
                    ]
                    for f in s3["files"]
                ],
            ),
        ]

    if s4 := _load(folder, "step4_embeddings"):
        out += [
            "",
            "### Step 4: embedding bake-off",
            f"Best by top-5: `{s4['best_by_top5']}`",
            "",
            _table(
                ["Model", "Top-1", "Top-5", "Top-10", "Chunks/s", "Query ms", "Load s", "Peak MB"],
                [
                    [
                        f"`{r['model']}`",
                        r["top1"],
                        r["top5"],
                        r["top10"],
                        r["chunks_per_second"],
                        r["query_ms_each"],
                        r["load_seconds"],
                        r["peak_memory_mb"],
                    ]
                    for r in s4["models"]
                ],
            ),
        ]

    if s5 := _load(folder, "step5_rerankers"):
        out += [
            "",
            f"### Step 5: reranker bake-off (top 20 from `{s5['candidates_from']}`)",
            "",
            _table(
                [
                    "Reranker",
                    "Top-5 before",
                    "Top-5 after",
                    "Change",
                    "Top-1 after",
                    "ms/question p50",
                    "p95",
                    "Peak MB",
                ],
                [
                    [
                        f"`{r['reranker']}`",
                        r["top5_before"],
                        r["top5_after"],
                        r["top5_change"],
                        r["top1_after"],
                        r["ms_per_question_p50"],
                        r["ms_per_question_p95"],
                        r["peak_memory_mb"],
                    ]
                    for r in s5["rerankers"]
                ],
            ),
        ]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    print(report(sys.argv[1] if len(sys.argv) > 1 else common.platform_tag()))
