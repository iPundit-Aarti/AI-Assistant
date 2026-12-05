"""The daily deletion check (DESIGN §8.8) and its guards: a source that can't list all
IDs is skipped, and a listing that looks broken deletes nothing."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest

from lumen.config import Settings
from lumen.connectors.base import (
    CannotListAllIds,
    Connector,
    ConnectorContext,
    Deleted,
    FetchedItem,
    ItemRef,
    Skipped,
    TestResult,
)
from lumen.connectors.upload import UploadConnector
from lumen.db.migrate import migrate
from lumen.ids import uuid7
from lumen.ingest.delete import check_deletions


class ListingConnector(Connector):
    """Lists whatever IDs the test gives it."""

    type = "listing_test"
    display_name = "Listing"

    def __init__(self, ids: list[str]) -> None:
        super().__init__(self.Settings(), self.Secrets(), ConnectorContext(Settings()))
        self.ids = ids

    async def test(self) -> TestResult:
        return TestResult(True, "ok")

    async def list_changes(
        self, cursor: dict[str, Any] | None
    ) -> AsyncIterator[ItemRef | Deleted | Skipped]:
        for external_id in self.ids:
            yield ItemRef(external_id)

    async def list_all_ids(self) -> AsyncIterator[str]:
        for external_id in self.ids:
            yield external_id

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        raise NotImplementedError

    def new_cursor(self) -> dict[str, Any]:
        return {}


@pytest.fixture
def db(fresh_database: str) -> str:
    migrate(fresh_database, "head", role="lumen_migrator")
    return fresh_database


async def source_with(conn: asyncpg.Connection, count: int) -> uuid.UUID:
    """A source with `count` indexed documents d0, d1, … each with one chunk."""
    source_id = uuid7()
    await conn.execute(
        "INSERT INTO connectors (id, type, name, config) VALUES ($1, 'web', 'Wiki', '{}')",
        source_id,
    )
    for i in range(count):
        doc = uuid7()
        await conn.execute(
            "INSERT INTO documents (id, connector_id, external_id, title, access, status) "
            "VALUES ($1, $2, $3, $3, '{everyone}', 'indexed')",
            doc,
            source_id,
            f"d{i}",
        )
        await conn.execute(
            "INSERT INTO chunks (id, document_id, position, text, token_count, access) "
            "VALUES ($1, $2, 0, 'text', 1, '{everyone}')",
            uuid7(),
            doc,
        )
    return source_id


def run(db: str, count: int, listed: list[str]) -> tuple[Any, list[asyncpg.Record]]:
    async def scenario() -> tuple[Any, list[asyncpg.Record]]:
        conn = await asyncpg.connect(db)
        try:
            source_id = await source_with(conn, count)
            result = await check_deletions(conn, ListingConnector(listed), source_id)
            rows = await conn.fetch(
                "SELECT external_id, status, (SELECT count(*) FROM chunks c "
                "WHERE c.document_id = d.id) AS chunks FROM documents d ORDER BY external_id"
            )
            return result, list(rows)
        finally:
            await conn.close()

    return asyncio.run(scenario())


def test_documents_missing_from_the_listing_are_deleted(db: str) -> None:
    result, rows = run(db, 3, ["d0", "d2"])
    assert result.deleted == ["d1"] and result.refused is None
    assert {(r["external_id"], r["status"], r["chunks"]) for r in rows} == {
        ("d0", "indexed", 1),
        ("d1", "deleted", 0),
        ("d2", "indexed", 1),
    }


def test_an_empty_listing_deletes_nothing(db: str) -> None:
    result, rows = run(db, 3, [])
    assert result.deleted == []
    assert "listed no items" in (result.refused or "")
    assert {r["status"] for r in rows} == {"indexed"}


def test_losing_more_than_half_of_a_source_at_once_deletes_nothing(db: str) -> None:
    result, rows = run(db, 20, [f"d{i}" for i in range(9)])  # 11 of 20 missing
    assert result.deleted == []
    assert "11 of 20 documents would be deleted" in (result.refused or "")
    assert {r["status"] for r in rows} == {"indexed"}


def test_half_or_less_is_deleted_normally(db: str) -> None:
    result, _ = run(db, 20, [f"d{i}" for i in range(10)])  # 10 of 20 missing
    assert len(result.deleted) == 10 and result.refused is None


def test_small_sources_may_lose_most_documents(db: str) -> None:
    result, _ = run(db, 3, ["d0"])
    assert result.deleted == ["d1", "d2"]


def test_upload_sources_are_skipped(db: str) -> None:
    async def scenario() -> Any:
        conn = await asyncpg.connect(db)
        try:
            source_id = await source_with(conn, 2)
            upload = UploadConnector(
                UploadConnector.Settings(), UploadConnector.Secrets(), ConnectorContext(Settings())
            )
            return await check_deletions(conn, upload, source_id)
        finally:
            await conn.close()

    result = asyncio.run(scenario())
    assert result.deleted == [] and "can't list" in (result.refused or "")


def test_upload_list_all_ids_still_refuses_if_called_directly() -> None:
    upload = UploadConnector(
        UploadConnector.Settings(), UploadConnector.Secrets(), ConnectorContext(Settings())
    )

    async def call() -> None:
        async for _ in upload.list_all_ids():
            pass

    with pytest.raises(CannotListAllIds):
        asyncio.run(call())
