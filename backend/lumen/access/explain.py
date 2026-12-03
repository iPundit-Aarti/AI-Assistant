"""The **Why can these people see it?** explanation (task 4.4, DESIGN §6.3, §17.3): the
steps of the access decision in order (first match wins), which step decided, and who
each principal in the document's `access` covers today.

Explaining never changes anything: the decision itself is `decide.choose_access`, and a
test checks that the deciding step here always gives exactly what it stores. Runs on an
admin connection (`lumen_admin`), only behind `require_admin`.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import asyncpg

from lumen.access.decide import Rule, best_rule, choose_access, load_decision_inputs

NOBODY_WARNING = "Nobody can see this document."
StepName = Literal["override", "source_permissions", "rule", "default"]
Kind = Literal["everyone", "public", "role", "group", "source", "user", "unknown"]
_KINDS: dict[str, Kind] = {"role": "role", "group": "group", "src": "source", "user": "user"}

SOURCE_WARNING = "This source's own permissions couldn't be read, so nobody can see this document."


@dataclass(frozen=True)
class Step:
    """One step of the access decision (DESIGN §6.3, in order)."""

    name: StepName
    applies: bool  # the step has a value for this document
    used: bool  # this step decided the access (the first step that applies)
    access: tuple[str, ...] | None  # what the step gives, sorted (None if it doesn't apply)
    rule_prefix: str | None = None  # the matching rule, for the 'rule' step


def decision_steps(
    *,
    override: Sequence[str] | None,
    access_mode: str,
    source_access: Sequence[str] | None,
    rules: Sequence[Rule],
    default_access: Sequence[str],
    path: str | None,
) -> list[Step]:
    """The four steps of the decision, with the first one that applies marked `used`.
    Same order and meaning as `choose_access`."""
    source_mode = access_mode == "source_permissions"
    # In source_permissions mode, portal rules are never used (§6.3).
    rule = None if source_mode else best_rule(rules, path)
    candidates: list[tuple[StepName, bool, Sequence[str] | None, str | None]] = [
        ("override", override is not None, override, None),
        # Missing or unreadable source permissions apply too: they mean nobody (§6.3).
        ("source_permissions", source_mode, (source_access or ()) if source_mode else None, None),
        ("rule", rule is not None, None, None),
        ("default", True, default_access, None),
    ]
    if rule is not None:
        candidates[2] = ("rule", True, rule.access, rule.path_prefix)
    steps = []
    decided = False
    for name, applies, access, prefix in candidates:
        used = applies and not decided
        decided = decided or applies
        steps.append(
            Step(
                name=name,
                applies=applies,
                used=used,
                access=tuple(sorted(set(access))) if applies and access is not None else None,
                rule_prefix=prefix,
            )
        )
    return steps


def deciding_step(steps: Sequence[Step]) -> Step:
    """The step that decided the access."""
    return next(step for step in steps if step.used)


def describe_principal(principal: str) -> tuple[Kind, str]:
    """(kind, key) of a principal: ('role', 'finance') for 'role:finance'; 'everyone'
    and 'public' are their own kind; anything else is ('unknown', principal)."""
    if principal == "everyone":
        return "everyone", principal
    if principal == "public":
        return "public", principal
    prefix, _, key = principal.partition(":")
    kind = _KINDS.get(prefix)
    if kind is not None and key:
        return kind, key
    return "unknown", principal


@dataclass(frozen=True)
class Covered:
    """Who one principal covers today."""

    principal: str
    kind: Kind
    name: str  # display name of the role, group or person; the key if unknown
    known: bool  # the role, group or person exists
    people: int  # active people it covers now
    through: tuple[str, ...] = ()  # for a role: the groups it is granted to


@dataclass(frozen=True)
class Explanation:
    """Why a document's access is what it is, and who that is."""

    access: tuple[str, ...]  # stored on the document (and its chunks)
    decided_by: StepName
    steps: list[Step]
    principals: list[Covered]  # for the stored access
    update_pending: bool  # the rules changed and the worker hasn't applied them yet
    warning: str | None


_ACTIVE = "SELECT count(*) FROM users WHERE status = 'active'"
_GROUP = "SELECT id, display_name FROM groups WHERE kind = $1 AND key = $2"
_MEMBERS = """
    SELECT count(*) FROM group_members m JOIN users u ON u.id = m.user_id
    WHERE m.group_id = $1 AND u.status = 'active'
"""
# Direct members of the role, and members of every group the role is granted to.
_ROLE_PEOPLE = """
    SELECT count(*) FROM users u
    WHERE u.status = 'active' AND u.id IN (
      SELECT m.user_id FROM group_members m WHERE m.group_id = $1
      UNION
      SELECT m.user_id FROM role_grants rg JOIN group_members m ON m.group_id = rg.group_id
      WHERE rg.role_id = $1)
"""
_GRANTED_TO = """
    SELECT g.display_name FROM role_grants rg JOIN groups g ON g.id = rg.group_id
    WHERE rg.role_id = $1 ORDER BY g.display_name
"""


async def role_people(conn: asyncpg.Connection, role_id: uuid.UUID) -> int:
    """Active people who hold the role, directly or through a group it is granted to."""
    return int(await conn.fetchval(_ROLE_PEOPLE, role_id))


async def who_is_covered(conn: asyncpg.Connection, principal: str) -> Covered:
    """Who `principal` covers today (counts of active people only)."""
    kind, key = describe_principal(principal)
    if kind in ("everyone", "public"):
        name = "Everyone signed in" if kind == "everyone" else "Everyone, also anonymous visitors"
        return Covered(principal, kind, name, True, int(await conn.fetchval(_ACTIVE)))
    if kind == "user":
        try:
            user_id = uuid.UUID(key)
        except ValueError:
            return Covered(principal, kind, key, False, 0)
        row = await conn.fetchrow(
            "SELECT coalesce(display_name, email::text) AS name, status FROM users WHERE id = $1",
            user_id,
        )
        if row is None:
            return Covered(principal, kind, key, False, 0)
        return Covered(principal, kind, row["name"], True, int(row["status"] == "active"))
    if kind in ("role", "group", "source"):
        group = await conn.fetchrow(_GROUP, kind, key)
        if group is None:
            return Covered(principal, kind, key, False, 0)
        if kind == "role":
            through = tuple(r["display_name"] for r in await conn.fetch(_GRANTED_TO, group["id"]))
            people = await role_people(conn, group["id"])
            return Covered(principal, kind, group["display_name"], True, people, through)
        people = int(await conn.fetchval(_MEMBERS, group["id"]))
        return Covered(principal, kind, group["display_name"], True, people)
    return Covered(principal, kind, key, False, 0)


async def explain_document(conn: asyncpg.Connection, document_id: uuid.UUID) -> Explanation | None:
    """The explanation for a stored document (None if it doesn't exist)."""
    inputs = await load_decision_inputs(conn, document_id)
    if inputs is None:
        return None
    # Source permissions are not read yet (phase 7), as in `decide_access`: None.
    steps = decision_steps(
        override=inputs.override,
        access_mode=inputs.access_mode,
        source_access=None,
        rules=inputs.rules,
        default_access=inputs.default_access,
        path=inputs.path,
    )
    step = deciding_step(steps)
    decided = choose_access(
        override=inputs.override,
        access_mode=inputs.access_mode,
        source_access=None,
        rules=inputs.rules,
        default_access=inputs.default_access,
        path=inputs.path,
    )
    stored = sorted(set(inputs.stored_access))
    warning = None
    if not stored:
        warning = SOURCE_WARNING if step.name == "source_permissions" else NOBODY_WARNING
    return Explanation(
        access=tuple(stored),
        decided_by=step.name,
        steps=steps,
        principals=[await who_is_covered(conn, principal) for principal in stored],
        update_pending=stored != decided,
        warning=warning,
    )
