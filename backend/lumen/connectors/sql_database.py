"""Read rows from a SQL database (DESIGN §9.7): as knowledge documents, or, in personal
dataset mode, as the rows of a personal dataset (stored by `lumen.personal`, never as
documents; task 4.5)."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from lumen.connectors.base import (
    Connector,
    ConnectorContext,
    ConnectorError,
    FetchedItem,
    ItemRef,
    TestResult,
)
from lumen.plugins.registry import register_connector

DatabaseType = Literal["postgres", "mysql", "sqlserver", "oracle"]
Mode = Literal["knowledge", "personal_dataset"]
ASYNC_DATABASES = {"postgres", "mysql"}
DEFAULT_PORTS: dict[DatabaseType, int] = {
    "postgres": 5432,
    "mysql": 3306,
    "sqlserver": 1433,
    "oracle": 1521,
}
DRIVERS: dict[DatabaseType, str] = {
    "postgres": "postgresql+asyncpg",
    "mysql": "mysql+aiomysql",
    "sqlserver": "mssql+pyodbc",
    "oracle": "oracle+oracledb",
}


@register_connector("sql_database")
class SQLDatabaseConnector(Connector):
    """Turn rows from a read-only SQL account into short text documents."""

    type = "sql_database"
    display_name = "SQL database"

    class Settings(Connector.Settings):
        database_type: DatabaseType
        host: str = Field(min_length=1)
        port: int | None = Field(default=None, ge=1, le=65535)
        database: str = Field(min_length=1)
        table_name: str | None = None
        query: str | None = None
        primary_key_column: str = Field(min_length=1)
        updated_at_column: str | None = None
        mode: Mode = "knowledge"
        template: str | None = None  # knowledge mode: how a row becomes a document

        @field_validator("host", "database", "primary_key_column")
        @classmethod
        def strip_required_values(cls, value: str) -> str:
            return value.strip()

        @field_validator("table_name", "query", "updated_at_column", "template")
        @classmethod
        def strip_optional_values(cls, value: str | None) -> str | None:
            if value is None:
                return None
            return value.strip() or None

        @model_validator(mode="after")
        def check_source(self) -> SQLDatabaseConnector.Settings:
            if (self.table_name is None) == (self.query is None):
                raise ValueError("configure exactly one of table_name or query")
            if self.mode == "knowledge" and self.template is None:
                raise ValueError("knowledge mode needs a template")
            if self.table_name is not None and any(not part for part in self.table_name.split(".")):
                raise ValueError("table_name must contain valid name parts")
            if self.query is not None:
                self.query = self.query.removesuffix(";").strip()
                if not re.match(r"(?is)^select\b", self.query) or ";" in self.query:
                    raise ValueError("query must be a single SELECT statement")
            return self

    class Secrets(Connector.Secrets):
        username: str = Field(min_length=1)
        password: SecretStr | None = None

    settings: SQLDatabaseConnector.Settings
    secrets: SQLDatabaseConnector.Secrets

    def __init__(
        self,
        settings: SQLDatabaseConnector.Settings,
        secrets: SQLDatabaseConnector.Secrets,
        ctx: ConnectorContext,
    ) -> None:
        super().__init__(settings, secrets, ctx)
        self._sync_started_at: datetime | None = None

    def _url(self) -> URL:
        query = {}
        database = self.settings.database
        if self.settings.database_type == "sqlserver":
            query["driver"] = "ODBC Driver 18 for SQL Server"
        elif self.settings.database_type == "oracle":
            query["service_name"] = database
        return URL.create(
            drivername=DRIVERS[self.settings.database_type],
            username=self.secrets.username,
            password=(
                self.secrets.password.get_secret_value()
                if self.secrets.password is not None
                else None
            ),
            host=self.settings.host,
            port=self.settings.port or DEFAULT_PORTS[self.settings.database_type],
            database=None if self.settings.database_type == "oracle" else database,
            query=query,
        )

    def _quote_identifier(self, identifier: str) -> str:
        if "\x00" in identifier:
            raise ConnectorError("SQL source contains an invalid identifier")
        database_type = self.settings.database_type
        if database_type == "mysql":
            return f"`{identifier.replace('`', '``')}`"
        if database_type == "sqlserver":
            return f"[{identifier.replace(']', ']]')}]"
        return '"' + identifier.replace('"', '""') + '"'

    def _source(self) -> str:
        if self.settings.table_name is not None:
            return ".".join(
                self._quote_identifier(part) for part in self.settings.table_name.split(".")
            )
        return f"({self.settings.query}) lumen_rows"

    def _select_statement(
        self,
        columns: tuple[str, ...],
        *,
        updated_since: bool = False,
        empty: bool = False,
    ) -> str:
        selected = ", ".join(
            "*" if column == "*" else self._quote_identifier(column) for column in columns
        )
        # Query sources are validated SELECTs; table and column names are quoted above.
        statement = f"SELECT {selected} FROM {self._source()}"  # noqa: S608
        conditions = []
        if updated_since and self.settings.updated_at_column is not None:
            updated_column = self._quote_identifier(self.settings.updated_at_column)
            conditions.append(f"{updated_column} >= :updated_at")
        if empty:
            conditions.append("1 = 0")
        if conditions:
            statement += " WHERE " + " AND ".join(conditions)
        return statement

    async def _read_rows(self, statement: str, parameters: dict[str, Any]) -> list[dict[str, Any]]:
        if self.settings.database_type in ASYNC_DATABASES:
            engine = create_async_engine(self._url(), pool_pre_ping=True)
            try:
                async with engine.connect() as connection:
                    result = await connection.execute(text(statement), parameters)
                    return [dict(row) for row in result.mappings().all()]
            finally:
                await engine.dispose()
        return await asyncio.to_thread(self._read_sync_rows, statement, parameters)

    def _read_sync_rows(self, statement: str, parameters: dict[str, Any]) -> list[dict[str, Any]]:
        engine = create_engine(self._url(), pool_pre_ping=True)
        try:
            with engine.connect() as connection:
                result = connection.execute(text(statement), parameters)
                return [dict(row) for row in result.mappings().all()]
        finally:
            engine.dispose()

    def _write_probe(self) -> tuple[str, str] | None:
        if self.settings.database_type == "oracle":
            return None
        if self.settings.database_type == "sqlserver":
            return (
                "CREATE TABLE [#lumen_read_only_probe] ([value] INTEGER)",
                "INSERT INTO [#lumen_read_only_probe] ([value]) VALUES (1)",
            )
        if self.settings.database_type == "mysql":
            return (
                "CREATE TEMPORARY TABLE `lumen_read_only_probe` (`value` INTEGER)",
                "INSERT INTO `lumen_read_only_probe` (`value`) VALUES (1)",
            )
        return (
            'CREATE TEMPORARY TABLE "lumen_read_only_probe" ("value" INTEGER)',
            'INSERT INTO "lumen_read_only_probe" ("value") VALUES (1)',
        )

    async def _probe_async(self, connection: AsyncConnection) -> bool | None:
        statements = self._write_probe()
        if statements is None:
            return None
        try:
            for statement in statements:
                await connection.execute(text(statement))
        except SQLAlchemyError:
            return False
        return True

    def _probe_sync(self, connection: Connection) -> bool | None:
        statements = self._write_probe()
        if statements is None:
            return None
        try:
            for statement in statements:
                connection.execute(text(statement))
        except SQLAlchemyError:
            return False
        return True

    @staticmethod
    def _test_message(write_probe: bool | None) -> str:
        if write_probe:
            return (
                "SQL source is reachable. Warning: temporary-table writes succeeded; "
                "use a read-only account."
            )
        if write_probe is False:
            return (
                "SQL source is reachable; temporary-table writes were denied, but "
                "table write access is not fully verified."
            )
        return (
            "SQL source is reachable. Warning: read-only status could not be verified "
            "for this database type."
        )

    async def test(self) -> TestResult:
        """Check source access and warn when the temporary write probe succeeds."""
        try:
            if self.settings.database_type in ASYNC_DATABASES:
                message = await self._test_async()
            else:
                message = await asyncio.to_thread(self._test_sync)
        except SQLAlchemyError as error:
            return TestResult(False, f"SQL source could not be reached ({type(error).__name__})")
        return TestResult(True, message)

    async def _test_async(self) -> str:
        engine = create_async_engine(self._url(), pool_pre_ping=True)
        try:
            async with engine.connect() as connection:
                transaction = await connection.begin()
                try:
                    await connection.execute(
                        text(
                            self._select_statement((self.settings.primary_key_column,), empty=True)
                        )
                    )
                    write_probe = await self._probe_async(connection)
                    return self._test_message(write_probe)
                finally:
                    if transaction.is_active:
                        await transaction.rollback()
        finally:
            await engine.dispose()

    def _test_sync(self) -> str:
        engine = create_engine(self._url(), pool_pre_ping=True)
        try:
            with engine.connect() as connection:
                transaction = connection.begin()
                try:
                    connection.execute(
                        text(
                            self._select_statement((self.settings.primary_key_column,), empty=True)
                        )
                    )
                    write_probe = self._probe_sync(connection)
                    return self._test_message(write_probe)
                finally:
                    if transaction.is_active:
                        transaction.rollback()
        finally:
            engine.dispose()

    @staticmethod
    def _cursor_time(cursor: dict[str, Any]) -> datetime:
        try:
            value = datetime.fromisoformat(cursor["updated_at"])
        except (KeyError, TypeError, ValueError):
            raise ConnectorError("SQL source cursor is invalid") from None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @staticmethod
    def _utc(value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    async def list_changes(self, cursor: dict[str, Any] | None) -> AsyncIterator[ItemRef]:
        """List table rows, incrementally when an updated_at column is configured."""
        self._sync_started_at = datetime.now(UTC)
        has_cursor = cursor is not None and self.settings.updated_at_column is not None
        parameters: dict[str, Any] = {}
        if cursor is not None and self.settings.updated_at_column is not None:
            parameters["updated_at"] = self._cursor_time(cursor)
        statement = self._select_statement(("*",), updated_since=has_cursor)
        rows = await self._read_rows(statement, parameters)
        for row in rows:
            primary_key = row.get(self.settings.primary_key_column)
            if primary_key is None:
                raise ConnectorError("SQL source row is missing its configured primary key")
            updated_at = None
            if self.settings.updated_at_column is not None:
                value = row.get(self.settings.updated_at_column)
                if not isinstance(value, datetime):
                    raise ConnectorError("SQL source row has an invalid updated_at value")
                updated_at = self._utc(value)
            yield ItemRef(
                external_id=str(primary_key),
                updated_at=updated_at,
                extra={"primary_key": primary_key, "row": row},
            )

    async def list_all_ids(self) -> AsyncIterator[str]:
        """List all primary keys for the connector's deletion check."""
        statement = self._select_statement((self.settings.primary_key_column,))
        rows = await self._read_rows(statement, {})
        for row in rows:
            primary_key = row.get(self.settings.primary_key_column)
            if primary_key is None:
                raise ConnectorError("SQL source row is missing its configured primary key")
            yield str(primary_key)

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        """Render a listed row with the configured document template."""
        row = ref.extra.get("row")
        if not isinstance(row, dict):
            raise ConnectorError("SQL item is missing row data")
        if self.settings.mode != "knowledge" or self.settings.template is None:
            # Personal dataset rows never become documents (§9.7).
            raise ConnectorError("SQL personal dataset rows are not documents")
        values = {key: "" if value is None else str(value) for key, value in row.items()}
        try:
            content = self.settings.template.format_map(values)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise ConnectorError(
                "SQL row template refers to a missing column or invalid format"
            ) from None
        updated_at = row.get(self.settings.updated_at_column or "")
        if isinstance(updated_at, datetime):
            updated_at = self._utc(updated_at)
        else:
            updated_at = None
        return FetchedItem(
            external_id=ref.external_id,
            title=f"SQL row {ref.external_id}",
            text=content,
            mime_type="text/plain",
            updated_at=updated_at,
        )

    def new_cursor(self) -> dict[str, Any]:
        """Return the start time of the latest scan so mid-sync changes are picked up."""
        if self.settings.updated_at_column is None:
            return {}
        scanned_at = self._sync_started_at or datetime.now(UTC)
        return {"updated_at": scanned_at.isoformat()}
