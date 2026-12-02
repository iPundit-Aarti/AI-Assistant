"""`lumen ingest` (task 1.9 Check): one queued document and one job per file; ZIP bombs
are rejected. Runs the real command against a real Postgres."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from typer.testing import CliRunner, Result

from lumen.config import Settings
from lumen.connectors.base import ConnectorContext
from lumen.connectors.file_server import FileServerConnector
from lumen.crypto import box
from lumen.db.migrate import migrate
from lumen.ids import uuid7
from lumen.ingest.delete import check_deletions
from lumen.ingest.intake import IngestReport
from lumen.ingest.intake import ingest as ingest_items
from lumen.storage import FileStore

from ..conftest import MemoryKeyring

FIXTURES = Path(__file__).parents[1] / "fixtures" / "docs"
SUPPORTED = {".docx", ".md", ".png", ".html", ".pdf", ".xlsx", ".pptx"}
runner = CliRunner()


@pytest.fixture
def setup(
    fresh_database: str, lumen_home: Path, memory_keyring: MemoryKeyring, tmp_path: Path
) -> dict[str, Any]:
    migrate(fresh_database, "head", role="lumen_migrator")
    memory_keyring.set_password(
        "lumen", "master-key", base64.urlsafe_b64encode(os.urandom(32)).decode()
    )
    files = tmp_path / "files"
    config = tmp_path / "lumen.yaml"
    config.write_text(
        json.dumps(
            {"database": {"worker_url": fresh_database}, "storage": {"files_path": str(files)}}
        ),
        encoding="utf-8",
    )
    return {"dsn": fresh_database, "config": config, "files": files}


def ingest(setup: dict[str, Any], *args: str) -> Result:
    from lumen.cli import app  # noqa: PLC0415

    return runner.invoke(app, ["--config", str(setup["config"]), "ingest", *args])


def query(dsn: str, sql: str) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetch(sql)
        finally:
            await conn.close()

    return asyncio.run(run())


def expected_ids() -> list[str]:
    return sorted(f"docs/{p.name}" for p in FIXTURES.iterdir() if p.suffix in SUPPORTED)


def test_check_one_queued_document_and_one_job_per_file(setup: dict[str, Any]) -> None:
    result = ingest(setup, str(FIXTURES))
    assert result.exit_code == 0, result.output
    assert f"Queued {len(expected_ids())} files" in result.output

    docs = query(
        setup["dsn"],
        "SELECT d.id, d.external_id, d.path, d.status, d.access, d.file_path, d.size_bytes, "
        "c.type, c.name, c.default_access "
        "FROM documents d JOIN connectors c ON c.id = d.connector_id ORDER BY external_id",
    )
    assert [d["external_id"] for d in docs] == expected_ids()
    assert {d["status"] for d in docs} == {"queued"}
    assert {d["access"] == [] for d in docs} == {True}  # nobody until 1.10 decides (fail closed)
    assert {(d["type"], d["name"]) for d in docs} == {("upload", "Uploads")}
    assert docs[0]["default_access"] == ["everyone"]
    assert docs[0]["id"].version == 7

    jobs = query(setup["dsn"], "SELECT kind, payload, status, unique_key, priority FROM jobs")
    assert len(jobs) == len(docs)
    assert {j["kind"] for j in jobs} == {"process_document"}
    assert {json.loads(j["payload"])["document_id"] for j in jobs} == {str(d["id"]) for d in docs}
    assert {j["unique_key"] for j in jobs} == {f"process_document:{d['id']}" for d in docs}
    assert {j["status"] for j in jobs} == {"queued"} and {j["priority"] for j in jobs} == {10}


def test_originals_are_stored_encrypted(setup: dict[str, Any]) -> None:
    assert ingest(setup, str(FIXTURES / "notes.md")).exit_code == 0
    (doc,) = query(setup["dsn"], "SELECT file_path, size_bytes FROM documents")
    original = (FIXTURES / "notes.md").read_bytes()
    stored = setup["files"] / doc["file_path"]
    assert stored.read_bytes().startswith(box.MAGIC)
    assert original not in stored.read_bytes()
    assert doc["size_bytes"] == len(original)

    async def read_back() -> bytes:
        conn = await asyncpg.connect(setup["dsn"])
        try:
            return FileStore(setup["files"], await box.load_box(conn, Settings())).open(
                doc["file_path"]
            )
        finally:
            await conn.close()

    assert asyncio.run(read_back()) == original


def test_ingesting_again_reuses_the_source_and_documents(setup: dict[str, Any]) -> None:
    assert ingest(setup, str(FIXTURES)).exit_code == 0
    first = query(setup["dsn"], "SELECT id, file_path FROM documents ORDER BY external_id")
    result = ingest(setup, str(FIXTURES))
    assert result.exit_code == 0, result.output
    second = query(setup["dsn"], "SELECT id, file_path FROM documents ORDER BY external_id")
    assert [d["id"] for d in second] == [d["id"] for d in first]
    assert len(query(setup["dsn"], "SELECT id FROM connectors")) == 1
    # Still queued from the first run: no second job for the same document.
    assert len(query(setup["dsn"], "SELECT id FROM jobs")) == len(first)
    # The new copies replaced the old ones.
    stored = [p for p in setup["files"].rglob("*") if p.is_file()]
    assert len(stored) == len(first)


def test_source_name_and_access(setup: dict[str, Any]) -> None:
    result = ingest(
        setup, str(FIXTURES / "notes.md"), "--source", "Finance", "--access", "role:finance"
    )
    assert result.exit_code == 0, result.output
    (source,) = query(setup["dsn"], "SELECT name, default_access FROM connectors")
    assert (source["name"], source["default_access"]) == ("Finance", ["role:finance"])

    # Reusing the source with other access would change every document in it: refused.
    result = ingest(
        setup, str(FIXTURES / "page.html"), "--source", "Finance", "--access", "everyone"
    )
    assert result.exit_code == 2
    assert "already has access role:finance" in result.output
    assert len(query(setup["dsn"], "SELECT id FROM documents")) == 1

    # Without --access, the existing source keeps its access.
    assert ingest(setup, str(FIXTURES / "page.html"), "--source", "Finance").exit_code == 0
    assert len(query(setup["dsn"], "SELECT id FROM documents")) == 2


def test_bad_access_is_refused(setup: dict[str, Any]) -> None:
    result = ingest(setup, str(FIXTURES), "--access", "finance")
    assert result.exit_code == 2
    assert "not a valid principal" in result.output
    assert query(setup["dsn"], "SELECT id FROM connectors") == []


def test_check_zip_bomb_is_rejected_with_a_clear_error(
    setup: dict[str, Any], zip_bomb: Path
) -> None:
    result = ingest(setup, str(zip_bomb))
    assert result.exit_code == 1
    assert "Rejected 1 file" in result.output
    assert "bomb.zip: ZIP unpacks to 1.1 GB (limit 1 GB)" in result.output
    assert query(setup["dsn"], "SELECT id FROM documents") == []
    assert query(setup["dsn"], "SELECT id FROM jobs") == []


def test_a_renamed_program_is_rejected_before_it_is_stored(
    setup: dict[str, Any], tmp_path: Path
) -> None:
    folder = tmp_path / "upload"
    folder.mkdir()
    (folder / "report.pdf").write_bytes(b"MZ\x90\x00" + bytes(200))
    (folder / "notes.md").write_text("# Notes", encoding="utf-8")
    result = ingest(setup, str(folder))
    assert result.exit_code == 1
    assert "upload/report.pdf: the content is not a real .pdf file (renamed?)" in result.output
    assert [d["external_id"] for d in query(setup["dsn"], "SELECT external_id FROM documents")] == [
        "upload/notes.md"
    ]
    assert len([p for p in setup["files"].rglob("*") if p.is_file()]) == 1  # not stored


def test_file_server_syncs_changes_and_ignores_office_lock_files(
    setup: dict[str, Any], tmp_path: Path
) -> None:
    root = tmp_path / "share"
    nested = root / "HR" / "Policies"
    nested.mkdir(parents=True)
    policy = nested / "policy.md"
    policy.write_text("# Policy", encoding="utf-8")
    obsolete = root / "obsolete.md"
    obsolete.write_text("# Old", encoding="utf-8")
    changing = root / "notes.md"
    changing.write_text("# Notes", encoding="utf-8")
    (root / "~$report.docx").write_bytes(b"lock")

    async def scenario() -> tuple[list[str], list[str], list[tuple[str, str]]]:
        conn = await asyncpg.connect(setup["dsn"])
        source_id = uuid7()
        try:
            await conn.execute(
                "INSERT INTO connectors (id, type, name, config) "
                "VALUES ($1, 'file_server', 'Shared files', $2::jsonb)",
                source_id,
                json.dumps({"root_path": str(root)}),
            )
            settings = Settings.model_validate({"storage": {"files_path": str(setup["files"])}})
            file_server = FileServerConnector(
                FileServerConnector.Settings(root_path=root),
                FileServerConnector.Secrets(),
                ConnectorContext(settings=settings, connector_id=source_id),
            )
            store = FileStore(setup["files"], await box.load_box(conn, settings))

            async def sync() -> list[str]:
                report = await ingest_items(
                    conn,
                    file_server,
                    source_id,
                    store,
                    IngestReport(source_id, False, ["everyone"]),
                )
                return report.queued

            first = await sync()
            unchanged = await sync()
            policy.rename(nested / "handbook.md")
            obsolete.unlink()
            changing.write_text("# Notes updated", encoding="utf-8")
            changed = await sync()
            deletions = await check_deletions(conn, file_server, source_id)
            rows = await conn.fetch("SELECT external_id, status FROM documents")
            return (
                first + unchanged,
                changed + deletions.deleted,
                [(row["external_id"], row["status"]) for row in rows],
            )
        finally:
            await conn.close()

    first_and_unchanged, changed_and_deleted, rows = asyncio.run(scenario())
    assert sorted(first_and_unchanged) == sorted(
        [
            "HR/Policies/policy.md",
            "notes.md",
            "obsolete.md",
        ]
    )
    assert sorted(changed_and_deleted) == sorted(
        [
            "HR/Policies/handbook.md",
            "notes.md",
            "HR/Policies/policy.md",
            "obsolete.md",
        ]
    )
    assert sorted(rows) == [
        ("HR/Policies/handbook.md", "queued"),
        ("HR/Policies/policy.md", "deleted"),
        ("notes.md", "queued"),
        ("obsolete.md", "deleted"),
    ]


def test_ingest_says_how_files_get_processed_and_prints_no_log_lines(
    setup: dict[str, Any],
) -> None:
    result = ingest(setup, str(FIXTURES / "notes.md"))
    assert "Queued 1 file for processing." in result.output
    assert "processed in the background by `lumen worker`" in result.output
    assert '"event"' not in result.output  # no JSON log lines for a person at a terminal
