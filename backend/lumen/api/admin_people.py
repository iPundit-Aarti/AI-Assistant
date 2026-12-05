"""Admin people API (DESIGN §18 `/api/admin/people…`, §17.3 People & roles, task 4.4):
people with their groups, roles and principals, and the groups from the login provider
and from sources. Read-only: roles and role grants are changed in `admin_roles.py`,
groups come from the login provider (task 4.1) and from sources. Runs as `lumen_admin`
behind `require_admin`."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from lumen.access.principals import load_principals
from lumen.api.deps import NotFound, SignedIn, admin_connection, require_admin

router = APIRouter(prefix="/api/admin/people", tags=["admin: people"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]
UserStatus = Literal["active", "suspended", "deleted"]
GroupKind = Literal["group", "source"]


class PersonRef(BaseModel):
    """A person, briefly."""

    id: uuid.UUID
    email: str
    display_name: str | None
    status: UserStatus


class PersonOut(PersonRef):
    is_admin: bool
    last_login_at: datetime | None
    roles: list[str]  # keys of the roles the person holds directly
    groups: list[str]  # keys of the login provider's groups the person is in


class PersonList(BaseModel):
    items: list[PersonOut]
    total: int


class MembershipOut(BaseModel):
    id: uuid.UUID
    kind: Literal["role", "group", "source"]
    key: str
    display_name: str
    managed_by: str


class RoleThroughGroup(BaseModel):
    """A role the person holds because one of their groups was granted it."""

    role_key: str
    role_name: str
    group_key: str
    group_name: str


class PersonDetail(PersonOut):
    memberships: list[MembershipOut]
    roles_through_groups: list[RoleThroughGroup]
    principals: list[str]  # what the person's searches use now (empty if not active)


class GroupOut(BaseModel):
    id: uuid.UUID
    kind: GroupKind
    key: str
    display_name: str
    managed_by: str
    members: int
    roles: list[str]  # keys of the roles granted to this group


class GroupDetail(GroupOut):
    member_list: list[PersonRef]


PEOPLE = """
    SELECT u.id, u.email, u.display_name, u.status, u.is_admin, u.last_login_at,
           coalesce(array_agg(g.key ORDER BY g.key) FILTER (WHERE g.kind = 'role'), '{}')
             AS roles,
           coalesce(array_agg(g.key ORDER BY g.key) FILTER (WHERE g.kind = 'group'), '{}')
             AS groups
    FROM users u
    LEFT JOIN group_members m ON m.user_id = u.id
    LEFT JOIN groups g ON g.id = m.group_id
"""
# Widget visitors (`kind = 'anonymous'`, task 7.2) are not people and are never listed.
PEOPLE_FILTER = """
    WHERE u.kind = 'person'
      AND ($1::text IS NULL OR u.email ILIKE '%' || $1 || '%'
           OR u.display_name ILIKE '%' || $1 || '%')
"""
GROUPS = """
    SELECT g.id, g.kind, g.key, g.display_name, g.managed_by,
           (SELECT count(*) FROM group_members m WHERE m.group_id = g.id) AS members,
           coalesce((SELECT array_agg(r.key ORDER BY r.key) FROM role_grants rg
                     JOIN groups r ON r.id = rg.role_id WHERE rg.group_id = g.id), '{}') AS roles
    FROM groups g
"""


def person_out(row: asyncpg.Record) -> PersonOut:
    """A PEOPLE row as the API shape."""
    return PersonOut(**{name: row[name] for name in PersonOut.model_fields})


def group_out(row: asyncpg.Record) -> GroupOut:
    """A GROUPS row as the API shape."""
    return GroupOut(**{name: row[name] for name in GroupOut.model_fields})


@router.get("/groups")
async def list_groups(_: Admin, conn: Conn, kind: GroupKind | None = None) -> list[GroupOut]:
    """Groups from the login provider and from sources, with member counts and the roles
    granted to each (roles are listed under `/api/admin/roles`)."""
    rows = await conn.fetch(
        GROUPS + " WHERE g.kind IN ('group', 'source') AND ($1::text IS NULL OR g.kind = $1) "
        "ORDER BY g.kind, lower(g.display_name)",
        kind,
    )
    return [group_out(row) for row in rows]


@router.get("/groups/{group_id}")
async def get_group(group_id: uuid.UUID, _: Admin, conn: Conn) -> GroupDetail:
    """One group with its members."""
    row = await conn.fetchrow(
        GROUPS + " WHERE g.id = $1 AND g.kind IN ('group', 'source')", group_id
    )
    if row is None:
        raise NotFound("Group not found.")
    members = await conn.fetch(
        "SELECT u.id, u.email, u.display_name, u.status FROM group_members m "
        "JOIN users u ON u.id = m.user_id WHERE m.group_id = $1 ORDER BY lower(u.email)",
        group_id,
    )
    return GroupDetail(
        **group_out(row).model_dump(), member_list=[PersonRef(**dict(m)) for m in members]
    )


@router.get("")
async def list_people(
    _: Admin,
    conn: Conn,
    q: Annotated[str | None, Query(max_length=200, description="Part of a name or email.")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PersonList:
    """People, by name, with their direct roles and their login provider's groups."""
    # Fixed SQL text; the search text is a query parameter.
    total = await conn.fetchval("SELECT count(*) FROM users u " + PEOPLE_FILTER, q)  # noqa: S608
    rows = await conn.fetch(
        PEOPLE + PEOPLE_FILTER + " GROUP BY u.id "
        "ORDER BY lower(coalesce(u.display_name, u.email::text)), u.id LIMIT $2 OFFSET $3",
        q,
        limit,
        offset,
    )
    return PersonList(items=[person_out(row) for row in rows], total=total)


@router.get("/{user_id}")
async def get_person(user_id: uuid.UUID, _: Admin, conn: Conn) -> PersonDetail:
    """One person: memberships, roles held through groups, and their principals now."""
    row = await conn.fetchrow(PEOPLE + " WHERE u.id = $1 GROUP BY u.id", user_id)
    if row is None:
        raise NotFound("Person not found.")
    memberships = await conn.fetch(
        "SELECT g.id, g.kind, g.key, g.display_name, g.managed_by FROM group_members m "
        "JOIN groups g ON g.id = m.group_id WHERE m.user_id = $1 ORDER BY g.kind, g.key",
        user_id,
    )
    through = await conn.fetch(
        """
        SELECT DISTINCT r.key AS role_key, r.display_name AS role_name,
               g.key AS group_key, g.display_name AS group_name
        FROM group_members m
        JOIN role_grants rg ON rg.group_id = m.group_id
        JOIN groups r ON r.id = rg.role_id AND r.kind = 'role'
        JOIN groups g ON g.id = m.group_id
        WHERE m.user_id = $1
        ORDER BY r.key, g.key
        """,
        user_id,
    )
    # Read now, not from the 60 s cache: the admin sees the current answer.
    principals = await load_principals(conn, user_id)
    return PersonDetail(
        **person_out(row).model_dump(),
        memberships=[MembershipOut(**dict(m)) for m in memberships],
        roles_through_groups=[RoleThroughGroup(**dict(t)) for t in through],
        principals=sorted(principals),
    )
