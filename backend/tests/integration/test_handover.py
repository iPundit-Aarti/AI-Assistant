"""Handover states and triggers end to end (task 10.2, DESIGN §15.1, §15.2): real Postgres
and the real app with the fake model (fixtures from test_admin_api). The Check itself
(one test per trigger, invalid transitions) is in tests/unit/test_handover_units.py; this
checks the same rules through the database, the stream and the API."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import json
import os
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lumen.access.principals import forget
from lumen.ids import uuid7

from .test_admin_api import env, query, sign_in  # noqa: F401 (fixture)
from .test_conversations_api import UNDERSTANDING, add_model, new_conversation, send

NOT_FOUND = "Sorry, I couldn't find that in the documents."  # no sources: low confidence


@pytest.fixture
def user(env: dict[str, Any]) -> TestClient:
    """A signed-in person; no documents, so every answer has low confidence. An agent is
    Available (task 10.4: with nobody available, a person can only leave a message)."""
    forget()
    add_model(env["dsn"], reply=NOT_FOUND)
    query(
        env["dsn"],
        "UPDATE users SET is_agent = true, agent_status = 'available' WHERE email = $1",
        "admin@example.com",
    )
    return sign_in(env["client"], "user@example.com")


def names(stream: list[tuple[str, Any]]) -> list[str]:
    return [name for name, _ in stream]


def state_of(env: dict[str, Any], conversation_id: str) -> str:
    rows = query(
        env["dsn"], "SELECT state FROM conversations WHERE id = $1", uuid.UUID(conversation_id)
    )
    return str(rows[0]["state"])


def handover_events(env: dict[str, Any], conversation_id: str) -> list[tuple[str, str | None]]:
    rows = query(
        env["dsn"],
        "SELECT event, reason FROM handover_events WHERE conversation_id = $1 ORDER BY id",
        uuid.UUID(conversation_id),
    )
    return [(row["event"], row["reason"]) for row in rows]


def answer_ids(client: TestClient, conversation_id: str) -> list[str]:
    detail = client.get(f"/api/conversations/{conversation_id}").json()
    return [m["id"] for m in detail["messages"] if m["role"] == "assistant"]


# --- Asking for a person and cancelling --------------------------------------------------------


def test_asking_for_a_person_and_cancelling(user: TestClient, env: dict[str, Any]) -> None:
    conversation_id = new_conversation(user)
    response = user.post(f"/api/conversations/{conversation_id}/handover")
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "waiting_for_agent"
    assert state_of(env, conversation_id) == "waiting_for_agent"

    # Asking again while waiting is an invalid transition.
    again = user.post(f"/api/conversations/{conversation_id}/handover")
    assert again.status_code == 409
    assert again.json()["code"] == "invalid_transition"

    cancelled = user.post(f"/api/conversations/{conversation_id}/handover/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["state"] == "bot"
    assert user.post(f"/api/conversations/{conversation_id}/handover/cancel").status_code == 409

    assert handover_events(env, conversation_id) == [
        ("requested", "user_request"),
        ("returned_to_bot", None),
    ]
    actions = [
        row["action"]
        for row in query(
            env["dsn"],
            "SELECT action FROM audit_log WHERE target = $1 ORDER BY id",
            f"conversation:{conversation_id}",
        )
    ]
    assert actions == ["handover.requested", "handover.returned_to_bot"]


def test_someone_else_cant_ask_for_a_person_in_my_conversation(
    user: TestClient, env: dict[str, Any]
) -> None:
    conversation_id = new_conversation(user)
    other = sign_in(env["client"], "admin@example.com")  # the same client, signed in again
    assert other.post(f"/api/conversations/{conversation_id}/handover").status_code == 404
    assert other.post(f"/api/conversations/{conversation_id}/handover/cancel").status_code == 404
    assert state_of(env, conversation_id) == "bot"


def test_no_handover_when_it_is_switched_off(
    user: TestClient, env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env["settings"].handover, "enabled", False)
    conversation_id = new_conversation(user)
    response = user.post(f"/api/conversations/{conversation_id}/handover")
    assert response.status_code == 409
    assert response.json()["code"] == "handover_unavailable"
    assert user.get("/api/assistant").json()["handover_enabled"] is False
    # No trigger offers a person either.
    send(user, conversation_id, "Where is the canteen?")
    assert "offer_human" not in names(send(user, conversation_id, "And the car park?"))
    assert handover_events(env, conversation_id) == []


def test_no_handover_in_a_widget_whose_switch_is_off(user: TestClient, env: dict[str, Any]) -> None:
    widget_id = uuid7()
    query(
        env["dsn"],
        "INSERT INTO widgets (id, name, allowed_origins, signing_secret_enc, behaviour) "
        "VALUES ($1, 'Intranet', $2, $3, $4)",
        widget_id,
        ["https://intranet.example.com"],
        os.urandom(16),
        json.dumps({"handover_enabled": False}),
    )
    conversation_id = new_conversation(user)
    query(
        env["dsn"],
        "UPDATE conversations SET widget_id = $2 WHERE id = $1",
        uuid.UUID(conversation_id),
        widget_id,
    )
    response = user.post(f"/api/conversations/{conversation_id}/handover")
    assert response.status_code == 409
    assert response.json()["code"] == "handover_unavailable"


# --- Triggers through the stream -------------------------------------------------------------


def test_two_low_confidence_answers_offer_a_person_once(
    user: TestClient, env: dict[str, Any]
) -> None:
    conversation_id = new_conversation(user)
    first = send(user, conversation_id, "Where is the canteen?")
    assert "offer_human" not in names(first)

    second = send(user, conversation_id, "And the car park?")
    assert names(second)[-3:] == ["offer_human", "citations", "done"]
    assert dict(second)["offer_human"] == {"reason": "low_confidence"}
    assert dict(second)["done"]["low_confidence"] is True
    assert state_of(env, conversation_id) == "bot"  # offered, not switched

    third = send(user, conversation_id, "And the gym?")
    assert "offer_human" not in names(third)  # once per stretch with the assistant
    assert handover_events(env, conversation_id) == [("offered", "low_confidence")]


def test_with_auto_on_a_trigger_asks_for_a_person_straight_away(
    user: TestClient, env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env["settings"].handover, "auto", True)
    conversation_id = new_conversation(user)
    send(user, conversation_id, "Where is the canteen?")
    second = send(user, conversation_id, "And the car park?")
    assert dict(second)["handover"] == {"state": "waiting_for_agent", "reason": "low_confidence"}
    assert "offer_human" not in names(second)
    assert state_of(env, conversation_id) == "waiting_for_agent"
    assert handover_events(env, conversation_id) == [("requested", "low_confidence")]


def test_time_limit_offers_a_person_when_the_conversation_runs_long(
    user: TestClient, env: dict[str, Any]
) -> None:
    conversation_id = new_conversation(user)
    query(
        env["dsn"],
        "UPDATE conversations SET started_at = now() - interval '11 minutes' WHERE id = $1",
        uuid.UUID(conversation_id),
    )
    stream = send(user, conversation_id, "Where is the canteen?")
    assert dict(stream)["offer_human"] == {"reason": "time_limit"}


def test_the_helper_model_seeing_they_want_a_person_offers_one(env: dict[str, Any]) -> None:
    forget()
    add_model(
        env["dsn"],
        reply="I can help with that.",
        json=json.dumps({**UNDERSTANDING, "wants_human": True}),
    )
    client = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(client)
    stream = send(client, conversation_id, "Can I talk to someone real?")
    assert dict(stream)["offer_human"] == {"reason": "user_request"}
    assert state_of(env, conversation_id) == "bot"


def test_the_request_human_tool_asks_for_a_person(env: dict[str, Any]) -> None:
    forget()
    add_model(env["dsn"], reply="Someone from support will join you shortly.")
    query(
        env["dsn"],
        "UPDATE model_profiles SET capabilities = $1",
        json.dumps({"chat": True, "tools": True, "context_window": 32768}),
    )
    # Task 10.4: a person can only be asked for while an agent is Available.
    query(
        env["dsn"],
        "UPDATE users SET is_agent = true, agent_status = 'available' WHERE email = $1",
        "admin@example.com",
    )
    client = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(client)
    stream = send(client, conversation_id, "Please use request_human, I need a person.")
    tools = [data for name, data in stream if name == "tool"]
    assert {"name": "request_human", "state": "done"}.items() <= tools[-1].items()
    assert dict(stream)["handover"] == {"state": "waiting_for_agent", "reason": "user_request"}
    assert state_of(env, conversation_id) == "waiting_for_agent"
    assert handover_events(env, conversation_id) == [("requested", "user_request")]
    # The model's reason text is never stored.
    assert query(env["dsn"], "SELECT note FROM handover_events")[0]["note"] is None


# --- The thumbs-down trigger on feedback -----------------------------------------------------


def test_the_second_thumbs_down_offers_a_person(user: TestClient, env: dict[str, Any]) -> None:
    conversation_id = new_conversation(user)
    send(user, conversation_id, "Where is the canteen?")
    first_id = answer_ids(user, conversation_id)[0]
    first = user.post(f"/api/messages/{first_id}/feedback", json={"value": -1})
    assert first.json() == {"offer_human": None, "state": "bot"}

    # The second answer offers for low confidence; the second thumbs-down then for itself.
    send(user, conversation_id, "And the car park?")
    second_id = answer_ids(user, conversation_id)[1]
    second = user.post(f"/api/messages/{second_id}/feedback", json={"value": -1})
    assert second.status_code == 200, second.text
    assert second.json() == {"offer_human": "thumbs_down", "state": "bot"}
    assert ("offered", "thumbs_down") in handover_events(env, conversation_id)

    # A thumbs-up never offers.
    assert user.post(f"/api/messages/{second_id}/feedback", json={"value": 1}).json() == {
        "offer_human": None,
        "state": "bot",
    }


def test_after_a_person_hands_back_the_counts_start_again(
    user: TestClient, env: dict[str, Any]
) -> None:
    conversation_id = new_conversation(user)
    send(user, conversation_id, "Where is the canteen?")
    send(user, conversation_id, "And the car park?")  # offers for low confidence
    user.post(f"/api/conversations/{conversation_id}/handover")
    user.post(f"/api/conversations/{conversation_id}/handover/cancel")
    # Back with the assistant: one more low answer isn't two in a row in this stretch.
    assert "offer_human" not in names(send(user, conversation_id, "And the gym?"))
    assert dict(send(user, conversation_id, "And the shop?"))["offer_human"] == {
        "reason": "low_confidence"
    }
