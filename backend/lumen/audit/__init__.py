"""The audit log (DESIGN §5.5, §19.1): an append-only record of sign-ins, admin changes,
searches and tool calls. The app's database logins may add and read rows, never change
or delete them. `details` must never hold message text or personal values."""

from __future__ import annotations

import json
import uuid
from typing import Any

import asyncpg


async def write(
    conn: asyncpg.Connection,
    actor_id: uuid.UUID | None,
    action: str,
    *,
    target: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Add one audit row. `action` like `source.create`, `target` like `source:<id>`."""
    await conn.execute(
        "INSERT INTO audit_log (actor_id, action, target, details) VALUES ($1, $2, $3, $4::jsonb)",
        actor_id,
        action,
        target,
        json.dumps(details or {}),
    )
