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
