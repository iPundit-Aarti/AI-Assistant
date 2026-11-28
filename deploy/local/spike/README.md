# Task 0.4 spike: local run and model choice

Research scripts that measure whether Lumen runs well on a laptop or small VM,
and which embedding model and reranker to use by default. Nothing here ships.
Results go to `results/<platform>/` and are summarised in
`docs/adr/0001-local-run-and-models.md`.

The test data is fictional (a made-up company, "Halverstone Engineering"):
`eval/datasets/spike/parts/*.jsonl` holds 300 documents and 60 questions.

## Set up (once)

```bash
cd deploy/local/spike
uv sync            # downloads PyTorch (CPU), Docling, spaCy and the rest: several GB
uv run pytest      # dataset and helper tests
```

Close other programs before the model steps; each model needs 1–3 GB of RAM.

## Run the steps

| Step | Command | What it measures | Rough time on a laptop |
|---|---|---|---|
| 1 | `uv run python step1_pgvector.py` | Embedded Postgres (pgserver) + pgvector: insert 200k random `halfvec(1024)` vectors with random `access` arrays, HNSW build, filtered query latency (DESIGN §10.2), recall | 10–30 min |
| 2 | `uv run python make_samples.py` then `uv run python step2_docling.py` | Docling on a 40-page PDF with tables, a scanned PDF (OCR) and a DOCX | 5–15 min |
| 3 | `uv run python step3_presidio.py` | Presidio + spaCy on the extracted text; detection of planted fake data | ~5 min |
| 4 | `uv run python step4_embeddings.py` | Harrier, Qwen3-Embedding, bge-m3: right document in top 5 / 10, chunks per second, memory | 30–60 min |
| 5 | `uv run python step5_rerankers.py` | bge-reranker-v2-m3, MiniLM, Qwen3-Reranker on the top 20: top-5 change, time per question | 20–40 min |
| — | `uv run python report.py` | Prints this platform's results as Markdown tables | seconds |

The first run of steps 2–5 downloads the AI models (about 5–6 GB) into the
Hugging Face cache. Steps 4 and 5 run each model in its own process.

Quick try with less data: `uv run python step1_pgvector.py --rows 20000 --queries 20`.

## Not covered yet (task 0.4 steps 6 and 7)

- Step 6, size profiles on a 4 vCPU / 16 GB Linux VM with 2 parsing processes.
- Step 7, pgserver's Postgres under systemd for a day of restarts and `pg_dump` backups.
- Runs on macOS and Ubuntu.

## Clean up after the decision

Downloaded models live in the Hugging Face cache (`~/.cache/huggingface/hub`,
on Windows `C:\Users\<you>\.cache\huggingface\hub`). Delete the folders of the
models that were not chosen, for example `models--BAAI--bge-m3`. Generated files
are in `work/` (git-ignored) and can be deleted at any time.
