"""Principals: the short texts in an `access` list that name who may read something
(DESIGN §6.2). This module only checks their spelling; access conditions live in
`filters.py` (AGENTS §2 rule 1)."""

from __future__ import annotations

import re
from collections.abc import Iterable

from lumen.errors import LumenError

_KEY = r"[A-Za-z0-9_.@-]+"
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_PRINCIPAL = re.compile(
    rf"^(everyone|public|role:{_KEY}|group:{_KEY}|src:{_UUID}:{_KEY}|user:{_UUID})$"
)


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
