"""Quality tests on a reference test set (task 5.7, DESIGN §20).

Loads the set's documents through Lumen's own path (plain extractor -> chunker -> the
configured embedder) into a new, temporary database, then for every question:

- right source in the top 8: an expected document is among the first 8 documents found
  by hybrid search (+ the configured reranker);
- with a chat model: Lumen answers from those sources, and Ragas scores the answer's
  faithfulness to them; citation accuracy is the share of the answer's citations that
  point to an expected document (an answer without citations scores 0).

The judge for Ragas is the chat model of Lumen's default model profile, read from the
Lumen database in the settings (`--no-answers`, or no reachable profile: retrieval only).
Document vectors are cached in `eval/.cache/` so later runs skip embedding.
Prints the scores and saves a JSON report in `eval/reports/`.

    uv run python -m eval.run --dataset reference [--admin-url postgresql://postgres@localhost/postgres]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlsplit, urlunsplit

import asyncpg
from pydantic import BaseModel
from ragas.llms.base import InstructorBaseRagasLLM
from ragas.metrics.collections import Faithfulness

from lumen.access.filters import visible_chunks
from lumen.chat.answer import clean_citations
from lumen.chat.prompt import Persona, Source, build_messages
from lumen.config import Settings, load_settings
from lumen.crypto.box import load_box
from lumen.db import setup
from lumen.db.health import dsn_for
from lumen.db.migrate import migrate
from lumen.db.session import user_session
from lumen.ids import uuid7
from lumen.llm.gateway import Gateway
from lumen.llm.store import load_profile, load_providers
from lumen.llm.types import Profile, TextDelta
from lumen.plugins.extractors.plain import PlainExtractor
from lumen.plugins.registry import load_plugins, make_chunker, make_reranker, start_embedder
from lumen.plugins.types import embedding_text
from lumen.search.hybrid import hybrid_search
from lumen.search.rerank import rerank_hits

ROOT = Path(__file__).resolve().parents[2]
DATASETS = ROOT / "eval" / "datasets"
CACHE = ROOT / "eval" / ".cache"
REPORTS = ROOT / "eval" / "reports"
TOP_K = 8
TARGETS = {"top8": 0.85, "faithfulness": 0.8}  # DESIGN §20

T = TypeVar("T", bound=BaseModel)


# --- Dataset and scores -------------------------------------------------------------------


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def load_dataset(name: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(documents, questions) of `eval/datasets/<name>/`."""
    folder = DATASETS / name
    documents = [
        row for path in sorted((folder / "documents").glob("*.jsonl")) for row in _jsonl(path)
    ]
    return documents, _jsonl(folder / "questions.jsonl")


def first_hit_within(ranked_docs: list[str], expected: set[str], k: int) -> bool:
    """True if an expected document is among the first k documents."""
    return any(doc in expected for doc in ranked_docs[:k])


def citation_accuracy(cited_docs: list[str], expected: set[str]) -> float:
    """Share of citations that point to an expected document; 0 without citations."""
    if not cited_docs:
        return 0.0
    return sum(doc in expected for doc in cited_docs) / len(cited_docs)


def _mean(values: list[float | None]) -> float | None:
    kept = [v for v in values if v is not None and not math.isnan(v)]
    return sum(kept) / len(kept) if kept else None


def summarise(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    """The averages over all questions (missing scores are left out)."""
    return {
        "top8": sum(bool(row["top8"]) for row in rows) / len(rows) if rows else 0.0,
        "faithfulness": _mean([row.get("faithfulness") for row in rows]),
        "citation_accuracy": _mean([row.get("citation_accuracy") for row in rows]),
    }


# --- Embedding cache ----------------------------------------------------------------------


class EmbeddingCache:
    """Vectors by text, kept in a JSON-lines file (one file per embedding model)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.vectors: dict[str, list[float]] = {}
        if path.exists():
            for row in _jsonl(path):
                self.vectors[row["key"]] = row["vector"]

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def embed(
        self, texts: list[str], embed: Callable[[list[str]], list[list[float]]]
    ) -> list[list[float]]:
        """The vectors of `texts`; only texts not seen before are embedded (and saved)."""
        missing = [t for t in dict.fromkeys(texts) if self._key(t) not in self.vectors]
        if missing:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as file:
                for text, vector in zip(missing, embed(missing), strict=True):
                    vector = [float(v) for v in vector]
                    self.vectors[self._key(text)] = vector
                    file.write(json.dumps({"key": self._key(text), "vector": vector}) + "\n")
        return [self.vectors[self._key(t)] for t in texts]


# --- Ragas judge --------------------------------------------------------------------------


class GatewayJudge(InstructorBaseRagasLLM):
    """Ragas' LLM interface on Lumen's gateway: the profile's chat model, JSON answers."""

    def __init__(self, gateway: Gateway, profile: Profile) -> None:
        self.gateway = gateway
        self.profile = replace(profile, helper_model=profile.chat_model)

    async def agenerate(self, prompt: str, response_model: type[T]) -> T:
        result: T = await self.gateway.complete_json(self.profile, prompt, response_model)
        return result

    def generate(self, prompt: str, response_model: type[T]) -> T:
        return asyncio.run(self.agenerate(prompt, response_model))


async def faithfulness(
    judge: GatewayJudge, question: str, answer: str, contexts: list[str]
) -> float | None:
    """Ragas faithfulness (0-1) of `answer` to `contexts`; None if it can't be scored."""
    try:
        result = await Faithfulness(llm=judge).ascore(
            user_input=question, response=answer, retrieved_contexts=contexts
        )
    except Exception as error:  # noqa: BLE001 - one failed question must not stop the run
        print(f"  faithfulness not scored: {type(error).__name__}: {error}", flush=True)
        return None
    value = float(result.value)
    return None if math.isnan(value) else value


# --- Running ------------------------------------------------------------------------------


async def _load_documents(
    conn: asyncpg.Connection, settings: Settings, documents: list[dict[str, Any]]
) -> int:
    """Extract, chunk, embed (cached) and store the documents; returns the chunk count."""
    extractor, chunker = PlainExtractor(settings), make_chunker(settings)
    embedder = start_embedder(settings)
    model = re.sub(
        r"[^A-Za-z0-9.-]+", "_", f"{settings.search.embedder}-{settings.search.embedding_model}"
    )
    cache = EmbeddingCache(CACHE / f"{model}-{settings.search.embedding_dimensions}.jsonl")
    source = uuid7()
    await conn.execute(
        "INSERT INTO connectors (id, type, name, config) VALUES ($1, 'upload', 'Eval', '{}')",
        source,
    )
    count = 0
    with tempfile.TemporaryDirectory() as folder:
        for document in documents:
            path = Path(folder) / f"{document['id']}.md"
            path.write_text(f"# {document['title']}\n\n{document['text']}", encoding="utf-8")
            chunks = chunker.split(extractor.extract(path), document["title"])
            texts = [embedding_text(document["title"], chunk) for chunk in chunks]
            vectors = cache.embed(texts, embedder.embed_documents)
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


async def _open_judge(settings: Settings) -> tuple[Gateway, Profile] | str:
    """The gateway and default profile from the Lumen database, or why there is none."""
    try:
        conn = await asyncpg.connect(dsn_for(settings.database.admin_url, settings), timeout=10)
    except Exception as error:  # noqa: BLE001
        return f"Lumen database not reachable ({type(error).__name__})"
    try:
        box = await load_box(conn, settings)
        gateway = Gateway(await load_providers(conn), box, settings.models.chat_timeout_seconds)
        return gateway, await load_profile(conn)
    except Exception as error:  # noqa: BLE001
        return f"no model profile ({type(error).__name__}: {error})"
    finally:
        await conn.close()


async def _answer(gateway: Gateway, profile: Profile, question: str, sources: list[Source]) -> str:
    messages = build_messages(Persona(), sources, [], [], question)
    text = ""
    async for event in gateway.stream_chat(profile, messages):
        if isinstance(event, TextDelta):
            text += event.text
    return text


async def evaluate(
    dsn: str, settings: Settings, dataset: str, judge: tuple[Gateway, Profile] | None
) -> list[dict[str, Any]]:
    """One row of scores per question."""
    documents, questions = load_dataset(dataset)
    reranker = make_reranker(settings)
    ragas_judge = GatewayJudge(*judge) if judge else None
    rows: list[dict[str, Any]] = []
    conn = await asyncpg.connect(dsn)
    try:
        started = time.perf_counter()
        chunks = await _load_documents(conn, settings, documents)
        print(
            f"Loaded {len(documents)} documents, {chunks} chunks in "
            f"{time.perf_counter() - started:.0f} s",
            flush=True,
        )
        embedder = start_embedder(settings)
        visible = visible_chunks(["everyone"])
        for number, question in enumerate(questions, 1):
            text, expected = question["question"], set(question["expected_docs"])
            vector = embedder.embed_query(text)
            async with user_session(conn, visible.principals):
                hits = await hybrid_search(
                    conn, vector, text, visible, language=settings.search.language
                )
            ranked = rerank_hits(reranker, text, hits, settings)
            ranked_docs = list(dict.fromkeys(r.hit.external_id for r in ranked))
            row: dict[str, Any] = {
                "id": question["id"],
                "expected_docs": sorted(expected),
                "found_docs": ranked_docs[:TOP_K],
                "top8": first_hit_within(ranked_docs, expected, TOP_K),
                "faithfulness": None,
                "citation_accuracy": None,
            }
            if judge and ragas_judge and ranked:
                kept = ranked[: settings.search.max_sources]
                sources = [
                    Source(
                        n=i + 1,
                        chunk_id=r.hit.chunk_id,
                        document_id=r.hit.document_id,
                        title=r.hit.title,
                        heading=r.hit.heading,
                        url=r.hit.url,
                        updated_at=r.hit.updated_at,
                        text=r.hit.text,
                        rrf_score=r.hit.score,
                        rerank_score=r.rerank_score,
                    )
                    for i, r in enumerate(kept)
                ]
                try:
                    answer = await _answer(*judge, text, sources)
                except Exception as error:  # noqa: BLE001
                    print(f"  {question['id']}: no answer ({type(error).__name__})", flush=True)
                else:
                    answer, cited = clean_citations(answer, {s.n for s in sources})
                    cited_docs = [kept[n - 1].hit.external_id for n in cited]
                    row["answer"] = answer
                    row["cited_docs"] = cited_docs
                    row["citation_accuracy"] = citation_accuracy(cited_docs, expected)
                    row["faithfulness"] = await faithfulness(
                        ragas_judge, text, answer, [s.text for s in sources]
                    )
            rows.append(row)
            print(f"[{number}/{len(questions)}] {question['id']} top8={row['top8']}", flush=True)
    finally:
        await conn.close()
    return rows


async def _drop(admin_url: str, name: str) -> None:
    conn = await asyncpg.connect(admin_url)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await conn.close()


def _score(value: float | None) -> str:
    return "skipped" if value is None else f"{value:.3f}"


def main() -> None:
    """Create a temporary database, score the dataset, print and save the report."""
    parser = argparse.ArgumentParser(description="Lumen quality tests (task 5.7).")
    parser.add_argument("--dataset", default="reference", choices=["reference"])
    parser.add_argument(
        "--admin-url",
        default=os.environ.get("LUMEN_EVAL_ADMIN_URL", "postgresql://postgres@localhost/postgres"),
        help="A Postgres superuser login for the temporary database (or LUMEN_EVAL_ADMIN_URL).",
    )
    parser.add_argument("--no-answers", action="store_true", help="Score the search only.")
    args = parser.parse_args()

    settings = load_settings()
    load_plugins()
    judge = None
    skipped = "--no-answers" if args.no_answers else None
    if not args.no_answers:
        opened = asyncio.run(_open_judge(settings))
        if isinstance(opened, str):
            skipped = opened
        else:
            judge = opened

    name = f"lumen_eval_{uuid.uuid4().hex[:8]}"
    asyncio.run(setup.create_database_and_roles(args.admin_url, name, dict.fromkeys(setup.ROLES)))
    dsn = urlunsplit(urlsplit(args.admin_url)._replace(path=f"/{name}"))
    try:
        migrate(dsn, "head", role="lumen_migrator")
        rows = asyncio.run(evaluate(dsn, settings, args.dataset, judge))
    finally:
        asyncio.run(_drop(args.admin_url, name))

    summary = summarise(rows)
    model = judge[1].chat_model if judge else None
    print(
        f"\nDataset: {args.dataset}  questions: {len(rows)}  "
        f"reranker: {settings.search.reranker}  chat model: {model or 'none'}"
    )
    if skipped:
        print(f"Answers skipped: {skipped}")
    print(f"{'right source in top 8':26}{_score(summary['top8']):>9}   target >= {TARGETS['top8']}")
    print(
        f"{'faithfulness (Ragas)':26}{_score(summary['faithfulness']):>9}   target >= "
        f"{TARGETS['faithfulness']}"
    )
    print(f"{'citation accuracy':26}{_score(summary['citation_accuracy']):>9}")

    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    report = REPORTS / f"{args.dataset}-{stamp}.json"
    report.write_text(
        json.dumps(
            {
                "dataset": args.dataset,
                "created_at": stamp,
                "embedder": f"{settings.search.embedder}:{settings.search.embedding_model}",
                "reranker": settings.search.reranker,
                "chat_model": model,
                "answers_skipped": skipped,
                "targets": TARGETS,
                "summary": summary,
                "questions": rows,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Report: {report}")


if __name__ == "__main__":
    main()
