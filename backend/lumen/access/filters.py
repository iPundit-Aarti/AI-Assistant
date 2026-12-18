"""Access conditions: the ONLY place they are written (AGENTS §2 rule 1, DESIGN §6.4).

Lock 1: every query that reads chunks for a person includes `visible_chunks(...)` in its
WHERE clause, so rows they may not see are never ranked or returned (filter before
ranking). Lock 3: `check_visible` checks the returned rows again in Python; it should
never fire, and exists to catch bugs.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import structlog

from lumen.access.principals import parse_principals
from lumen.errors import LumenError

log = structlog.get_logger(__name__)

_COLUMN = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)?$")


class AccessViolation(LumenError):
    """A row the person may not see reached Python: a bug, never shown to them."""

    code = "access_violation"


@dataclass(frozen=True)
class Visible:
    """The access condition for one person's principals."""

    principals: tuple[str, ...]
    admin: bool = False

    def sql(self, column: str, param: int) -> str:
        """Return this access condition using the parameter at `param`."""
        if not _COLUMN.match(column):
            raise ValueError(f"not a column name: {column!r}")
        if self.admin:
            return f"(${param}::text[] IS NULL OR {column} && ${param}::text[])"
        return f"{column} && ${param}::text[]"

    @property
    def param(self) -> list[str] | None:
        """The query parameter; None permits all rows only in an admin search."""
        return None if self.admin else list(self.principals)


def visible_chunks(principals: Iterable[str], *, admin: bool = False) -> Visible:
    """The condition for rows readable by someone with these principals (§6.2).

    The admin option is for admin-only search routes using the `lumen_admin` database
    role; all regular searches remain filtered by principals.
    """
    return Visible(tuple(parse_principals(principals)), admin)


def why_visible(access: Sequence[str], principals: Sequence[str]) -> list[str]:
    """The principals that let the person read a row (for `--explain`)."""
    return sorted(set(access) & set(principals))


def check_visible(access_lists: Iterable[Sequence[str]], principals: Sequence[str]) -> None:
    """Lock 3: raise AccessViolation (and log a security alert) if any row's access
    shares no principal with the person's."""
    allowed = set(principals)
    for access in access_lists:
        if not allowed & set(access):
            log.error("security_access_violation", principals=len(allowed))
            raise AccessViolation("a search returned a passage this person may not see")


# --- Memories (task 9.2, DESIGN §14.2) ---------------------------------------------------------

OPEN_PRINCIPALS = frozenset({"everyone", "public"})  # a document with one of these isn't restricted


@dataclass(frozen=True)
class UsableMemories:
    """The condition for memories a person may still use: no `needs_access`, or one they
    still hold at least one principal of."""

    principals: tuple[str, ...]

    def sql(self, column: str, param: int) -> str:
        """Return this condition using the parameter at `param`."""
        if not _COLUMN.match(column):
            raise ValueError(f"not a column name: {column!r}")
        return f"({column} IS NULL OR {column} && ${param}::text[])"

    @property
    def param(self) -> list[str]:
        """The query parameter."""
        return list(self.principals)


def usable_memories(principals: Iterable[str]) -> UsableMemories:
    """The condition for the memories someone with these principals may use (§14.2)."""
    return UsableMemories(tuple(parse_principals(principals)))


def memory_needs_access(
    access_lists: Iterable[Sequence[str]], principals: Iterable[str]
) -> frozenset[str] | None:
    """`needs_access` for a memory made from messages that cited documents with these
    access lists (§14.2): None if none of them is restricted; otherwise the principals
    the person held that let them read every restricted one. An empty set means the
    memory can't be kept (fail closed): the person held no such principal, or the
    restricted documents share none.

    With one restricted document this is exactly §14.2. With several, only principals
    that open all of them are kept, so holding one of them still means the person may
    read every document the memory came from."""
    held = set(principals) - OPEN_PRINCIPALS
    needed: frozenset[str] | None = None
    for access in access_lists:
        if OPEN_PRINCIPALS & set(access):
            continue
        opening = frozenset(held & set(access))
        needed = opening if needed is None else needed & opening
    return needed


def combine_needs_access(
    first: frozenset[str] | None, second: frozenset[str] | None
) -> frozenset[str] | None:
    """`needs_access` of a memory updated from another conversation: both conditions
    must hold (None = no condition)."""
    if first is None:
        return second
    if second is None:
        return first
    return first & second
