"""The memory policy text (task 9.1, DESIGN §14.1, §17.3 Settings).

The consent card shows this text. An admin edits it in the portal's Settings; saving a
changed text gives it the next version number, and everyone's earlier answers no longer
count: the card shows again (consents are kept per `policy_version`). Before anything is
saved, the default text is version "1".
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import asyncpg

POLICY_KEY = "memory.policy"
DEFAULT_VERSION = "1"
MAX_POLICY_CHARACTERS = 2000
DEFAULT_POLICY_TEXT = (
    "The assistant can remember a few things from your conversations to give better "
    "answers later. Preferences: the language, answer length and format you like. "
    "Work context: your team, projects and the tools you use. It never remembers "
    "personal details. Both are off unless you switch them on. You can see, delete or "
    "export what it remembers at any time in your settings."
)


@dataclass(frozen=True)
class Policy:
    """The memory policy text and its version."""

    text: str
    version: str


async def load_policy(conn: asyncpg.Connection) -> Policy:
    """The current policy (the default text, version "1", before an admin saves one)."""
    value = await conn.fetchval("SELECT value FROM settings WHERE key = $1", POLICY_KEY)
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict) or not value.get("text") or not value.get("version"):
        return Policy(DEFAULT_POLICY_TEXT, DEFAULT_VERSION)
    return Policy(str(value["text"]), str(value["version"]))


async def save_policy(conn: asyncpg.Connection, text: str, admin_id: uuid.UUID) -> Policy:
    """Save the text; a changed text gets the next version (call inside a transaction).
    The same text keeps its version, so nobody is asked again for nothing."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", POLICY_KEY)
    current = await load_policy(conn)
    text = text.strip()
    if text == current.text:
        return current
    saved = Policy(text, str(int(current.version) + 1))
    await conn.execute(
        """
        INSERT INTO settings (key, value, updated_by) VALUES ($1, $2::jsonb, $3)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
            updated_by = EXCLUDED.updated_by, updated_at = now()
        """,
        POLICY_KEY,
        json.dumps({"text": saved.text, "version": saved.version}),
        admin_id,
    )
    return saved
