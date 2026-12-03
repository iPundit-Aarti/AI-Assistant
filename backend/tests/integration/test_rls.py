"""Row-level security (task 4.3 Check, DESIGN §6.4 lock 2, §5.6): a `lumen_app` session
without settings sees 0 chunks; `access={role:finance}` is visible with
`{everyone, role:finance}` and not with `{everyone}`; a test-only patch that removes the
SQL filter (lock 1) is still caught by row-level security. Real Postgres."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import asyncpg
import pytest

from lumen.access import filters
from lumen.access.filters import visible_chunks
from lumen.config import Settings
from lumen.db.health import logins_without_rls_bypass
from lumen.db.session import (
    RlsBypassMissing,
    admin_session,
    bypasses_rls,
    user_session,
    worker_session,
)
from lumen.ids import uuid7
from lumen.search.hybrid import hybrid_search

from .test_search import EMBEDDER, add_document, db  # noqa: F401 (db is a fixture)

QUESTION = "quarterly budget forecast"


def run[T](dsn: str, role: str | None, work: Callable[[asyncpg.Connection], Awaitable[T]]) -> T:
    """Run `work` on a new connection, as `role` (the test login is a superuser)."""

    async def go() -> T:
        conn = await asyncpg.connect(dsn)
        try:
            if role is not None:
                await conn.execute(f'SET ROLE "{role}"')
            return await work(conn)
        finally:
            await conn.close()

    return asyncio.run(go())


@pytest.fixture
def data(db: str) -> str:  # noqa: F811 (the fixture from test_search)
    """One open and one finance-only document about the budget (added as the superuser)."""

    async def work(conn: asyncpg.Connection) -> None:
        await add_document(conn, "Open plan", ["The quarterly budget forecast."], ["everyone"])
        await add_document(
            conn, "Finance plan", ["The quarterly budget forecast in detail."], ["role:finance"]
        )

    run(db, None, work)
    return db


async def count(conn: asyncpg.Connection, table: str) -> int:
    return int(await conn.fetchval(f"SELECT count(*) FROM {table}"))  # noqa: S608 (fixed names)


# --- The Check ----------------------------------------------------------------------------


def test_check_lumen_app_without_settings_sees_nothing(data: str) -> None:
    async def work(conn: asyncpg.Connection) -> tuple[int, int]:
        return await count(conn, "chunks"), await count(conn, "documents")

    assert run(data, None, work) == (2, 2)  # they are there
    assert run(data, "lumen_app", work) == (0, 0)  # but lumen_app needs the settings


def test_check_finance_rows_need_the_finance_role(data: str) -> None:
    def visible(principals: list[str]) -> tuple[int, int]:
        async def work(conn: asyncpg.Connection) -> tuple[int, int]:
            async with user_session(conn, principals):
                return await count(conn, "chunks"), await count(conn, "documents")

        return run(data, "lumen_app", work)

    assert visible(["everyone", "role:finance"]) == (2, 2)
    assert visible(["everyone"]) == (1, 1)
    assert visible([]) == (0, 0)


def test_check_a_search_without_its_sql_filter_is_still_caught_by_rls(
    data: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Test-only patch: lock 1 lets every row through (the parameter is still used, so the
    # query text stays valid).
    monkeypatch.setattr(
        filters.Visible, "sql", lambda self, column, param: f"(${param}::text[] IS NULL OR true)"
    )

    def titles(role: str | None) -> list[str]:
        async def work(conn: asyncpg.Connection) -> list[str]:
            async with user_session(conn, ["everyone"]):
                hits = await hybrid_search(
                    conn,
                    EMBEDDER.embed_query(QUESTION),
                    QUESTION,
                    visible_chunks(["everyone"]),
                    language="english",
                )
            return sorted(hit.title for hit in hits)

        return run(data, role, work)

    assert titles(None) == ["Finance plan", "Open plan"]  # the patch really removes lock 1
    assert titles("lumen_app") == ["Open plan"]  # lock 2 still holds


# --- More ---------------------------------------------------------------------------------


def test_an_access_override_decides_document_visibility(data: str) -> None:
    async def restrict(conn: asyncpg.Connection) -> None:
        await conn.execute(
            "UPDATE documents SET access_override = '{role:hr}' WHERE title = 'Open plan'"
        )

    run(data, None, restrict)

    async def work(conn: asyncpg.Connection) -> list[str]:
        async with user_session(conn, ["everyone", "role:finance"]):
            rows = await conn.fetch("SELECT title FROM documents ORDER BY title")
        return [row["title"] for row in rows]

    assert run(data, "lumen_app", work) == ["Finance plan"]


def test_lumen_app_cannot_change_documents_or_chunks(data: str) -> None:
    """No write policies for lumen_app: updates and deletes find no rows, inserts fail."""

    async def change(conn: asyncpg.Connection) -> tuple[str, str]:
        async with user_session(conn, ["everyone", "role:finance"]):
            updated = await conn.execute("UPDATE chunks SET text = 'changed'")
            deleted = await conn.execute("DELETE FROM documents")
        return updated, deleted

    assert run(data, "lumen_app", change) == ("UPDATE 0", "DELETE 0")

    async def insert(conn: asyncpg.Connection) -> None:
        connector = await conn.fetchval("SELECT id FROM connectors LIMIT 1")
        async with user_session(conn, ["everyone"]):
            await conn.execute(
                "INSERT INTO documents (id, connector_id, external_id, path, title, access) "
                "VALUES ($1, $2, 'x', '/x', 'x', '{everyone}')",
                uuid7(),
                connector,
            )

    with pytest.raises(asyncpg.InsufficientPrivilegeError):  # "violates row-level security"
        run(data, "lumen_app", insert)

    async def totals(conn: asyncpg.Connection) -> tuple[int, int]:
        return await count(conn, "chunks"), await count(conn, "documents")

    assert run(data, None, totals) == (2, 2)


def test_worker_and_admin_sessions_need_a_login_that_bypasses_rls(data: str) -> None:
    async def as_worker(conn: asyncpg.Connection) -> int:
        async with worker_session(conn):
            return await count(conn, "chunks")

    async def as_admin(conn: asyncpg.Connection) -> int:
        async with admin_session(conn):
            return await count(conn, "chunks")

    assert run(data, "lumen_worker", as_worker) == 2
    assert run(data, "lumen_admin", as_admin) == 2
    with pytest.raises(RlsBypassMissing):
        run(data, "lumen_app", as_worker)
    with pytest.raises(RlsBypassMissing):
        run(data, "lumen_app", as_admin)

    async def bypass(conn: asyncpg.Connection) -> bool:
        return await bypasses_rls(conn)

    assert run(data, "lumen_app", bypass) is False
    assert run(data, "lumen_worker", bypass) is True


def test_the_migrator_owns_the_tables_but_rls_is_forced(data: str) -> None:
    async def work(conn: asyncpg.Connection) -> int:
        return await count(conn, "chunks")

    assert run(data, "lumen_migrator", work) == 0


def test_the_doctor_helper_checks_the_worker_and_admin_logins(data: str) -> None:
    good = Settings.model_validate({"database": {"worker_url": data, "admin_url": data}})
    assert asyncio.run(logins_without_rls_bypass(good)) == []  # the test login is a superuser
    nowhere = "postgresql://nobody@127.0.0.1:1/none"
    bad = Settings.model_validate({"database": {"worker_url": nowhere, "admin_url": data}})
    assert asyncio.run(logins_without_rls_bypass(bad)) is None  # couldn't check
