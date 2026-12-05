"""Principals from the real tables (task 4.2, DESIGN §6.2): memberships and role grants
are read correctly, and a login-provider group sync clears the person's cached
principals. Real Postgres."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator

import asyncpg
import pytest

from lumen.access import principals as p
from lumen.auth.idp_users import sign_in_person
from lumen.auth.oidc import Identity
from lumen.db.migrate import migrate
from lumen.ids import uuid7

CONNECTOR = "0190a000-0000-7000-8000-0000000000c1"


def run[T](dsn: str, work: Callable[[asyncpg.Connection], Awaitable[T]]) -> T:
    async def go() -> T:
        conn = await asyncpg.connect(dsn)
        try:
            return await work(conn)
        finally:
            await conn.close()

    return asyncio.run(go())


@pytest.fixture(autouse=True)
def clean_cache() -> Iterator[None]:
    p.forget()
    yield
    p.forget()


@pytest.fixture
def dsn(fresh_database: str) -> str:
    migrate(fresh_database, "head", role="lumen_migrator")
    return fresh_database


async def add_group(conn: asyncpg.Connection, kind: str, key: str) -> uuid.UUID:
    group_id = uuid7()
    await conn.execute(
        "INSERT INTO groups (id, kind, key, display_name, managed_by) "
        "VALUES ($1, $2, $3, $3, 'portal')",
        group_id,
        kind,
        key,
    )
    return group_id


def test_principals_come_from_memberships_and_grants(dsn: str) -> None:
    async def work(conn: asyncpg.Connection) -> tuple[uuid.UUID, frozenset[str]]:
        user_id = uuid7()
        await conn.execute("INSERT INTO users (id, email) VALUES ($1, 'ana@example.com')", user_id)
        finance = await add_group(conn, "role", "finance")
        eng = await add_group(conn, "group", "eng")
        hr = await add_group(conn, "source", f"{CONNECTOR}:hr-team")
        docs = await add_group(conn, "role", "engineering-docs")
        unrelated = await add_group(conn, "group", "sales")
        legal = await add_group(conn, "role", "legal")
        for group_id in (finance, eng, hr):
            await conn.execute(
                "INSERT INTO group_members (group_id, user_id) VALUES ($1, $2)", group_id, user_id
            )
        await conn.execute(
            "INSERT INTO role_grants (role_id, group_id) VALUES ($1, $2), ($3, $4)",
            docs,
            eng,
            legal,
            unrelated,
        )
        return user_id, await p.principals_for(conn, user_id)

    user_id, found = run(dsn, work)
    assert found == {
        "everyone",
        "public",
        f"user:{user_id}",
        "role:finance",
        "group:eng",
        f"src:{CONNECTOR}:hr-team",
        "role:engineering-docs",
    }


def test_suspended_and_missing_users_get_nothing(dsn: str) -> None:
    async def work(conn: asyncpg.Connection) -> tuple[frozenset[str], frozenset[str]]:
        user_id = uuid7()
        await conn.execute(
            "INSERT INTO users (id, email, status) VALUES ($1, 'bo@example.com', 'suspended')",
            user_id,
        )
        return await p.principals_for(conn, user_id), await p.principals_for(conn, uuid7())

    suspended, missing = run(dsn, work)
    assert suspended == frozenset() and missing == frozenset()


def test_a_sign_in_group_sync_clears_the_cached_principals(dsn: str) -> None:
    async def work(conn: asyncpg.Connection) -> tuple[frozenset[str], frozenset[str]]:
        ana = Identity(subject="sub-ana", email="ana@example.com", display_name=None, groups=[])
        person = await sign_in_person(conn, ana)
        before = await p.principals_for(conn, person.user_id)
        await sign_in_person(
            conn,
            Identity(subject="sub-ana", email="ana@example.com", display_name=None, groups=["eng"]),
        )
        return before, await p.principals_for(conn, person.user_id)

    before, after = run(dsn, work)
    assert "group:eng" not in before
    assert "group:eng" in after


def test_a_widget_visitor_is_only_public_whatever_its_memberships(dsn: str) -> None:
    """Task 7.2: an anonymous visitor's account (`kind = 'anonymous'`) gets `{public}`,
    even if it were somehow put in a role or group."""

    async def work(conn: asyncpg.Connection) -> frozenset[str]:
        visitor = uuid7()
        await conn.execute(
            "INSERT INTO users (id, email, kind) VALUES ($1, $2, 'anonymous')",
            visitor,
            f"visitor-{visitor}@visitors.invalid",
        )
        role = await add_group(conn, "role", "finance")
        await conn.execute(
            "INSERT INTO group_members (group_id, user_id) VALUES ($1, $2)", role, visitor
        )
        return await p.load_principals(conn, visitor)

    assert run(dsn, work) == {"public"}
