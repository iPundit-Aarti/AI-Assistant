from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.integration.test_admin_api import query, sign_in

pytest_plugins = ("tests.integration.test_admin_api",)


def test_admin_explicit_add_command_creates_existing_source_action(
    admin: TestClient,
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    result = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "add sources"},
    )

    assert result.status_code == 200, result.text
    assert result.json()["matched"] is True
    assert result.json()["intent"] == "add"
    assert result.json()["card"]["status"] == "file_required"


def test_non_admin_command_is_refused_without_creating_action(env: dict[str, Any]) -> None:
    user = sign_in(env["client"], "user@example.com")
    conversation = user.post("/api/conversations", json={}).json()
    result = user.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "add source"},
    )

    assert result.status_code == 200, result.text
    assert result.json()["refusal"]
    assert result.json()["card"] is None


def test_question_about_adding_a_source_keeps_normal_chat_routing(
    admin: TestClient,
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    result = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "How do I add a source?"},
    )

    assert result.status_code == 200, result.text
    assert result.json() == {"matched": False, "intent": None, "refusal": None, "card": None}


def test_older_and_all_source_commands_are_deterministic_admin_cards(
    admin: TestClient,
) -> None:
    for text, expected in (
        ("show older files", "older_files"),
        ("archived files", "older_files"),
        ("show all sources", "all_sources"),
        ("list sources", "all_sources"),
        ("show all documents", "all_sources"),
        ("show all files", "all_sources"),
    ):
        conversation = admin.post("/api/conversations", json={}).json()
        response = admin.post(
            f"/api/conversations/{conversation['id']}/source-import/intent",
            json={"text": text},
        )
        assert response.status_code == 200, response.text
        assert response.json()["matched"] is True
        assert response.json()["card"]["status"] == expected


def test_non_admin_cannot_open_source_or_archive_lists(
    env: dict[str, Any],
) -> None:
    user = sign_in(env["client"], "user@example.com")
    conversation = user.post("/api/conversations", json={}).json()
    for text in ("show older files", "show all sources"):
        response = user.post(
            f"/api/conversations/{conversation['id']}/source-import/intent",
            json={"text": text},
        )
        assert response.status_code == 200, response.text
        assert response.json()["refusal"]
        assert response.json()["card"] is None


def test_delete_question_about_personal_request_keeps_normal_chat_routing(
    admin: TestClient,
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    response = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "How do I delete a leave request?"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["matched"] is False


def test_ambiguous_admin_attachment_shows_two_choice_card(
    admin: TestClient, env: dict[str, Any]
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    file_id = uuid.uuid4()
    query(
        env["dsn"],
        "INSERT INTO chat_files (id, conversation_id, user_id, name, mime_type, size_bytes, "
        "file_path) VALUES ($1, $2, $3, 'brief.txt', 'text/plain', 10, 'unused')",
        file_id,
        uuid.UUID(conversation["id"]),
        env["users"]["admin@example.com"],
    )

    result = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "process this file", "file_ids": [str(file_id)]},
    )

    assert result.status_code == 200, result.text
    body = result.json()
    assert body["matched"] is True
    assert body["card"]["attachment_choice"] is True
    assert body["card"]["filename"] == "brief.txt"


def test_non_owner_cannot_click_attachment_choice_card(
    admin: TestClient, env: dict[str, Any]
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    file_id = uuid.uuid4()
    query(
        env["dsn"],
        "INSERT INTO chat_files (id, conversation_id, user_id, name, mime_type, size_bytes, "
        "file_path) VALUES ($1, $2, $3, 'brief.txt', 'text/plain', 10, 'unused')",
        file_id,
        uuid.UUID(conversation["id"]),
        env["users"]["admin@example.com"],
    )
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "process this file", "file_ids": [str(file_id)]},
    )
    action_id = started.json()["card"]["action_id"]
    other = sign_in(env["client"], "user@example.com")

    response = other.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/attachment-choice",
        json={"choice": "ask"},
    )

    assert response.status_code == 404


def test_attachment_choice_cannot_be_replayed(admin: TestClient, env: dict[str, Any]) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    file_id = uuid.uuid4()
    query(
        env["dsn"],
        "INSERT INTO chat_files (id, conversation_id, user_id, name, mime_type, size_bytes, "
        "file_path) VALUES ($1, $2, $3, 'brief.txt', 'text/plain', 10, 'unused')",
        file_id,
        uuid.UUID(conversation["id"]),
        env["users"]["admin@example.com"],
    )
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "process this file", "file_ids": [str(file_id)]},
    )
    path = (
        f"/api/conversations/{conversation['id']}/source-import/"
        f"{started.json()['card']['action_id']}/attachment-choice"
    )
    first = admin.post(path, json={"choice": "ask"})
    replay = admin.post(path, json={"choice": "ask"})

    assert first.status_code == 200, first.text
    assert first.json()["choice"] == "ask"
    assert first.json()["text"] == "process this file"
    assert first.json()["attachments"][0]["id"] == str(file_id)
    assert replay.status_code == 409


def test_admin_widget_session_can_add_sources(env: dict[str, Any]) -> None:
    """The company portal and S3DChat chat through a widget session: their conversations
    have channel 'widget', and an admin's source commands work there too."""
    from tests.integration.test_widget_session import (
        as_widget,
        host_token,
        make_widget,
        signed_out,
        start,
    )

    client = env["client"]
    widget = make_widget(sign_in(client, "admin@example.com"))
    signed_out(client)
    session = start(client, widget, host_token(widget, sub="admin@example.com")).json()["token"]
    headers = as_widget(session)
    conversation = client.post("/api/conversations", json={}, headers=headers).json()
    assert conversation["channel"] == "widget"

    result = client.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "add sources"},
        headers=headers,
    )

    assert result.status_code == 200, result.text
    assert result.json()["matched"] is True
    assert result.json()["card"]["status"] == "file_required"


def test_widget_source_commands_stay_limited_to_own_conversations(env: dict[str, Any]) -> None:
    """Accepting 'widget' conversations doesn't open other people's conversations."""
    from tests.integration.test_widget_session import (
        as_widget,
        host_token,
        make_widget,
        signed_out,
        start,
    )

    client = env["client"]
    widget = make_widget(sign_in(client, "admin@example.com"))
    signed_out(client)
    other = start(client, widget, host_token(widget, sub="user@example.com")).json()["token"]
    theirs = client.post("/api/conversations", json={}, headers=as_widget(other)).json()
    session = start(client, widget, host_token(widget, sub="admin@example.com")).json()["token"]

    result = client.post(
        f"/api/conversations/{theirs['id']}/source-import/intent",
        json={"text": "add sources"},
        headers=as_widget(session),
    )

    assert result.status_code == 404, result.text
