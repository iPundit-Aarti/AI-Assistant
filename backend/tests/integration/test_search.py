"""Search (task 1.11 Check): exact product codes are found by the keyword part,
paraphrased questions by the vector part, and `--as everyone` never sees chunks
restricted to `role:finance` (property test with random data)."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import structlog
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from typer.testing import CliRunner, Result

from lumen.access.filters import visible_chunks
from lumen.config import Settings
from lumen.db.migrate import migrate
from lumen.db.session import user_session
from lumen.ids import uuid7
from lumen.plugins.embedders.fake import FakeEmbedder
from lumen.plugins.types import Chunk, embedding_text
from lumen.search.hybrid import hybrid_search

from ..conftest import MemoryKeyring

SETTINGS = Settings.model_validate({"search": {"embedder": "fake"}})
EMBEDDER = FakeEmbedder(SETTINGS)
PRINCIPALS = [
    "everyone",
    "role:finance",
    "role:hr",
    "group:sales",
    "user:00000000-0000-0000-0000-000000000007",
]
runner = CliRunner()


def vector_text(vector: list[float]) -> str:
    return "[" + ",".join(f"{v:.6g}" for v in vector) + "]"


async def add_document(
    conn: asyncpg.Connection,
    title: str,
    texts: list[str],
    access: list[str],
    *,
    source: str = "Wiki",
    path: str | None = None,
) -> list[Any]:
    """A source (reused by name), an indexed document and its chunks, embedded with the
    fake embedder exactly as processing would (title + heading + text)."""
    source_id = await conn.fetchval("SELECT id FROM connectors WHERE name = $1", source)
    if source_id is None:
        source_id = uuid7()
        await conn.execute(
            "INSERT INTO connectors (id, type, name, config) VALUES ($1, 'upload', $2, '{}')",
            source_id,
            source,
        )
    document_id = uuid7()
    await conn.execute(
        "INSERT INTO documents (id, connector_id, external_id, path, title, access, status) "
        "VALUES ($1, $2, $3, $4, $3, $5, 'indexed')",
        document_id,
        source_id,
        title,
        path or f"/{title}",
        access,
    )
    ids = []
    for position, text in enumerate(texts):
        chunk = Chunk(position=position, text=text, token_count=len(text.split()))
        (vector,) = EMBEDDER.embed_documents([embedding_text(title, chunk)])
        chunk_id = uuid7()
        await conn.execute(
            "INSERT INTO chunks (id, document_id, position, text, token_count, access, embedding) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7::halfvec)",
            chunk_id,
            document_id,
            position,
            text,
            chunk.token_count,
            access,
            vector_text(vector),
        )
        ids.append(chunk_id)
    return ids


@pytest.fixture
def db(fresh_database: str) -> str:
    migrate(fresh_database, "head", role="lumen_migrator")
    return fresh_database


async def search(
    conn: asyncpg.Connection,
    question: str,
    principals: list[str],
    vector: list[float] | None = None,
) -> list[Any]:
    async with user_session(conn, principals):
        return await hybrid_search(
            conn,
            vector or EMBEDDER.embed_query(question),
            question,
            visible_chunks(principals),
            language="english",
        )


def test_check_exact_product_codes_are_found_by_the_keyword_part(db: str) -> None:
    async def scenario() -> list[Any]:
        conn = await asyncpg.connect(db)
        try:
            await add_document(
                conn, "Pump manual", ["Pump XR-4471-B runs at 3 bar maximum."], ["everyone"]
            )
            await add_document(
                conn, "Valve manual", ["Valve XR-4472 is for cold water only."], ["everyone"]
            )
            for i in range(30):
                await add_document(
                    conn, f"Note {i}", [f"Meeting notes number {i} about pumps."], ["everyone"]
                )
            return await search(conn, "XR-4471-B", ["everyone"])
        finally:
            await conn.close()

    hits = asyncio.run(scenario())
    assert hits[0].title == "Pump manual"
    assert hits[0].keyword_rank == 1


def test_check_paraphrased_questions_are_found_by_the_vector_part(db: str) -> None:
    """No word of the question appears in the chunk, so only the vector part can find it.
    (The fake embedder has no meaning, so the question's vector is set to the chunk's own;
    the real model is tested in test_check_paraphrase_with_the_real_model.)"""

    async def scenario() -> list[Any]:
        conn = await asyncpg.connect(db)
        try:
            await add_document(
                conn, "Travel policy", ["Hotels up to 120 EUR per night."], ["everyone"]
            )
            for i in range(30):
                await add_document(conn, f"Other {i}", [f"Unrelated text {i}."], ["everyone"])
            (target,) = EMBEDDER.embed_documents(
                [embedding_text("Travel policy", Chunk(0, "Hotels up to 120 EUR per night.", 6))]
            )
            return await search(conn, "how much may I spend sleeping away", ["everyone"], target)
        finally:
            await conn.close()

    hits = asyncio.run(scenario())
    assert hits[0].title == "Travel policy"
    assert (hits[0].vector_rank, hits[0].keyword_rank) == (1, None)


@pytest.mark.models
def test_check_paraphrase_with_the_real_model(db: str) -> None:
    from lumen.plugins.registry import start_embedder  # noqa: PLC0415

    real = start_embedder(Settings())

    async def scenario() -> list[Any]:
        conn = await asyncpg.connect(db)
        try:
            for title, text in [
                ("Travel policy", "Employees may book hotels for up to 120 EUR per night."),
                ("Canteen", "Lunch is served from 12:00 to 14:00 on weekdays."),
                ("Parking", "Visitors park in area C next to the main gate."),
            ]:
                chunk = Chunk(0, text, len(text.split()))
                (vector,) = real.embed_documents([embedding_text(title, chunk)])
                source = await conn.fetchval("SELECT id FROM connectors LIMIT 1")
                if source is None:
                    source = uuid7()
                    await conn.execute(
                        "INSERT INTO connectors (id, type, name, config) "
                        "VALUES ($1, 'upload', 'W', '{}')",
                        source,
                    )
                doc = uuid7()
                await conn.execute(
                    "INSERT INTO documents (id, connector_id, external_id, title, access, status) "
                    "VALUES ($1, $2, $3, $3, '{everyone}', 'indexed')",
                    doc,
                    source,
                    title,
                )
                await conn.execute(
                    "INSERT INTO chunks (id, document_id, position, text, token_count, access, "
                    "embedding) VALUES ($1, $2, 0, $3, 5, '{everyone}', $4::halfvec)",
                    uuid7(),
                    doc,
                    text,
                    vector_text(vector),
                )
            question = "How much can I spend on accommodation on a business trip?"
            return await search(conn, question, ["everyone"], real.embed_query(question))
        finally:
            await conn.close()

    hits = asyncio.run(scenario())
    assert hits[0].title == "Travel policy"
    assert hits[0].keyword_rank is None  # found by meaning alone


# --as everyone never sees role:finance (property test with random data)

access_lists = st.lists(st.sampled_from(PRINCIPALS), min_size=0, max_size=3, unique=True)
documents_strategy = st.lists(
    st.tuples(st.sampled_from(["budget", "salary", "travel", "pump", "leave"]), access_lists),
    min_size=1,
    max_size=25,
)


@settings(
    max_examples=40,
    deadline=None,
    # too_slow: a busy machine (a full local run with Docling loaded) can make input
    # generation look slow; it says nothing about the access rule under test.
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    documents=documents_strategy,
    viewer=st.lists(st.sampled_from(PRINCIPALS), min_size=0, max_size=3, unique=True),
    question=st.sampled_from(["budget", "salary travel", "pump leave", "anything at all"]),
)
def test_check_nobody_sees_chunks_outside_their_principals(
    db: str, documents: list[tuple[str, list[str]]], viewer: list[str], question: str
) -> None:
    async def scenario() -> list[Any]:
        conn = await asyncpg.connect(db)
        try:
            await conn.execute("TRUNCATE chunks, documents, connectors CASCADE")
            for i, (word, access) in enumerate(documents):
                await add_document(conn, f"Doc {i}", [f"The {word} plan, part {i}."], access)
            return await search(conn, question, viewer)
        finally:
            await conn.close()

    hits = asyncio.run(scenario())
    for hit in hits:
        assert set(hit.access) & set(viewer), (hit.access, viewer)
    if viewer == ["everyone"]:
        assert not any(set(hit.access) <= {"role:finance"} for hit in hits)


def test_no_principals_means_nothing_is_visible(db: str) -> None:
    async def scenario() -> list[Any]:
        conn = await asyncpg.connect(db)
        try:
            await add_document(conn, "Open", ["The budget for everyone."], ["everyone"])
            return await search(conn, "budget", [])
        finally:
            await conn.close()

    assert asyncio.run(scenario()) == []


def test_user_session_sets_the_principals_for_the_transaction(db: str) -> None:
    async def scenario() -> tuple[str, str | None]:
        conn = await asyncpg.connect(db)
        try:
            async with user_session(conn, ["everyone", "role:finance"]):
                inside = await conn.fetchval("SELECT current_setting('lumen.principals', true)")
            outside = await conn.fetchval("SELECT current_setting('lumen.principals', true)")
            return inside, outside
        finally:
            await conn.close()

    inside, outside = asyncio.run(scenario())
    assert inside == "{everyone,role:finance}"
    assert outside in (None, "")  # only for that transaction


# lumen search


@pytest.fixture
def cli_setup(
    db: str, lumen_home: Path, memory_keyring: MemoryKeyring, tmp_path: Path
) -> dict[str, Any]:
    memory_keyring.set_password(
        "lumen", "master-key", base64.urlsafe_b64encode(os.urandom(32)).decode()
    )
    config = tmp_path / "lumen.yaml"
    config.write_text(
        json.dumps(
            {
                "database": {"url": db, "worker_url": db, "admin_url": db},
                "search": {"embedder": "fake"},
            }
        ),
        encoding="utf-8",
    )

    async def data() -> None:
        conn = await asyncpg.connect(db)
        try:
            await add_document(
                conn,
                "Budget 2027",
                ["The XR-9 budget is 4 million."],
                ["role:finance"],
                path="/Finance/budget.md",
            )
            await add_document(conn, "Canteen", ["The XR-9 canteen opens at noon."], ["everyone"])
            await conn.execute(
                "INSERT INTO access_rules (id, connector_id, path_prefix, access) "
                "SELECT $1, id, '/Finance/', '{role:finance}' FROM connectors",
                uuid7(),
            )
        finally:
            await conn.close()

    asyncio.run(data())
    return {"config": config, "db": db}


def cli(setup: dict[str, Any], *args: str) -> Result:
    from lumen.cli import app  # noqa: PLC0415

    try:
        return runner.invoke(app, ["--config", str(setup["config"]), "search", *args])
    finally:
        structlog.reset_defaults()


def test_search_command_as_everyone_and_as_finance(cli_setup: dict[str, Any]) -> None:
    result = cli(cli_setup, "XR-9")
    assert result.exit_code == 0, result.output
    assert "Canteen" in result.output and "Budget 2027" not in result.output

    result = cli(cli_setup, "XR-9", "--as", "everyone,role:finance")
    assert "Canteen" in result.output and "Budget 2027" in result.output


def test_search_command_explains_why_each_result_was_visible(cli_setup: dict[str, Any]) -> None:
    result = cli(cli_setup, "XR-9", "--as", "role:finance", "--explain")
    assert result.exit_code == 0, result.output
    assert "Budget 2027" in result.output
    assert "visible because: role:finance" in result.output
    assert "access from: rule /Finance/" in result.output
    assert "keyword #" in result.output and "vector #" in result.output


def test_switching_the_reranker_changes_search_explanation_scores(
    cli_setup: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from lumen.plugins.rerankers import sentence_transformers as reranker_plugin

    class TestModel:
        def predict(self, pairs: list[tuple[str, str]], **_: Any) -> list[float]:
            return [2.0] * len(pairs)

    monkeypatch.setattr(reranker_plugin, "load_model", lambda *_: TestModel())
    before = cli(cli_setup, "XR-9", "--explain")
    assert before.exit_code == 0, before.output
    assert "rerank off" in before.output

    async def save_reranker() -> None:
        conn = await asyncpg.connect(cli_setup["db"])
        try:
            await conn.execute(
                """
                INSERT INTO settings (key, value) VALUES ($1, $2::jsonb)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                """,
                "portal.search_ingest",
                json.dumps(
                    {
                        "search": {
                            "reranker": "sentence_transformers",
                            "reranker_model": "test/reranker",
                        }
                    }
                ),
            )
        finally:
            await conn.close()

    asyncio.run(save_reranker())
    after = cli(cli_setup, "XR-9", "--explain")
    assert after.exit_code == 0, after.output
    assert "rerank 0.881" in after.output
    assert "rerank off" not in after.output


def test_search_command_refuses_bad_principals(cli_setup: dict[str, Any]) -> None:
    result = cli(cli_setup, "XR-9", "--as", "finance")
    assert result.exit_code == 2
    assert "not a valid principal" in result.output


def test_search_command_says_when_nothing_was_found(cli_setup: dict[str, Any]) -> None:
    result = cli(cli_setup, "zebra unicorn", "--as", "group:nobody")
    assert result.exit_code == 0
    assert "No results" in result.output
