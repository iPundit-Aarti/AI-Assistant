"""A person's principals (task 4.2 Check, DESIGN §6.2): direct role, role through a group
grant, source group, suspended -> empty, anonymous -> {public}, cache cleared after a
change. The database is replaced by a small fake that answers the loader's two queries."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from lumen.access import principals as p
from lumen.access.principals import ANONYMOUS, Grant, Membership, principals_of

USER = uuid.UUID("0190a000-0000-7000-8000-000000000001")
OTHER = uuid.UUID("0190a000-0000-7000-8000-000000000002")
CONNECTOR = "0190a000-0000-7000-8000-0000000000c1"
ENG = uuid.UUID("0190a000-0000-7000-8000-00000000e001")
FINANCE = uuid.UUID("0190a000-0000-7000-8000-00000000f001")
HR_TEAM = uuid.UUID("0190a000-0000-7000-8000-00000000a001")
BASE = {"everyone", "public", f"user:{USER}"}


def test_an_active_user_without_groups_has_the_base_principals() -> None:
    assert principals_of(USER, "active", [], []) == BASE


def test_check_direct_role() -> None:
    memberships = [Membership(FINANCE, "role", "finance")]
    assert principals_of(USER, "active", memberships, []) == BASE | {"role:finance"}


def test_check_role_through_a_group_grant() -> None:
    memberships = [Membership(ENG, "group", "eng")]
    grants = [Grant(group_id=ENG, role_key="engineering-docs")]
    assert principals_of(USER, "active", memberships, grants) == BASE | {
        "group:eng",
        "role:engineering-docs",
    }


def test_a_grant_to_a_group_the_user_is_not_in_gives_nothing() -> None:
    grants = [Grant(group_id=ENG, role_key="engineering-docs")]
    assert principals_of(USER, "active", [], grants) == BASE


def test_check_source_group() -> None:
    memberships = [Membership(HR_TEAM, "source", f"{CONNECTOR}:hr-team")]
    assert principals_of(USER, "active", memberships, []) == BASE | {f"src:{CONNECTOR}:hr-team"}


@pytest.mark.parametrize("status", ["suspended", "deleted", None])
def test_check_suspended_deleted_or_unknown_users_get_an_empty_set(status: str | None) -> None:
    memberships = [Membership(FINANCE, "role", "finance")]
    assert principals_of(USER, status, memberships, []) == frozenset()


def test_check_anonymous_is_only_public() -> None:
    assert ANONYMOUS == frozenset({"public"})


def test_an_unknown_group_kind_gives_nothing() -> None:
    assert principals_of(USER, "active", [Membership(ENG, "other", "x")], []) == BASE


# --- The cache ------------------------------------------------------------------------------


class FakeConn:
    """Answers the loader's queries from plain data; counts how often it was asked."""

    def __init__(self) -> None:
        self.status: dict[uuid.UUID, str] = {USER: "active", OTHER: "active"}
        self.members: dict[uuid.UUID, list[dict[str, Any]]] = {USER: [], OTHER: []}
        self.grants: list[dict[str, Any]] = []
        self.loads = 0

    async def fetchrow(self, sql: str, user_id: uuid.UUID) -> dict[str, Any] | None:
        self.loads += 1
        status = self.status.get(user_id)
        return None if status is None else {"status": status, "kind": "person"}

    async def fetch(self, sql: str, arg: Any) -> list[dict[str, Any]]:
        if "role_grants" in sql:
            return [g for g in self.grants if g["group_id"] in arg]
        return self.members.get(arg, [])


@pytest.fixture(autouse=True)
def clean_cache() -> Iterator[None]:
    p.forget()
    yield
    p.forget()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr(p, "_clock", lambda: now[0])
    return now


async def test_principals_are_cached_for_60_seconds(clock: list[float]) -> None:
    conn: Any = FakeConn()
    assert await p.principals_for(conn, USER) == BASE
    conn.members[USER] = [{"group_id": FINANCE, "kind": "role", "key": "finance"}]
    clock[0] += 59
    assert await p.principals_for(conn, USER) == BASE
    assert conn.loads == 1
    clock[0] += 2
    assert await p.principals_for(conn, USER) == BASE | {"role:finance"}
    assert conn.loads == 2


async def test_check_cache_cleared_after_a_change(clock: list[float]) -> None:
    conn: Any = FakeConn()
    assert await p.principals_for(conn, USER) == BASE
    assert await p.principals_for(conn, OTHER) == {"everyone", "public", f"user:{OTHER}"}
    conn.members[USER] = [{"group_id": ENG, "kind": "group", "key": "eng"}]
    conn.grants = [{"group_id": ENG, "role_key": "engineering-docs"}]
    p.forget(USER)
    assert await p.principals_for(conn, USER) == BASE | {
        "group:eng",
        "role:engineering-docs",
    }
    assert conn.loads == 3
    # A change that may touch many people (a role grant) clears everyone.
    conn.status[OTHER] = "suspended"
    p.forget()
    assert await p.principals_for(conn, OTHER) == frozenset()
