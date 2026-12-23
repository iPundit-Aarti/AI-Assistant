"""Pilot part B: website sources added, listed, updated and deleted from the chat."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from tests.integration.test_admin_api import query, sign_in

pytest_plugins = ("tests.integration.test_admin_api",)


def _intent(client: TestClient, conversation_id: str, text: str) -> dict[str, Any]:
    response = client.post(
        f"/api/conversations/{conversation_id}/source-import/intent", json={"text": text}
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _step(client: TestClient, conversation_id: str, action_id: str, path: str, body: Any) -> Any:
    response = client.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/{path}", json=body
    )
    assert response.status_code == 200, response.text
    return response.json()["card"]


def _add_website(client: TestClient, url: str, mode: str) -> tuple[str, dict[str, Any]]:
    """Run the whole chat flow and return the conversation id and the final card."""
    conversation = client.post("/api/conversations", json={}).json()["id"]
    card = _intent(client, conversation, f"add website {url}")["card"]
    action = card["action_id"]
    assert card["status"] == "choose_website_mode"
    card = _step(client, conversation, action, "website/mode", {"mode": mode})
    assert card["status"] == "choose_access"
    card = _step(
        client, conversation, action, "access", {"choice": "everyone", "principals": ["everyone"]}
    )
    assert card["status"] == "review"
    assert card["website_url"] and card["website_mode"] == mode
    card = _step(client, conversation, action, "confirm", {"confirmed": True})
    assert card["status"] == "confirmed"
    response = client.post(f"/api/conversations/{conversation}/source-import/{action}/import")
    assert response.status_code == 200, response.text
    return conversation, response.json()["card"]


def _website(env: dict[str, Any]) -> Any:
    rows = query(env["dsn"], "SELECT * FROM connectors WHERE type = 'website'")
    assert len(rows) == 1
    return rows[0]


def _config(row: Any) -> dict[str, Any]:
    config = row["config"]
    return dict(json.loads(config) if isinstance(config, str) else config)


def test_add_website_command_opens_the_mode_step(admin: TestClient) -> None:
    conversation = admin.post("/api/conversations", json={}).json()["id"]
    result = _intent(admin, conversation, "add website example.com/docs")

    assert result["intent"] == "add_website"
    assert result["card"]["status"] == "choose_website_mode"
    assert result["card"]["website_url"] == "https://example.com/docs"


def test_website_link_card_from_add_sources(admin: TestClient) -> None:
    conversation = admin.post("/api/conversations", json={}).json()["id"]
    card = _intent(admin, conversation, "add sources")["card"]
    assert card["status"] == "file_required"

    bad = admin.post(
        f"/api/conversations/{conversation}/source-import/{card['action_id']}/website",
        json={"url": "not a web address"},
    )
    assert bad.status_code == 400
    card = _step(admin, conversation, card["action_id"], "website", {"url": "example.com"})
    assert card["status"] == "choose_website_mode"
    assert card["website_url"] == "https://example.com/"


def test_live_website_is_a_source_row_with_settings_only(
    admin: TestClient, env: dict[str, Any]
) -> None:
    _, card = _add_website(admin, "https://example.com", "live")

    assert card["status"] == "complete"
    row = _website(env)
    assert _config(row)["mode"] == "live"
    assert _config(row)["start_urls"] == ["https://example.com/"]
    assert list(row["default_access"]) == ["everyone"]
    assert row["schedule"] is None
    assert card["result"]["source_id"] == str(row["id"])
    assert not query(env["dsn"], "SELECT 1 FROM jobs WHERE kind = 'sync_connector'")
    assert not query(env["dsn"], "SELECT 1 FROM documents WHERE connector_id = $1", row["id"])


def test_indexed_website_syncs_now_and_daily(admin: TestClient, env: dict[str, Any]) -> None:
    _add_website(admin, "https://example.com", "indexed")

    row = _website(env)
    assert _config(row)["mode"] == "indexed"
    assert row["schedule"] == "0 3 * * *"
    assert query(env["dsn"], "SELECT 1 FROM schedules WHERE name = $1", f"sync:{row['id']}")
    assert query(env["dsn"], "SELECT 1 FROM jobs WHERE kind = 'sync_connector'")


def test_website_listed_once_with_its_mode(admin: TestClient, env: dict[str, Any]) -> None:
    conversation, _ = _add_website(admin, "https://example.com", "live")
    card = _intent(admin, conversation, "show all sources")["card"]

    websites = [item for item in card["source_items"] if item["kind"] == "website"]
    assert len(websites) == 1
    assert websites[0]["mode"] == "live"
    assert websites[0]["id"] == str(_website(env)["id"])


def test_delete_website_from_chat(admin: TestClient, env: dict[str, Any]) -> None:
    conversation, _ = _add_website(admin, "https://example.com", "live")
    website_id = str(_website(env)["id"])
    card = _intent(admin, conversation, "delete sources")["card"]

    card = _step(
        admin, conversation, card["action_id"], "delete/select", {"source_ids": [website_id]}
    )
    assert card["status"] == "review_delete"
    card = _step(admin, conversation, card["action_id"], "delete/confirm", {"confirmed": True})

    assert card["status"] == "complete"
    assert card["management_result"]["websites"] == 1
    assert not query(env["dsn"], "SELECT 1 FROM connectors WHERE type = 'website'")


def test_website_cannot_be_archived_or_reshared_from_chat(
    admin: TestClient, env: dict[str, Any]
) -> None:
    conversation, _ = _add_website(admin, "https://example.com", "live")
    website_id = _website(env)["id"]
    card = _intent(admin, conversation, "delete sources")["card"]
    response = admin.post(
        f"/api/conversations/{conversation}/source-import/{card['action_id']}/delete/select",
        json={"source_ids": [str(website_id)], "source_modes": {str(website_id): "archive"}},
    )
    assert response.status_code == 400


def test_update_website_switches_live_to_indexed(admin: TestClient, env: dict[str, Any]) -> None:
    conversation, _ = _add_website(admin, "https://example.com", "live")
    website_id = str(_website(env)["id"])
    card = _intent(admin, conversation, "update source")["card"]
    action = card["action_id"]

    card = _step(admin, conversation, action, "update/select", {"source_id": website_id})
    assert card["status"] == "update_website"
    assert card["website_url"] == "https://example.com/"
    assert card["website_mode"] == "live"
    card = _step(
        admin,
        conversation,
        action,
        "website/update",
        {"url": "https://example.com/help", "mode": "indexed"},
    )
    assert card["status"] == "review_website_update"
    card = _step(admin, conversation, action, "website/update/confirm", {"confirmed": True})

    assert card["status"] == "complete"
    row = _website(env)
    assert _config(row)["mode"] == "indexed"
    assert _config(row)["start_urls"] == ["https://example.com/help"]
    assert row["schedule"] == "0 3 * * *"
    assert query(env["dsn"], "SELECT 1 FROM jobs WHERE kind = 'sync_connector'")


def test_non_admin_cannot_add_a_website(env: dict[str, Any]) -> None:
    user = sign_in(env["client"], "user@example.com")
    conversation = user.post("/api/conversations", json={}).json()["id"]
    result = _intent(user, conversation, "add website https://example.com")

    assert result["refusal"]
    assert result["card"] is None
    assert not query(env["dsn"], "SELECT 1 FROM connectors WHERE type = 'website'")
