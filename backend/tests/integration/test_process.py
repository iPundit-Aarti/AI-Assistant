"""Processing documents end to end (task 1.10 Check): `lumen ingest`, then the worker's
`process_document` job extracts, screens, decides access, chunks, embeds and saves.

Everyday tests use the fake embedder, a small keyword screener and the plain extractor
in this process (no models). `test_check_salary_sheet_is_held_with_presidio` runs the
real Docling + Presidio path (marked `models`)."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import structlog
from typer.testing import CliRunner, Result

from lumen.config import Settings
from lumen.db.migrate import migrate
from lumen.jobs import pool
from lumen.jobs.worker import WorkerOptions, run_worker
from lumen.plugins.embedders.fake import FakeEmbedder
from lumen.plugins.registry import EXTRACTORS, PII_SCREENERS, load_plugins, register_pii_screener
from lumen.plugins.types import Block, Finding, Findings, PiiScreener

from ..conftest import MemoryKeyring

FAST = WorkerOptions(poll_seconds=0.05, backoff_seconds=0, housekeeping_seconds=0.2)
PII_FIXTURES = Path(__file__).parents[1] / "fixtures" / "pii"
runner = CliRunner()


if "keyword_test" not in PII_SCREENERS.names():

    @register_pii_screener("keyword_test")
    class KeywordScreener(PiiScreener):
        """Tests only: two known names are people, 5-digit numbers in a text that mentions
        salary are salaries; both together are sensitive."""

        NAMES = re.compile(r"Alice Smith|Bob Jones")
        AMOUNT = re.compile(r"\b\d{5,}\b")

        def screen(self, text: str) -> Findings:
            items = [Finding("PERSON", m.start(), m.end(), 0.9) for m in self.NAMES.finditer(text)]
            if "salary" in text.lower():
                items += [
                    Finding("SALARY", m.start(), m.end(), 0.9) for m in self.AMOUNT.finditer(text)
                ]
            kinds = {item.entity_type for item in items}
            sensitive = ("PERSON + SALARY",) if {"PERSON", "SALARY"} <= kinds else ()
            return Findings(tuple(items), sensitive)

        def redact(self, text: str, findings: Findings) -> str:
            for item in sorted(findings.items, key=lambda f: f.start, reverse=True):
                text = f"{text[: item.start]}[{item.entity_type}]{text[item.end :]}"
            return text


@pytest.fixture
def setup(
    fresh_database: str,
    lumen_home: Path,
    memory_keyring: MemoryKeyring,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    migrate(fresh_database, "head", role="lumen_migrator")
    memory_keyring.set_password(
        "lumen", "master-key", base64.urlsafe_b64encode(os.urandom(32)).decode()
    )
    values = {
        "database": {"worker_url": fresh_database, "admin_url": fresh_database},
        "storage": {"files_path": str(tmp_path / "files")},
        "search": {"embedder": "fake"},
        "ingest": {"pii_screener": "keyword_test"},
    }
    config = tmp_path / "lumen.yaml"
    config.write_text(json.dumps(values), encoding="utf-8")

    async def inline(function: Callable[..., Any], *args: Any, **_: Any) -> Any:
        return await asyncio.to_thread(function, *args)

    # CPU steps run in this process (a spawned pool would not see the test screener).
    monkeypatch.setattr(pool, "run_in_process", inline)
    # Everyday tests extract with the plain extractor only (Docling loads models).
    load_plugins()
    monkeypatch.delitem(EXTRACTORS.classes, "docling")
    calls: list[int] = []
    original = FakeEmbedder.embed_documents

    def counting(self: FakeEmbedder, texts: list[str]) -> list[list[float]]:
        calls.append(len(texts))
        return original(self, texts)

    monkeypatch.setattr(FakeEmbedder, "embed_documents", counting)
    docs = tmp_path / "docs"
    docs.mkdir()
    return {
        "dsn": fresh_database,
        "config": config,
        "settings": Settings.model_validate(values),
        "embed_calls": calls,
        "docs": docs,
    }


def write_docs(folder: Path) -> None:
    (folder / "travel.md").write_text(
        "# Travel policy\n\n## Hotels\n\nUp to 120 EUR per night.\n\n"
        "## Trains\n\nSecond class for trips under four hours.\n",
        encoding="utf-8",
    )
    (folder / "office.md").write_text(
        "# Office\n\nThe office opens at 8 and closes at 18.\n", encoding="utf-8"
    )
    (folder / "salaries.csv").write_text(
        "Name,Salary\nAlice Smith,85000\nBob Jones,72000\n", encoding="utf-8"
    )


def cli(setup: dict[str, Any], *args: str) -> Result:
    from lumen.cli import app  # noqa: PLC0415

    try:
        return runner.invoke(app, ["--config", str(setup["config"]), *args])
    finally:
        structlog.reset_defaults()  # the command logged to the runner's stderr, now closed


def query(dsn: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return list(await conn.fetch(sql, *args))
        finally:
            await conn.close()

    return asyncio.run(run())


async def work_until_done(setup: dict[str, Any], limit_seconds: float = 60) -> None:
    """Run the worker until no process_document job is waiting or running."""
    stop = asyncio.Event()
    task = asyncio.create_task(
        run_worker(setup["settings"], stop, options=FAST, dsn=setup["dsn"], worker_id="t")
    )
    conn = await asyncpg.connect(setup["dsn"])
    try:
        async with asyncio.timeout(limit_seconds):
            while await conn.fetchval(
                "SELECT count(*) FROM jobs WHERE kind = 'process_document' "
                "AND status IN ('queued', 'running')"
            ):
                await asyncio.sleep(0.05)
    finally:
        stop.set()
        await task
        await conn.close()


def ingest_and_process(setup: dict[str, Any], *args: str) -> Result:
    result = cli(setup, "ingest", *(args or (str(setup["docs"]),)))
    assert result.exit_code in (0, 1), result.output
    asyncio.run(work_until_done(setup))
    return result


def documents(dsn: str) -> dict[str, asyncpg.Record]:
    rows = query(
        dsn,
        "SELECT d.*, (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count "
        "FROM documents d",
    )
    return {row["title"]: row for row in rows}


def chunk_ids(dsn: str, title: str) -> list[uuid.UUID]:
    rows = query(
        dsn,
        "SELECT c.id FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE d.title = $1 ORDER BY c.position",
        title,
    )
    return [row["id"] for row in rows]


def test_check_ingested_documents_become_indexed_with_chunks_and_embeddings(
    setup: dict[str, Any],
) -> None:
    write_docs(setup["docs"])
    ingest_and_process(setup)
    docs = documents(setup["dsn"])
    for title in ("travel.md", "office.md"):
        doc = docs[title]
        assert doc["status"] == "indexed", doc["error"]
        assert doc["pii_status"] == "clean"
        assert doc["chunk_count"] > 0
        assert doc["version"] == 1 and doc["indexed_at"] is not None
        assert doc["content_hash"] and doc["error"] is None
        assert doc["access"] == ["everyone"]  # the source's default access
    chunks = query(
        setup["dsn"],
        "SELECT c.access, c.heading, c.text, c.token_count, vector_dims(c.embedding) AS dims "
        "FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.title = 'travel.md' "
        "ORDER BY c.position",
    )
    assert {c["dims"] for c in chunks} == {1024}
    assert {tuple(c["access"]) for c in chunks} == {("everyone",)}
    assert any(c["heading"] and "Hotels" in c["heading"] for c in chunks)
    assert all(c["token_count"] > 0 for c in chunks)
    jobs = query(setup["dsn"], "SELECT status FROM jobs WHERE kind = 'process_document'")
    assert {j["status"] for j in jobs} == {"done"}


def test_check_salary_sheet_is_held_with_no_chunks(setup: dict[str, Any]) -> None:
    write_docs(setup["docs"])
    ingest_and_process(setup)
    sheet = documents(setup["dsn"])["salaries.csv"]
    assert (sheet["status"], sheet["pii_status"]) == ("held", "held")
    assert sheet["chunk_count"] == 0
    findings = json.loads(sheet["pii_findings"])
    assert findings["sensitive"] == ["PERSON + SALARY"]
    assert findings["counts"] == {"PERSON": 2, "SALARY": 2}
    assert "Alice" not in sheet["pii_findings"]  # types and counts only, never values


@pytest.mark.models
def test_check_salary_sheet_is_held_with_presidio(
    setup: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real path: Docling extraction and Presidio screening of the 1.8 fixture."""
    from lumen.plugins.extractors.docling import DoclingExtractor  # noqa: PLC0415

    classes = {"docling": DoclingExtractor, **EXTRACTORS.classes}  # Docling first again
    monkeypatch.setattr(EXTRACTORS, "classes", classes)
    settings = setup["settings"].model_copy(
        update={"ingest": setup["settings"].ingest.model_copy(update={"pii_screener": "presidio"})}
    )
    setup["settings"] = settings
    ingest_and_process(setup, str(PII_FIXTURES / "salaries.xlsx"))
    sheet = documents(setup["dsn"])["salaries.xlsx"]
    assert (sheet["status"], sheet["pii_status"], sheet["chunk_count"]) == ("held", "held", 0)
    assert "PERSON + SALARY" in json.loads(sheet["pii_findings"])["sensitive"]


def test_check_reingesting_the_same_files_makes_no_embedding_calls(
    setup: dict[str, Any],
) -> None:
    write_docs(setup["docs"])
    ingest_and_process(setup)
    first_calls = len(setup["embed_calls"])
    before = {title: chunk_ids(setup["dsn"], title) for title in ("travel.md", "office.md")}
    assert first_calls > 0

    ingest_and_process(setup)
    assert len(setup["embed_calls"]) == first_calls  # no new embedding calls
    docs = documents(setup["dsn"])
    assert docs["travel.md"]["status"] == "indexed" and docs["travel.md"]["version"] == 1
    assert docs["salaries.csv"]["status"] == "held"  # still held, not re-screened
    for title, ids in before.items():
        assert chunk_ids(setup["dsn"], title) == ids


def test_check_changing_one_file_changes_only_its_chunks(setup: dict[str, Any]) -> None:
    write_docs(setup["docs"])
    ingest_and_process(setup)
    office_before = chunk_ids(setup["dsn"], "office.md")
    travel_before = chunk_ids(setup["dsn"], "travel.md")

    (setup["docs"] / "travel.md").write_text(
        "# Travel policy\n\n## Hotels\n\nUp to 150 EUR per night.\n", encoding="utf-8"
    )
    ingest_and_process(setup)
    assert chunk_ids(setup["dsn"], "office.md") == office_before
    travel_after = chunk_ids(setup["dsn"], "travel.md")
    assert not set(travel_after) & set(travel_before)
    docs = documents(setup["dsn"])
    assert (docs["travel.md"]["version"], docs["office.md"]["version"]) == (2, 1)
    texts = query(
        setup["dsn"],
        "SELECT c.text FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE d.title = 'travel.md'",
    )
    assert any("150 EUR" in t["text"] for t in texts)
    assert not any("120 EUR" in t["text"] for t in texts)


def test_check_deleting_removes_the_chunks(setup: dict[str, Any]) -> None:
    write_docs(setup["docs"])
    ingest_and_process(setup)
    travel = documents(setup["dsn"])["travel.md"]
    result = cli(setup, "documents", "delete", str(travel["id"]))
    assert result.exit_code == 0, result.output
    assert "Deleted 1 document" in result.output

    doc = documents(setup["dsn"])["travel.md"]
    assert (doc["status"], doc["chunk_count"], doc["content_hash"]) == ("deleted", 0, None)
    (cleanup,) = query(
        setup["dsn"],
        "SELECT payload, run_after - now() AS wait FROM jobs WHERE kind = 'delete_original'",
    )
    assert json.loads(cleanup["payload"])["file_path"] == travel["file_path"]
    assert cleanup["wait"].days == 6  # the original goes after 7 days (DESIGN §8.8)
    assert documents(setup["dsn"])["office.md"]["chunk_count"] > 0  # others untouched

    # Uploading it again brings it back (the hash was cleared, so it is processed again).
    ingest_and_process(setup)
    assert documents(setup["dsn"])["travel.md"]["status"] == "indexed"


def test_check_a_concurrent_reader_never_sees_a_mix(setup: dict[str, Any]) -> None:
    """Each version has many chunks that all carry the version's word. A reader polling
    during re-processing must always see one complete version."""
    path = setup["docs"] / "long.md"

    def write(word: str) -> None:
        sections = [f"## Part {i}\n\n{word} " + "lorem ipsum dolor " * 40 for i in range(30)]
        path.write_text("# Long\n\n" + "\n\n".join(sections), encoding="utf-8")

    write("alpha")
    ingest_and_process(setup)
    counts = {len(chunk_ids(setup["dsn"], "long.md"))}

    async def scenario() -> tuple[int, set[tuple[str, ...]]]:
        seen: set[tuple[str, ...]] = set()
        reads = 0
        stop = asyncio.Event()
        conn = await asyncpg.connect(setup["dsn"])

        async def reader() -> None:
            nonlocal reads
            while not stop.is_set():
                rows = await conn.fetch(
                    "SELECT c.text FROM chunks c JOIN documents d ON d.id = c.document_id "
                    "WHERE d.title = 'long.md'"
                )
                words = {w for r in rows for w in ("alpha", "beta", "gamma") if w in r["text"]}
                seen.add(tuple(sorted(words)))
                counts.add(len(rows))
                reads += 1

        task = asyncio.create_task(reader())
        try:
            for word in ("beta", "gamma"):
                write(word)
                result = await asyncio.to_thread(cli, setup, "ingest", str(setup["docs"]))
                assert result.exit_code == 0, result.output
                await work_until_done(setup)
        finally:
            stop.set()
            await task
            await conn.close()
        return reads, seen

    reads, seen = asyncio.run(scenario())
    assert reads > 10
    assert seen <= {("alpha",), ("beta",), ("gamma",)}  # never two versions at once
    assert ("gamma",) in seen
    assert len(counts) == 1  # never a half-written set of chunks


def test_access_comes_from_override_then_rules_then_default(setup: dict[str, Any]) -> None:
    (setup["docs"] / "HR").mkdir()
    (setup["docs"] / "HR" / "leave.md").write_text("# Leave\n\n25 days.\n", encoding="utf-8")
    (setup["docs"] / "HR" / "Pay").mkdir()
    (setup["docs"] / "HR" / "Pay" / "bands.md").write_text("# Bands\n\nA to F.\n", encoding="utf-8")
    (setup["docs"] / "menu.md").write_text("# Menu\n\nSoup.\n", encoding="utf-8")
    assert cli(setup, "ingest", str(setup["docs"]), "--access", "role:staff").exit_code == 0
    folder = setup["docs"].name
    query(
        setup["dsn"],
        "INSERT INTO access_rules (id, connector_id, path_prefix, access) "
        "SELECT gen_random_uuid(), id, $1, $2::text[] FROM connectors UNION ALL "
        "SELECT gen_random_uuid(), id, $3, $4::text[] FROM connectors",
        f"/{folder}/HR/",
        ["role:hr"],
        f"/{folder}/HR/Pay/",
        ["role:payroll"],
    )
    query(
        setup["dsn"],
        "UPDATE documents SET access_override = $1 WHERE title = 'menu.md'",
        ["user:00000000-0000-0000-0000-000000000001"],
    )
    asyncio.run(work_until_done(setup))
    docs = documents(setup["dsn"])
    assert docs["leave.md"]["access"] == ["role:hr"]
    assert docs["bands.md"]["access"] == ["role:payroll"]  # the longest prefix wins
    assert docs["menu.md"]["access"] == ["user:00000000-0000-0000-0000-000000000001"]
    rows = query(
        setup["dsn"],
        "SELECT DISTINCT d.title, c.access FROM chunks c JOIN documents d ON d.id = c.document_id",
    )
    assert {r["title"]: r["access"] for r in rows} == {t: docs[t]["access"] for t in docs}

    # An unchanged file whose rule changed: only the access is updated, in chunks too.
    query(setup["dsn"], "DELETE FROM access_rules WHERE path_prefix = $1", f"/{folder}/HR/Pay/")
    ingest_and_process(setup, str(setup["docs"]))
    assert documents(setup["dsn"])["bands.md"]["access"] == ["role:hr"]
    rows = query(
        setup["dsn"],
        "SELECT DISTINCT c.access FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE d.title = 'bands.md'",
    )
    assert [r["access"] for r in rows] == [["role:hr"]]


def test_source_permissions_without_permissions_mean_nobody(setup: dict[str, Any]) -> None:
    (setup["docs"] / "a.md").write_text("# A\n\nText.\n", encoding="utf-8")
    assert cli(setup, "ingest", str(setup["docs"])).exit_code == 0
    query(setup["dsn"], "UPDATE connectors SET access_mode = 'source_permissions'")
    asyncio.run(work_until_done(setup))
    doc = documents(setup["dsn"])["a.md"]
    assert doc["access"] == [] and doc["status"] == "indexed"  # fail closed (§6.3)


def test_redact_policy_replaces_personal_data(setup: dict[str, Any]) -> None:
    write_docs(setup["docs"])
    assert cli(setup, "ingest", str(setup["docs"])).exit_code == 0
    query(setup["dsn"], "UPDATE connectors SET pii_policy = 'redact'")
    asyncio.run(work_until_done(setup))
    sheet = documents(setup["dsn"])["salaries.csv"]
    assert (sheet["status"], sheet["pii_status"]) == ("indexed", "redacted")
    texts = " ".join(
        r["text"]
        for r in query(
            setup["dsn"],
            "SELECT c.text FROM chunks c JOIN documents d ON d.id = c.document_id "
            "WHERE d.title = 'salaries.csv'",
        )
    )
    assert "Alice" not in texts and "85000" not in texts
    assert "[PERSON]" in texts and "[SALARY]" in texts


def test_allow_policy_skips_screening(setup: dict[str, Any]) -> None:
    write_docs(setup["docs"])
    assert cli(setup, "ingest", str(setup["docs"])).exit_code == 0
    query(setup["dsn"], "UPDATE connectors SET pii_policy = 'allow'")
    asyncio.run(work_until_done(setup))
    sheet = documents(setup["dsn"])["salaries.csv"]
    assert (sheet["status"], sheet["pii_status"]) == ("indexed", "approved")
    assert sheet["pii_findings"] is None


def test_a_file_that_cannot_be_read_fails_with_a_readable_error(setup: dict[str, Any]) -> None:
    (setup["docs"] / "broken.pdf").write_bytes(b"%PDF-1.4 this is not really a PDF")
    (setup["docs"] / "empty.md").write_text("   \n", encoding="utf-8")
    ingest_and_process(setup)
    docs = documents(setup["dsn"])
    assert docs["broken.pdf"]["status"] == "failed"
    assert docs["broken.pdf"]["error"].startswith("Extracting text failed:")
    assert docs["empty.md"]["status"] == "failed"
    assert "no text" in docs["empty.md"]["error"].lower()
    # A file that can never be read is not retried five times.
    jobs = query(setup["dsn"], "SELECT status, attempts FROM jobs")
    assert {(j["status"], j["attempts"]) for j in jobs} == {("done", 1)}


def test_a_deleted_document_is_not_brought_back_by_a_waiting_job(setup: dict[str, Any]) -> None:
    (setup["docs"] / "a.md").write_text("# A\n\nText.\n", encoding="utf-8")
    assert cli(setup, "ingest", str(setup["docs"])).exit_code == 0
    doc = documents(setup["dsn"])["a.md"]
    assert cli(setup, "documents", "delete", str(doc["id"])).exit_code == 0
    asyncio.run(work_until_done(setup))
    doc = documents(setup["dsn"])["a.md"]
    assert (doc["status"], doc["chunk_count"]) == ("deleted", 0)


def test_sources_and_documents_commands_list_status(setup: dict[str, Any]) -> None:
    write_docs(setup["docs"])
    ingest_and_process(setup)
    result = cli(setup, "sources")
    assert result.exit_code == 0, result.output
    assert "Uploads" in result.output and "upload" in result.output
    assert "indexed 2" in result.output and "held 1" in result.output

    result = cli(setup, "documents")
    assert result.exit_code == 0, result.output
    for title in ("travel.md", "office.md", "salaries.csv"):
        assert title in result.output
    result = cli(setup, "documents", "--status", "held")
    assert "salaries.csv" in result.output and "travel.md" not in result.output
    result = cli(setup, "documents", "--source", "Nope")
    assert result.exit_code == 2 and "No source called 'Nope'" in result.output


def test_unknown_document_cannot_be_deleted(setup: dict[str, Any]) -> None:
    result = cli(setup, "documents", "delete", str(uuid.uuid4()))
    assert result.exit_code == 1
    assert "Not found" in result.output


def test_blocks_survive_the_round_trip() -> None:
    """The process pool sends Blocks between processes: they must pickle."""
    import pickle  # noqa: PLC0415

    block = Block("heading", "Title", level=1)
    assert pickle.loads(pickle.dumps(block)) == block  # noqa: S301


def test_two_jobs_for_one_document_never_run_at_once(setup: dict[str, Any]) -> None:
    """A follow-up job (queued when a file is uploaded again while its job runs) waits
    for the running one, so the document is extracted and embedded only once."""
    (setup["docs"] / "a.md").write_text("# A\n\nSome text.\n", encoding="utf-8")
    assert cli(setup, "ingest", str(setup["docs"])).exit_code == 0
    (doc,) = query(setup["dsn"], "SELECT id FROM documents")
    query(
        setup["dsn"],
        "INSERT INTO jobs (kind, payload, priority, unique_key) "
        "VALUES ('process_document', $1::jsonb, 10, $2)",
        json.dumps({"document_id": str(doc["id"])}),
        f"process_document:{doc['id']}:again",
    )
    asyncio.run(work_until_done(setup))  # the worker runs both kinds of slot at once
    assert len(setup["embed_calls"]) == 1  # embedded once, not twice
    row = documents(setup["dsn"])["a.md"]
    assert (row["status"], row["version"]) == ("indexed", 1)
    jobs = query(setup["dsn"], "SELECT status FROM jobs WHERE kind = 'process_document'")
    assert [j["status"] for j in jobs] == ["done", "done"]


def test_unknown_status_is_refused(setup: dict[str, Any]) -> None:
    result = cli(setup, "documents", "--status", "done")
    assert result.exit_code == 2
    assert "unknown status 'done'" in result.output


def test_delete_prints_no_log_lines(setup: dict[str, Any]) -> None:
    (setup["docs"] / "a.md").write_text("# A\n\nText.\n", encoding="utf-8")
    assert cli(setup, "ingest", str(setup["docs"])).exit_code == 0
    doc = documents(setup["dsn"])["a.md"]
    result = cli(setup, "documents", "delete", str(doc["id"]))
    assert result.output.strip() == "Deleted 1 document(s)."
