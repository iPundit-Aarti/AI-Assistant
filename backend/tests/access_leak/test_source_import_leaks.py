"""Access-leak checks for admin chat source-import actions."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import asyncpg
from fastapi.testclient import TestClient

from tests.integration.test_admin_api import sign_in

pytest_plugins = ("tests.integration.test_admin_api",)


def test_non_admin_cannot_create_a_pending_source_action(
    env: dict[str, Any],
) -> None:
    client = sign_in(env["client"], "user@example.com")
    response = client.post("/api/conversations", json={})
    assert response.status_code == 201
    result = client.post(
        f"/api/conversations/{response.json()['id']}/source-import",
        json={},
    )
    assert result.status_code == 403
    assert result.json()["code"] == "admin_only"
    assert not asyncio.run(_actions(env["dsn"]))


def test_source_action_is_bound_to_its_admin_and_conversation(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    created = admin.post("/api/conversations", json={})
    assert created.status_code == 201
    conversation_id = created.json()["id"]

    response = admin.post(
        f"/api/conversations/{conversation_id}/source-import",
        json={},
    )

    assert response.status_code == 201, response.text
    card = response.json()["card"]
    assert card["action_id"] == response.json()["action_id"]
    assert card["status"] == "file_required"
    detail = admin.get(f"/api/conversations/{conversation_id}").json()
    assert detail["messages"][-1]["source_action"]["action_id"] == card["action_id"]

    another = admin.post("/api/conversations", json={})
    assert another.status_code == 201
    cross_action = admin.post(
        f"/api/conversations/{another.json()['id']}/source-import/{card['action_id']}/cancel",
        json={},
    )
    assert cross_action.status_code == 404

    other = sign_in(env["client"], "user@example.com")
    assert other.get(f"/api/conversations/{conversation_id}").status_code == 404
    wrong_conversation = other.post(
        f"/api/conversations/{conversation_id}/source-import/{card['action_id']}/cancel",
        json={},
    )
    assert wrong_conversation.status_code == 403
    assert asyncio.run(_action_owner(env["dsn"], card["action_id"])) == (
        env["users"]["admin@example.com"],
        uuid.UUID(conversation_id),
    )


async def _actions(dsn: str) -> list[str]:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetch("SELECT id FROM source_import_actions")
    finally:
        await conn.close()


async def _action_owner(dsn: str, action_id: str) -> tuple[Any, Any]:
    conn = await asyncpg.connect(dsn)
    try:
        row = await conn.fetchrow(
            "SELECT user_id, conversation_id FROM source_import_actions WHERE id = $1",
            uuid.UUID(action_id),
        )
        return row["user_id"], row["conversation_id"]
    finally:
        await conn.close()
