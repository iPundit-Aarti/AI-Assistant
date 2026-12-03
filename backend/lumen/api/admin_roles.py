"""Admin roles API (DESIGN §18 `/api/admin/roles…`, §5.1, §17.3 People & roles, task
4.4): portal roles, who holds them directly, and role grants ("everyone in group X has
role Y"). Security critical: these decide people's principals (DESIGN §6.2).

- A role's key is what documents' `access` lists name (`role:<key>`), so it never
  changes after the role is created; only its display name does.
- Every change is audited, and the principals cache (60 s) is cleared after the commit,
  so the next request sees the change (`principals.forget`).
- Documents' `access` lists don't change here: they name roles, not people.

Runs as `lumen_admin` behind `require_admin`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, field_validator

from lumen import audit
from lumen.access.explain import role_people
from lumen.access.principals import forget, parse_principals
from lumen.api.admin_people import PersonRef
from lumen.api.deps import Conflict, NotFound, SignedIn, admin_connection, require_admin
from lumen.errors import LumenError
from lumen.ids import uuid7

router = APIRouter(prefix="/api/admin/roles", tags=["admin: roles"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]


class NotAGroup(LumenError):
    """Roles are granted to groups from the login provider or a source, not to roles."""

    code = "not_a_group"


class RoleIn(BaseModel):
    key: str = Field(min_length=1, max_length=100)  # 'finance' -> principal 'role:finance'
    display_name: str = Field(min_length=1, max_length=200)

    @field_validator("key", "display_name")
    @classmethod
    def stripped(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter a value.")
        return value.strip()


class RoleUpdate(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)

    @field_validator("display_name")
    @classmethod
    def stripped(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter a name.")
        return value.strip()


class RoleGroupRef(BaseModel):
    """A group a role is granted to."""

    id: uuid.UUID
    kind: str  # 'group' | 'source'
    key: str
    display_name: str


class RoleOut(BaseModel):
    id: uuid.UUID
    key: str
    display_name: str
    managed_by: str
    members: int  # people who hold the role directly
    people: int  # active people who hold it, directly or through a granted group
    granted_to: list[RoleGroupRef]


class RoleDetail(RoleOut):
    member_list: list[PersonRef]  # direct members


async def _role_row(conn: asyncpg.Connection, role_id: uuid.UUID) -> asyncpg.Record:
    row = await conn.fetchrow(
        "SELECT id, key, display_name, managed_by FROM groups WHERE id = $1 AND kind = 'role'",
        role_id,
    )
    if row is None:
        raise NotFound("Role not found.")
    return row


async def _editable(conn: asyncpg.Connection, role_id: uuid.UUID) -> asyncpg.Record:
    """The role, if the portal manages it (all roles do today; DESIGN §5.1)."""
    row = await _role_row(conn, role_id)
    if row["managed_by"] != "portal":
        raise Conflict("This role is managed outside the portal and can't be changed here.")
    return row


async def role_out(conn: asyncpg.Connection, role_id: uuid.UUID) -> RoleOut:
    """A role with its counts and the groups it is granted to."""
    row = await _role_row(conn, role_id)
    members = await conn.fetchval("SELECT count(*) FROM group_members WHERE group_id = $1", role_id)
    granted = await conn.fetch(
        "SELECT g.id, g.kind, g.key, g.display_name FROM role_grants rg "
        "JOIN groups g ON g.id = rg.group_id WHERE rg.role_id = $1 ORDER BY lower(g.display_name)",
        role_id,
    )
    return RoleOut(
        **dict(row),
        members=members,
        people=await role_people(conn, role_id),
        granted_to=[RoleGroupRef(**dict(g)) for g in granted],
    )


async def role_detail(conn: asyncpg.Connection, role_id: uuid.UUID) -> RoleDetail:
    """A role with its direct members."""
    out = await role_out(conn, role_id)
    members = await conn.fetch(
        "SELECT u.id, u.email, u.display_name, u.status FROM group_members m "
        "JOIN users u ON u.id = m.user_id WHERE m.group_id = $1 ORDER BY lower(u.email)",
        role_id,
    )
    return RoleDetail(**out.model_dump(), member_list=[PersonRef(**dict(m)) for m in members])


@router.get("")
async def list_roles(_: Admin, conn: Conn) -> list[RoleOut]:
    """Every role, by name."""
    ids = await conn.fetch(
        "SELECT id FROM groups WHERE kind = 'role' ORDER BY lower(display_name), key"
    )
    return [await role_out(conn, row["id"]) for row in ids]


@router.post("", status_code=201)
async def create_role(body: RoleIn, admin: Admin, conn: Conn) -> RoleDetail:
    """Add a role. Its key can't be changed later (documents' access names it)."""
    parse_principals([f"role:{body.key}"])  # the key must make a valid principal (400)
    role_id = uuid7()
    try:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO groups (id, kind, key, display_name, managed_by) "
                "VALUES ($1, 'role', $2, $3, 'portal')",
                role_id,
                body.key,
                body.display_name,
            )
            await audit.write(
                conn, admin.id, "role.create", target=f"role:{role_id}", details={"key": body.key}
            )
    except asyncpg.UniqueViolationError:
        raise Conflict(f"There is already a role {body.key!r}.") from None
    return await role_detail(conn, role_id)


@router.get("/{role_id}")
async def get_role(role_id: uuid.UUID, _: Admin, conn: Conn) -> RoleDetail:
    """One role with its direct members and the groups it is granted to."""
    return await role_detail(conn, role_id)


@router.patch("/{role_id}")
async def update_role(role_id: uuid.UUID, body: RoleUpdate, admin: Admin, conn: Conn) -> RoleDetail:
    """Rename a role (its key stays)."""
    async with conn.transaction():
        await _editable(conn, role_id)
        await conn.execute(
            "UPDATE groups SET display_name = $2 WHERE id = $1", role_id, body.display_name
        )
        await audit.write(
            conn, admin.id, "role.update", target=f"role:{role_id}", details={"fields": ["name"]}
        )
    return await role_detail(conn, role_id)


@router.delete("/{role_id}", status_code=204)
async def delete_role(role_id: uuid.UUID, admin: Admin, conn: Conn) -> Response:
    """Remove a role with its memberships and grants. Documents whose access names the
    role keep the principal; nobody holds it any more, unless a role with the same key
    is created again."""
    async with conn.transaction():
        row = await _editable(conn, role_id)
        members = await conn.fetchval(
            "SELECT count(*) FROM group_members WHERE group_id = $1", role_id
        )
        grants = await conn.fetchval("SELECT count(*) FROM role_grants WHERE role_id = $1", role_id)
        # Memberships and grants go with it (ON DELETE CASCADE).
        await conn.execute("DELETE FROM groups WHERE id = $1", role_id)
        await audit.write(
            conn,
            admin.id,
            "role.delete",
            target=f"role:{role_id}",
            details={"key": row["key"], "members": members, "grants": grants},
        )
    forget()  # after the commit: everyone who held it loses it now
    return Response(status_code=204)


async def _change_member(
    conn: asyncpg.Connection, role_id: uuid.UUID, user_id: uuid.UUID, admin: SignedIn, add: bool
) -> None:
    async with conn.transaction():
        await _editable(conn, role_id)
        if not await conn.fetchval("SELECT EXISTS (SELECT FROM users WHERE id = $1)", user_id):
            raise NotFound("Person not found.")
        if add:
            await conn.execute(
                "INSERT INTO group_members (group_id, user_id) VALUES ($1, $2) "
                "ON CONFLICT DO NOTHING",
                role_id,
                user_id,
            )
        else:
            await conn.execute(
                "DELETE FROM group_members WHERE group_id = $1 AND user_id = $2", role_id, user_id
            )
        await audit.write(
            conn,
            admin.id,
            "role.member",
            target=f"role:{role_id}",
            details={"change": "add" if add else "remove", "user_id": str(user_id)},
        )
    forget(user_id)  # after the commit


@router.put("/{role_id}/members/{user_id}")
async def add_member(
    role_id: uuid.UUID, user_id: uuid.UUID, admin: Admin, conn: Conn
) -> RoleDetail:
    """Give a person the role directly."""
    await _change_member(conn, role_id, user_id, admin, add=True)
    return await role_detail(conn, role_id)


@router.delete("/{role_id}/members/{user_id}", status_code=204)
async def remove_member(
    role_id: uuid.UUID, user_id: uuid.UUID, admin: Admin, conn: Conn
) -> Response:
    """Take the role away from a person (a role through one of their groups stays)."""
    await _change_member(conn, role_id, user_id, admin, add=False)
    return Response(status_code=204)


async def _change_grant(
    conn: asyncpg.Connection, role_id: uuid.UUID, group_id: uuid.UUID, admin: SignedIn, add: bool
) -> None:
    async with conn.transaction():
        await _editable(conn, role_id)
        kind = await conn.fetchval("SELECT kind FROM groups WHERE id = $1", group_id)
        if kind is None:
            raise NotFound("Group not found.")
        if kind not in ("group", "source"):
            raise NotAGroup("A role can be granted only to a group, not to another role.")
        if add:
            await conn.execute(
                "INSERT INTO role_grants (role_id, group_id) VALUES ($1, $2) "
                "ON CONFLICT DO NOTHING",
                role_id,
                group_id,
            )
        else:
            await conn.execute(
                "DELETE FROM role_grants WHERE role_id = $1 AND group_id = $2", role_id, group_id
            )
        await audit.write(
            conn,
            admin.id,
            "role.grant",
            target=f"role:{role_id}",
            details={"change": "add" if add else "remove", "group_id": str(group_id)},
        )
    forget()  # after the commit: every member of the group


@router.put("/{role_id}/grants/{group_id}")
async def add_grant(
    role_id: uuid.UUID, group_id: uuid.UUID, admin: Admin, conn: Conn
) -> RoleDetail:
    """Everyone in the group gets the role."""
    await _change_grant(conn, role_id, group_id, admin, add=True)
    return await role_detail(conn, role_id)


@router.delete("/{role_id}/grants/{group_id}", status_code=204)
async def remove_grant(
    role_id: uuid.UUID, group_id: uuid.UUID, admin: Admin, conn: Conn
) -> Response:
    """The group's members no longer get the role through it."""
    await _change_grant(conn, role_id, group_id, admin, add=False)
    return Response(status_code=204)
