"""Principals: the short texts in an `access` list that name who may read something
(DESIGN §6.2). Security critical.

This module checks their spelling (`parse_principals`) and works out a person's
principals (`principals_for`). Access conditions themselves live in `filters.py`
(AGENTS §2 rule 1).

A person's principals:

    {"everyone", "public", "user:<id>"}
  ∪ {"group:<k>"   for groups the person belongs to (kind = group)}
  ∪ {"role:<k>"    for roles the person belongs to directly, or through role_grants of
                   their groups}
  ∪ {"src:<c>:<k>" for source groups the person belongs to (kind = source; the group's
                   key is "<connector id>:<group>")}

Anonymous visitors get only `{"public"}`; suspended, deleted and unknown people get an
empty set, so they see nothing (fail closed). The result is cached in memory for 60
seconds per person; call `forget()` whenever group memberships or role grants change.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

import asyncpg

from lumen.errors import LumenError

_KEY = r"[A-Za-z0-9_.@-]+"
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_PRINCIPAL = re.compile(
    rf"^(everyone|public|role:{_KEY}|group:{_KEY}|src:{_UUID}:{_KEY}|user:{_UUID})$"
)

ANONYMOUS: frozenset[str] = frozenset({"public"})
NOBODY: frozenset[str] = frozenset()
CACHE_SECONDS = 60.0
MAX_CACHED = 10_000  # expired entries are dropped when the cache grows past this

_PREFIX = {"group": "group:", "role": "role:", "source": "src:"}


class PrincipalError(LumenError):
    """A text that is not a principal."""

    code = "invalid_principal"


def parse_principals(values: Iterable[str]) -> list[str]:
    """Principals from command-line style values (each may hold several, comma-separated),
    checked, without duplicates, sorted."""
    found: set[str] = set()
    for value in values:
        for part in value.split(","):
            principal = part.strip()
            if not _PRINCIPAL.match(principal):
                raise PrincipalError(
                    f"{principal!r} is not a valid principal. Use everyone, public, "
                    "role:<key>, group:<key>, src:<connector id>:<group> or user:<user id>."
                )
            found.add(principal)
    return sorted(found)


# --- A person's principals ------------------------------------------------------------------


@dataclass(frozen=True)
class Membership:
    """A group, role or source group the person belongs to."""

    group_id: uuid.UUID
    kind: str  # 'role' | 'group' | 'source'
    key: str


@dataclass(frozen=True)
class Grant:
    """ "Everyone in group `group_id` has role `role_key`"."""

    group_id: uuid.UUID
    role_key: str


def principals_of(
    user_id: uuid.UUID,
    status: str | None,
    memberships: Iterable[Membership],
    grants: Iterable[Grant],
) -> frozenset[str]:
    """The person's principals from their account status, memberships and the role
    grants of their groups. Anyone not active gets nothing."""
    if status != "active":
        return NOBODY
    memberships = list(memberships)
    found = {"everyone", "public", f"user:{user_id}"}
    for membership in memberships:
        prefix = _PREFIX.get(membership.kind)
        if prefix is not None:  # an unknown kind grants nothing
            found.add(prefix + membership.key)
    mine = {membership.group_id for membership in memberships}
    found.update(f"role:{grant.role_key}" for grant in grants if grant.group_id in mine)
    return frozenset(found)


async def load_principals(conn: asyncpg.Connection, user_id: uuid.UUID) -> frozenset[str]:
    """The person's principals, read from the database now (no cache). A widget's
    anonymous visitor (`users.kind = 'anonymous'`, task 7.2) gets only `public`, whatever
    memberships its account might have (§6.2)."""
    row = await conn.fetchrow("SELECT status, kind FROM users WHERE id = $1", user_id)
    if row is None or row["status"] != "active":
        return NOBODY
    if row["kind"] != "person":
        return ANONYMOUS
    status = row["status"]
    rows = await conn.fetch(
        "SELECT g.id AS group_id, g.kind, g.key FROM group_members m "
        "JOIN groups g ON g.id = m.group_id WHERE m.user_id = $1",
        user_id,
    )
    memberships = [Membership(row["group_id"], row["kind"], row["key"]) for row in rows]
    grant_rows = await conn.fetch(
        "SELECT rg.group_id, r.key AS role_key FROM role_grants rg "
        "JOIN groups r ON r.id = rg.role_id AND r.kind = 'role' "
        "WHERE rg.group_id = ANY($1::uuid[])",
        [membership.group_id for membership in memberships],
    )
    grants = [Grant(row["group_id"], row["role_key"]) for row in grant_rows]
    return principals_of(user_id, status, memberships, grants)


# --- The cache ------------------------------------------------------------------------------

_clock = time.monotonic
_cache: dict[uuid.UUID, tuple[float, frozenset[str]]] = {}


async def principals_for(conn: asyncpg.Connection, user_id: uuid.UUID) -> frozenset[str]:
    """The person's principals, cached for 60 seconds."""
    now = _clock()
    cached = _cache.get(user_id)
    if cached is not None and cached[0] > now:
        return cached[1]
    principals = await load_principals(conn, user_id)
    if len(_cache) >= MAX_CACHED:
        for key in [key for key, (expires, _) in _cache.items() if expires <= now]:
            del _cache[key]
    _cache[user_id] = (now + CACHE_SECONDS, principals)
    return principals


def forget(user_id: uuid.UUID | None = None) -> None:
    """Clear the cached principals of one person, or of everyone (None): call after
    group memberships or role grants change, once the change is committed."""
    if user_id is None:
        _cache.clear()
    else:
        _cache.pop(user_id, None)
