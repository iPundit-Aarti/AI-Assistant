"""PostgreSQL integration coverage for the SQL database connector (task 3.3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import asyncpg
from sqlalchemy.engine import make_url

from lumen.config import Settings
from lumen.connectors.base import ConnectorContext, ItemRef
from lumen.connectors.sql_database import SQLDatabaseConnector


async def test_postgres_rows_sync_incrementally_and_warn_for_writable_users(
    fresh_database: str,
) -> None:
    connection = await asyncpg.connect(fresh_database)
    try:
        await connection.execute(
            "CREATE TABLE sql_connector_items ("
            "id integer PRIMARY KEY, name text NOT NULL, description text NOT NULL, "
            "updated_at timestamptz NOT NULL)"
        )
        await connection.execute(
            "INSERT INTO sql_connector_items VALUES ($1, $2, $3, $4)",
            1,
            "Desk lamp",
            "Warm white",
            datetime.now(UTC) - timedelta(days=1),
        )
    finally:
        await connection.close()

    url = make_url(fresh_database)
    database = SQLDatabaseConnector(
        SQLDatabaseConnector.Settings.model_validate(
            {
                "database_type": "postgres",
                "host": url.host,
                "port": url.port,
                "database": url.database,
                "table_name": "sql_connector_items",
                "primary_key_column": "id",
                "updated_at_column": "updated_at",
                "template": "Product {name}: {description}",
            }
        ),
        SQLDatabaseConnector.Secrets.model_validate(
            {"username": url.username, "password": url.password}
        ),
        ConnectorContext(Settings()),
    )

    result = await database.test()
    assert result.ok
    assert "Warning" in result.message

    refs = [item async for item in database.list_changes(None)]
    assert [ref.external_id for ref in refs] == ["1"]
    assert isinstance(refs[0], ItemRef)
    fetched = await database.fetch(refs[0])
    assert fetched.text == "Product Desk lamp: Warm white"
    cursor = database.new_cursor()

    connection = await asyncpg.connect(fresh_database)
    try:
        await connection.execute(
            "INSERT INTO sql_connector_items VALUES ($1, $2, $3, $4)",
            2,
            "Floor lamp",
            "Cool white",
            datetime.now(UTC) + timedelta(minutes=1),
        )
    finally:
        await connection.close()

    changed = [item async for item in database.list_changes(cursor)]
    assert [item.external_id for item in changed] == ["2"]
    assert [external_id async for external_id in database.list_all_ids()] == ["1", "2"]
