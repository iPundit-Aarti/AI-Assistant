"""SQL database connector (task 3.3, DESIGN §9.7)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.engine import URL

from lumen.config import Settings
from lumen.connectors.base import ConnectorContext, ConnectorError, ItemRef
from lumen.connectors.sql_database import SQLDatabaseConnector
from lumen.plugins.registry import CONNECTORS, load_plugins


def connector(**overrides: object) -> SQLDatabaseConnector:
    config: dict[str, object] = {
        "database_type": "postgres",
        "host": "db.example",
        "database": "catalog",
        "table_name": "inventory.products",
        "primary_key_column": "product_id",
        "updated_at_column": "updated_at",
        "template": "Product {name}: {description}",
    }
    config.update(overrides)
    return SQLDatabaseConnector(
        SQLDatabaseConnector.Settings.model_validate(config),
        SQLDatabaseConnector.Secrets.model_validate(
            {"username": "reader", "password": "do-not-log"}
        ),
        ConnectorContext(Settings()),
    )


def test_settings_require_exactly_one_table_or_query() -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        connector(table_name=None)
    with pytest.raises(ValidationError, match="exactly one"):
        connector(query="SELECT product_id FROM inventory.products")
    with pytest.raises(ValidationError, match="exactly one"):
        connector(table_name=None, query=None)


@pytest.mark.parametrize(
    ("database_type", "driver"),
    [
        ("postgres", "postgresql+asyncpg"),
        ("mysql", "mysql+aiomysql"),
        ("sqlserver", "mssql+pyodbc"),
        ("oracle", "oracle+oracledb"),
    ],
)
def test_database_url_uses_the_configured_driver(database_type: str, driver: str) -> None:
    database = connector(database_type=database_type)

    url = database._url()

    assert url.drivername == driver
    assert url.username == "reader"
    assert url.password is not None
    if database_type == "sqlserver":
        assert url.query["driver"] == "ODBC Driver 18 for SQL Server"
    if database_type == "oracle":
        assert url.query["service_name"] == "catalog"


class FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def mappings(self) -> FakeResult:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self.rows


class FakeSyncConnection:
    def __init__(self, rows: list[dict[str, Any]], statements: list[str]) -> None:
        self.rows = rows
        self.statements = statements

    def __enter__(self) -> FakeSyncConnection:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def execute(self, statement: object, parameters: dict[str, Any]) -> FakeResult:
        self.statements.append(str(statement))
        return FakeResult(self.rows)


class FakeSyncEngine:
    def __init__(self, rows: list[dict[str, Any]], statements: list[str]) -> None:
        self.connection = FakeSyncConnection(rows, statements)

    def connect(self) -> FakeSyncConnection:
        return self.connection

    def dispose(self) -> None:
        return None


class FakeAsyncConnection:
    def __init__(self, rows: list[dict[str, Any]], statements: list[str]) -> None:
        self.rows = rows
        self.statements = statements

    async def __aenter__(self) -> FakeAsyncConnection:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def execute(self, statement: object, parameters: dict[str, Any]) -> FakeResult:
        self.statements.append(str(statement))
        return FakeResult(self.rows)


class FakeAsyncEngine:
    def __init__(self, rows: list[dict[str, Any]], statements: list[str]) -> None:
        self.connection = FakeAsyncConnection(rows, statements)

    def connect(self) -> FakeAsyncConnection:
        return self.connection

    async def dispose(self) -> None:
        return None


@pytest.mark.parametrize("database_type", ["mysql", "sqlserver", "oracle"])
async def test_non_postgres_drivers_can_be_exercised_with_mocked_engines(
    database_type: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lumen.connectors import sql_database as sql_module

    rows = [{"product_id": 7}]
    statements: list[str] = []
    urls: list[URL] = []

    if database_type == "mysql":

        def fake_async_engine(url: URL, **kwargs: object) -> FakeAsyncEngine:
            urls.append(url)
            return FakeAsyncEngine(rows, statements)

        monkeypatch.setattr(sql_module, "create_async_engine", fake_async_engine)
    else:

        def fake_sync_engine(url: URL, **kwargs: object) -> FakeSyncEngine:
            urls.append(url)
            return FakeSyncEngine(rows, statements)

        monkeypatch.setattr(sql_module, "create_engine", fake_sync_engine)

    database = connector(database_type=database_type)
    actual_rows = await database._read_rows("SELECT 1", {})

    assert actual_rows == rows
    assert urls[0].drivername == database._url().drivername
    assert statements == ["SELECT 1"]


async def test_incremental_listing_and_fetch_use_row_template(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = connector()
    updated_at = datetime(2026, 12, 1, tzinfo=UTC)
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_read_rows(statement: str, parameters: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append((statement, parameters))
        return [
            {
                "product_id": 42,
                "name": "Desk lamp",
                "description": "Warm white",
                "updated_at": updated_at,
            }
        ]

    monkeypatch.setattr(database, "_read_rows", fake_read_rows)
    refs = [
        item async for item in database.list_changes({"updated_at": "2026-11-30T00:00:00+00:00"})
    ]

    assert refs == [
        ItemRef(
            "42",
            updated_at=updated_at,
            extra={
                "primary_key": 42,
                "row": {
                    "product_id": 42,
                    "name": "Desk lamp",
                    "description": "Warm white",
                    "updated_at": updated_at,
                },
            },
        )
    ]
    assert refs[0].extra["row"]["name"] == "Desk lamp"
    assert calls[0][0].startswith('SELECT * FROM "inventory"."products"')
    assert 'WHERE "updated_at" >= :updated_at' in calls[0][0]
    assert calls[0][1]["updated_at"] == datetime(2026, 11, 30, tzinfo=UTC)

    fetched = await database.fetch(refs[0])

    assert fetched.external_id == "42"
    assert fetched.title == "SQL row 42"
    assert fetched.text == "Product Desk lamp: Warm white"
    assert database.new_cursor()["updated_at"]


async def test_query_mode_wraps_query_and_lists_primary_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = connector(
        table_name=None,
        query="SELECT product_id, name, description FROM inventory.products",
        updated_at_column=None,
    )
    statements: list[str] = []

    async def fake_read_rows(statement: str, parameters: dict[str, Any]) -> list[dict[str, Any]]:
        statements.append(statement)
        return [{"product_id": 42}]

    monkeypatch.setattr(database, "_read_rows", fake_read_rows)
    ids = [external_id async for external_id in database.list_all_ids()]

    assert ids == ["42"]
    assert (
        "FROM (SELECT product_id, name, description FROM inventory.products) lumen_rows"
        in (statements[0])
    )


async def test_fetch_rejects_a_missing_row_snapshot() -> None:
    database = connector()

    with pytest.raises(ConnectorError, match="missing row data"):
        await database.fetch(ItemRef("42"))


def test_sql_database_connector_is_registered() -> None:
    load_plugins()
    assert "sql_database" in CONNECTORS.names()


# --- Personal dataset mode (task 4.5) -----------------------------------------------------


def test_knowledge_mode_needs_a_template_and_personal_mode_does_not() -> None:
    with pytest.raises(ValidationError, match="template"):
        connector(template=None)
    personal = connector(template=None, mode="personal_dataset")
    assert personal.settings.mode == "personal_dataset"
    assert connector().settings.mode == "knowledge"


async def test_personal_dataset_rows_never_become_documents() -> None:
    personal = connector(mode="personal_dataset")
    ref = ItemRef(external_id="7", extra={"row": {"product_id": 7, "name": "x"}})
    with pytest.raises(ConnectorError, match="not documents"):
        await personal.fetch(ref)
