# ADR 0001: Local run and default models (task 0.4 spike)

- **Status**: Accepted by the developer on 2026-12-01. Decisions D2 and D3 change the design (DESIGN §21.1, §21.4, §22) and **need the senior engineer's confirmation** before phase 1 builds on them.
- **Task**: 0.4, spike: local run and model choice.
- **Raw results**: `deploy/local/spike/results/<windows|linux|macos>/*.json`; tables with `uv run python report.py <platform>` in `deploy/local/spike/`.

## Context

Task 0.4 measures whether Lumen runs well on a laptop and a small VM, and picks the default embedding model and reranker on test data (decision C12). The test data is fictional: 300 company-style documents and 60 questions (`eval/datasets/spike/`), about 340 chunks of up to 200 words.

| Machine | Steps run |
|---|---|
| Windows 11 laptop: Intel, 6 cores / 8 threads, 7.6 GB RAM | 1–3 (steps 4–5 stopped: the laptop ran out of memory and swapped) |
| Ubuntu 24.04 VM `iep-ai`: AMD Ryzen 9 9900X (AVX-512, bfloat16), 8 vCPU (PyTorch uses 4 threads), 11 GB RAM | 1–6 |
| macOS 26 on GitHub's Apple Silicon runner: 3 cores, 7 GB RAM | 1–3 |

## Results

### Embedded Postgres (step 1): pgserver 0.1.4 = PostgreSQL 16.2 + **pgvector 0.6.2** on every platform

200,000 random 1024-dimension vectors, HNSW index (`vector(1024)`: pgvector 0.6.2 has no `halfvec`), filtered by a random `access` array as in DESIGN §10.2:

| | Windows | Linux | macOS |
|---|---|---|---|
| Insert / HNSW build | 24 s / 155 s | 96 s / 302 s | 60 s / 285 s |
| Query p50 (1 / 3 / 10 roles per user) | 52 / 36 / 38 ms | 13 / 13 / 14 ms | 25 / 19 / 41 ms |
| **Rows returned of 40 requested** (1 / 3 / 10 roles) | **3.9 / 11.1 / 34.2** | **4.2 / 11.6 / 34.4** | **3.9 / 11.9 / 34.6** |
| Recall@40 against an exact search | 0.05 | 0.03 | 0.045 |

pgvector 0.6.2 has no iterative scan: HNSW returns about `ef_search` = 100 nearest rows, and the access filter then removes most of them. A user with one role got about 4 results instead of 40. (Random vectors are the hardest case for any HNSW index, so part of the low recall is the test data; the missing rows are the filter.)

### Parsing and screening (steps 2–3)

| | Windows | Linux | macOS |
|---|---|---|---|
| Docling, 40-page PDF with tables | 1.96 s/page, 20 tables | 5.16 s/page, 20 tables | 1.96 s/page, 20 tables |
| Docling, scanned PDF (OCR) | 6.0 s/page | 9.6 s/page | 10.5 s/page |
| Docling model load / peak memory | 148 s (first run, with downloads) / 1.9 GB | 67 s / 2.5 GB | 30 s / 2.7 GB |
| Presidio + spaCy load / peak memory | 1.9 s / 1.2 GB | 4.4 s / 1.3 GB | 3.3 s / 1.4 GB |
| Planted fake personal data missed | none | none | none |

The VM parsed the PDF 2.6 times slower than the laptop and the Mac: its CPU gives far less than a Ryzen 9 9900X should (see the speed check below).

### Embedding bake-off (step 4, Linux VM, batch 32, max 512 tokens)

| Model | Top-1 | Top-5 | Top-10 | Chunks/s | Query ms | Peak memory |
|---|---|---|---|---|---|---|
| **`microsoft/harrier-oss-v1-0.6b`** (MIT) | 0.833 | **1.000** | 1.000 | **0.6** | 203 | **2.2 GB** |
| `Qwen/Qwen3-Embedding-0.6B` (Apache-2.0) | 0.700 | 0.967 | 0.967 | 0.5 | 206 | 2.2 GB |
| `BAAI/bge-m3` (MIT) | 0.850 | 0.983 | 1.000 | 0.3 | 506 | 3.5 GB |

### Reranker bake-off (step 5, Linux VM, top 20 from harrier)

| Reranker | Top-5 before → after | Top-1 after (before: 0.833) | Time per question p50 / p95 | Peak memory |
|---|---|---|---|---|
| `BAAI/bge-reranker-v2-m3` | 1.000 → 0.983 | 0.817 | **95 s** / 117 s | 2.9 GB |
| `cross-encoder/ms-marco-MiniLM-L6-v2` | 1.000 → 0.983 | 0.750 | 1.0 s / 1.5 s | 0.8 GB |
| `Qwen/Qwen3-Reranker-0.6B` | 1.000 → 0.983 | **0.900** | 48 s / 63 s | 2.5 GB |

### `small` profile (step 6, Linux VM, 4 CPUs, 2 parsing processes, harrier + MiniLM)

- **Peak memory of all worker processes: 7.35 GB** (main process 2.1 GB, parsing processes 3.0 + 3.1 GB). A 16 GB `small` server has about 10 GB for the worker after Postgres (`shared_buffers` 4 GB) and the OS: **fits**.
- Under this load: embedding 0.2 chunks/s; MiniLM rerank 5.8 s per question (p50); the 40-page PDF took 964 s to parse (24 s/page, against 2 s/page alone on the laptop and the Mac).

### Speed check (Linux VM, harrier, 32 chunks)

bfloat16 (the model's default) 0.34 chunks/s; float32 0.10 chunks/s. The CPU supports bfloat16 (`avx512_bf16`), so bfloat16 is the right default. The absolute speed is lower than this CPU should give (about one to two cores' worth), and the VM also parsed PDFs 2.6 times slower than the laptop and the Mac, so the VM is probably limited by its host. All models ran on the same VM, so the ranking holds; the absolute speeds are pessimistic.

## Decisions

**D1. Default embedding model: `microsoft/harrier-oss-v1-0.6b`, loaded in its default bfloat16.** Best top-5 (all 60 questions), fastest of the three and the least memory; MIT. bge-m3's higher top-1 is one question of 60. This confirms DESIGN §12.1 and §22. Query instruction as in §22. `shipped: true` in `scripts/model_licenses.yaml`.

**D2. No reranker by default (`search.reranker: none`) on CPU, in both profiles.** *Changes DESIGN §21.4 and §22 (bge-reranker-v2-m3 for `standard`, MiniLM for `small`); needs confirmation.* No reranker improved top-5 (harrier already finds every answer in its top 5), MiniLM and bge-reranker made top-1 worse, and the only one that improved top-1 (Qwen3-Reranker, 0.833 → 0.900) needs 48 s per question on CPU, far over the 600 ms search target (§1.2). `search.reranker_model` defaults to `Qwen/Qwen3-Reranker-0.6B` for installs that switch reranking on (a GPU server), or use a hosted reranker through LiteLLM. **Re-check with the reference test set (task 5.7)**: real documents are harder than this test set, and a reranker may pay off there.

**D3. Embedded Postgres (pgserver) is not used; every install uses PostgreSQL 16+ with pgvector ≥ 0.8.** *Changes DESIGN §21.1 and §21.3 (embedded Postgres for local runs and the `small` profile); needs confirmation.* pgserver's pgvector 0.6.2 has neither `halfvec` (the schema in §5.2) nor iterative scan (the filtered search in §10.2), and the filtered search returned about a tenth of the rows a one-role user should get. `lumen init` (task 0.6) connects to an existing Postgres (`--database-url`) and `lumen doctor` checks the pgvector version.
- **Cost**: local runs need a Postgres install. macOS (Postgres.app, Homebrew) and Linux (PGDG packages `postgresql-16-pgvector`) are easy; **Windows has no official pgvector binaries** (build it with Visual Studio, or run Postgres in WSL). This weakens decision C9 ("local run = Python + embedded Postgres").
- **Follow-up**: an embedded Postgres with a current pgvector (rebuild pgserver's packaging, Apache-2.0, with pgvector 0.8 for Windows, macOS and Linux) would restore C9. Worth a small spike before task 2.10; until then, D3 stands.

**D4. `small` profile settings**: 4 vCPU / 16 GB; 2 parsing processes (`jobs.process_document_workers: 2`); `models.cpu_threads: 4`; harrier in bfloat16; no reranker (D2); Postgres `shared_buffers` 4 GB. Measured peak memory fits (7.35 GB of about 10 GB). The `standard` profile keeps 6 parsing processes and 8 threads (not measured: the VM has 11 GB).

**D5. Step 7 (pgserver under systemd for a day) was not run**: D3 drops pgserver. Run it if the embedded-Postgres follow-up is built.

## Consequences and open items

1. **Ingestion speed is the main risk.** At 0.3–0.6 chunks/s, a first import of 100,000 documents (about 500,000 chunks) would take one to three weeks, not the 1–2 days assumption A3 expects. Before go-live: re-measure on a reference VM (task 12.3), and try int8 or ONNX versions of harrier and more threads. Hosted embeddings for the first import (A3) remain the fallback.
2. **Docling's 120 s limit** (§8.3) is too short for long PDFs under load (964 s for 40 pages on the busy VM): make it scale with the page count when the worker is built (tasks 1.2 / 1.10), so long PDFs don't always fall back to plain extraction.
3. Presidio's `US_DRIVER_LICENSE` and `DATE_TIME` findings are noise on these documents; task 1.8 already leaves driver's licences out and uses its own date-of-birth pattern.
4. `docling-project/docling-models` lists Apache-2.0 and CDLA-Permissive-2.0 (from task 0.3): still to confirm before shipping.
5. Platforms: steps 1–3 ran on Windows, Linux and macOS (the Check); the model steps ran on Linux only (they need 16 GB-class memory).
