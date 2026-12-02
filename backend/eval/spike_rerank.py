"""Task 1.11 Check: does reranking improve hybrid search on the spike questions?

Loads the 300 fictional spike documents (eval/datasets/spike, ADR 0001) through Lumen's
own path (plain extractor -> structured chunker -> the configured embedder) into a new,
temporary database, then asks the 60 questions with hybrid search (§10.2) and with
hybrid search + a reranker, and prints top-1 and top-5 both ways (a hit = the answer's
document among the first k results). The database is dropped afterwards.

    uv run python -m eval.spike_rerank --admin-url postgresql://postgres@localhost/postgres
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg

from lumen.access.filters import visible_chunks
from lumen.access.session import user_session
from lumen.config import Settings
from lumen.db import setup
from lumen.db.migrate import migrate
from lumen.ids import uuid7
from lumen.plugins.extractors.plain import PlainExtractor
from lumen.plugins.registry import load_plugins, make_chunker, make_reranker, start_embedder
from lumen.plugins.types import embedding_text
from lumen.search.hybrid import Hit, hybrid_search
from lumen.search.rerank import rerank_hits

DATASET = Path(__file__).resolve().parents[2] / "eval" / "datasets" / "spike" / "parts"
MINILM = "cross-encoder/ms-marco-MiniLM-L6-v2"


def load_dataset() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """(documents, questions) from the spike dataset."""
    documents: list[dict[str, str]] = []
    questions: list[dict[str, str]] = []
    for path in sorted(DATASET.glob("*.jsonl")):
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
        (questions if path.name.endswith(".questions.jsonl") else documents).extend(rows)
    return documents, questions


def hit_rate(rankings: dict[str, list[str]], answers: dict[str, str], k: int) -> float:
    """Share of questions whose answer document is among the first k results."""
    return sum(answers[q] in docs[:k] for q, docs in rankings.items()) / len(rankings)


def documents_in_order(hits: list[Hit]) -> list[str]:
    """Document IDs in the order their first chunk appears."""
    seen: list[str] = []
    for hit in hits:
        if hit.external_id not in seen:
            seen.append(hit.external_id)
    return seen


async def load_documents(conn: asyncpg.Connection, settings: Settings) -> int:
    """Extract, chunk, embed and store every spike document; returns the chunk count."""
    documents, _ = load_dataset()
    extractor, chunker = PlainExtractor(settings), make_chunker(settings)
    embedder = start_embedder(settings)
    source = uuid7()
    await conn.execute(
        "INSERT INTO connectors (id, type, name, config) VALUES ($1, 'upload', 'Spike', '{}')",
        source,
    )
    count = 0
    with tempfile.TemporaryDirectory() as folder:
        for document in documents:
            path = Path(folder) / f"{document['id']}.md"
            path.write_text(f"# {document['title']}\n\n{document['text']}", encoding="utf-8")
            chunks = chunker.split(extractor.extract(path), document["title"])
            texts = [embedding_text(document["title"], chunk) for chunk in chunks]
            vectors = embedder.embed_documents(texts)
            doc_id = uuid7()
            await conn.execute(
                "INSERT INTO documents (id, connector_id, external_id, title, access, status) "
                "VALUES ($1, $2, $3, $4, '{everyone}', 'indexed')",
                doc_id,
                source,
                document["id"],
                document["title"],
            )
            for chunk, vector in zip(chunks, vectors, strict=True):
                await conn.execute(
                    "INSERT INTO chunks (id, document_id, position, heading, page, text, "
                    "token_count, access, embedding) "
                    "VALUES ($1, $2, $3, $4, $5, $6, $7, '{everyone}', $8::halfvec)",
                    uuid7(),
                    doc_id,
                    chunk.position,
                    chunk.heading,
                    chunk.page,
                    chunk.text,
                    chunk.token_count,
                    "[" + ",".join(f"{v:.6g}" for v in vector) + "]",
                )
                count += 1
    return count


async def measure(dsn: str, reranker_model: str) -> dict[str, float]:
    """Top-1 and top-5 of hybrid search, without and with the reranker."""
    base = Settings()
    load_plugins()
    reranking = Settings.model_validate(
        {"search": {"reranker": "sentence_transformers", "reranker_model": reranker_model}}
    )
    _, questions = load_dataset()
    answers = {q["id"]: q["answer_doc"] for q in questions}
    conn = await asyncpg.connect(dsn)
    try:
        start = time.perf_counter()
        chunks = await load_documents(conn, base)
        print(f"Loaded {chunks} chunks in {time.perf_counter() - start:.0f} s", flush=True)
        embedder, reranker = start_embedder(base), make_reranker(reranking)
        visible = visible_chunks(["everyone"])
        before: dict[str, list[str]] = {}
        after: dict[str, list[str]] = {}
        rerank_ms: list[float] = []
        for question in questions:
            vector = embedder.embed_query(question["question"])
            async with user_session(conn, visible.param):
                hits = await hybrid_search(
                    conn, vector, question["question"], visible, language="english"
                )
            before[question["id"]] = documents_in_order(hits)
            started = time.perf_counter()
            ranked = rerank_hits(reranker, question["question"], hits, reranking)
            rerank_ms.append((time.perf_counter() - started) * 1000)
            after[question["id"]] = documents_in_order([r.hit for r in ranked])
    finally:
        await conn.close()
    return {
        "top1_before": hit_rate(before, answers, 1),
        "top5_before": hit_rate(before, answers, 5),
        "top1_after": hit_rate(after, answers, 1),
        "top5_after": hit_rate(after, answers, 5),
        "rerank_ms_p50": statistics.median(rerank_ms),
        "questions": len(questions),
    }


async def _drop(admin_url: str, name: str) -> None:
    conn = await asyncpg.connect(admin_url)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await conn.close()


def main() -> None:
    """Create a temporary database, measure, print, drop the database."""
    parser = argparse.ArgumentParser(description="Reranking on the spike questions (1.11).")
    parser.add_argument("--admin-url", required=True, help="A Postgres superuser login.")
    parser.add_argument("--reranker-model", default=MINILM)
    args = parser.parse_args()
    name = f"lumen_eval_{uuid.uuid4().hex[:8]}"
    asyncio.run(setup.create_database_and_roles(args.admin_url, name, dict.fromkeys(setup.ROLES)))
    dsn = urlunsplit(urlsplit(args.admin_url)._replace(path=f"/{name}"))
    try:
        migrate(dsn, "head", role="lumen_migrator")
        result = asyncio.run(measure(dsn, args.reranker_model))
    finally:
        asyncio.run(_drop(args.admin_url, name))
    print(f"\nSpike questions: {result['questions']:.0f}  (reranker: {args.reranker_model})")
    print(f"{'':28}{'top-1':>8}{'top-5':>8}")
    print(f"{'hybrid search':28}{result['top1_before']:>8.3f}{result['top5_before']:>8.3f}")
    after = f"{result['top1_after']:>8.3f}{result['top5_after']:>8.3f}"
    print(f"{'hybrid search + reranker':28}{after}")
    print(f"Reranking time per question (p50): {result['rerank_ms_p50']:.0f} ms")


if __name__ == "__main__":
    main()
