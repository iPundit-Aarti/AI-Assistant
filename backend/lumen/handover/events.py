"""Live update events between API processes (task 10.1, DESIGN §15.4): `publish` sends
a Postgres `NOTIFY` with IDs only (never content); each process's hub (`live.py`) reads
the details from the database. Kept apart from the hub so any module can publish."""

from __future__ import annotations

import json
import uuid

import asyncpg

CHANNEL = "lumen_live"
MESSAGE_NEW = "message.new"
CONVERSATION_STATE = "conversation.state"
QUEUE_CHANGED = "queue.changed"
KINDS = {MESSAGE_NEW, CONVERSATION_STATE, QUEUE_CHANGED}


async def publish(
    conn: asyncpg.Connection,
    kind: str,
    conversation_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
) -> None:
    """Tell every API process that something changed (IDs only, never content). Inside a
    transaction it is sent when the transaction commits, and not at all on rollback."""
    payload: dict[str, str] = {"kind": kind}
    if conversation_id is not None:
        payload["conversation_id"] = str(conversation_id)
    if message_id is not None:
        payload["message_id"] = str(message_id)
    await conn.execute("SELECT pg_notify($1, $2)", CHANNEL, json.dumps(payload))


def parse(payload: str) -> dict[str, str] | None:
    """A NOTIFY payload as a dict, or None if it isn't one of ours."""
    try:
        data = json.loads(payload)
        if not isinstance(data, dict) or data.get("kind") not in KINDS:
            return None
        for key in ("conversation_id", "message_id"):
            if key in data:
                uuid.UUID(str(data[key]))
    except (ValueError, TypeError):
        return None
    if data["kind"] != QUEUE_CHANGED and "conversation_id" not in data:
        return None
    return {key: str(data[key]) for key in ("kind", "conversation_id", "message_id") if key in data}
