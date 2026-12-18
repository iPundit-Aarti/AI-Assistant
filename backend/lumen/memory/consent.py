"""Consent to memory (task 9.1, DESIGN §14.1).

Two categories, both off until the person switches them on: `preferences` (language,
answer length, format) and `work_context` (team, projects, tools they use). There is no
personal-details category. An answer counts only for the policy version it was given
for: after the text changes, the person is asked again and, until they answer, nothing
counts as consented (fail closed). Anonymous widget visitors are never asked and never
consent.

`memory_allowed` is the gate for the memory job and recall: memory switched on in the
settings, the conversation remembers (`conversations.remember`), and the person consented
to at least one category of the current version.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg

from lumen.memory.policy import Policy, load_policy

CATEGORIES = ("preferences", "work_context")


@dataclass(frozen=True)
class ConsentState:
    """The person's choices for the current policy, and whether the card must be shown."""

    policy: Policy
    granted: frozenset[str]  # categories consented to for this version
    needs_answer: bool  # no answer yet for this version: show the card


async def load_consent(conn: asyncpg.Connection, user_id: uuid.UUID) -> ConsentState:
    """The person's consent for the current policy version."""
    policy = await load_policy(conn)
    rows = await conn.fetch(
        "SELECT category, granted FROM consents WHERE user_id = $1 AND policy_version = $2",
        user_id,
        policy.version,
    )
    answered = {row["category"] for row in rows}
    granted = frozenset(row["category"] for row in rows if row["granted"])
    return ConsentState(policy, granted, needs_answer=not set(CATEGORIES) <= answered)


async def save_consent(
    conn: asyncpg.Connection, user_id: uuid.UUID, choices: dict[str, bool], version: str
) -> None:
    """Record the person's answer for every category (a missing one counts as off)."""
    async with conn.transaction():
        for category in CATEGORIES:
            await conn.execute(
                """
                INSERT INTO consents (user_id, category, granted, policy_version)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (user_id, category) DO UPDATE SET granted = EXCLUDED.granted,
                    policy_version = EXCLUDED.policy_version, updated_at = now()
                """,
                user_id,
                category,
                bool(choices.get(category, False)),
                version,
            )


async def consented_categories(conn: asyncpg.Connection, user_id: uuid.UUID) -> frozenset[str]:
    """The categories the person consented to for the current policy version."""
    return (await load_consent(conn, user_id)).granted


async def memory_allowed(
    conn: asyncpg.Connection, *, enabled: bool, user_id: uuid.UUID, remember: bool
) -> bool:
    """May memories be made or used for this conversation? `enabled` is
    `settings.memory.enabled`; `remember` the conversation's switch."""
    if not enabled or not remember:
        return False
    return bool(await consented_categories(conn, user_id))
