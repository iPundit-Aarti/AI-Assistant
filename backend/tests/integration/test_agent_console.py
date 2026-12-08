"""The agent console API end to end (task 10.3, DESIGN §15.3): real Postgres and the real
app with the fake model (fixtures from test_admin_api). The Check itself runs in two
browsers (frontend/app/e2e/handover.e2e.ts); this checks the same flow and the rules
behind it through the API: the person asks for a person → an agent picks it (first click
wins) and replies → the person sees the agent's name and reply, live too → the agent
returns it → the assistant answers the next question."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lumen.access.principals import forget
from lumen.auth.passwords import hash_password
from lumen.ids import uuid7

from .test_admin_api import PASSWORD, env, query, sign_in  # noqa: F401 (fixture)
from .test_conversations_api import add_model, new_conversation, send
from .test_handover import handover_events, names, state_of
from .test_live import connect, second_process, subscribe
from .test_widget_session import as_widget, host_token, make_widget, signed_out, start

USER = "user@example.com"
AGENT = "admin@example.com"  # made an agent below
SECOND_AGENT = "agent2@example.com"
REPLY = "Thanks for waiting, I can help with that."
MODEL_TEXT = "You get 20 days of leave."


@pytest.fixture
def user(env: dict[str, Any]) -> TestClient:
    """A signed-in person; the admin account is an agent called Alex Agent, and a second
    agent is Available (task 10.4: with nobody available, a person can only leave a
    message)."""
    forget()
    add_model(env["dsn"], reply=MODEL_TEXT)
    query(
        env["dsn"],
        "UPDATE users SET is_agent = true, display_name = 'Alex Agent' WHERE email = $1",
        AGENT,
    )
    query(
        env["dsn"],
        "INSERT INTO users (id, email, password_hash, is_agent, agent_status, display_name) "
        "VALUES ($1, $2, $3, true, 'available', 'Sam Second')",
        uuid7(),
        SECOND_AGENT,
        hash_password(PASSWORD),
    )
    return sign_in(env["client"], USER)


def waiting(client: TestClient) -> str:
    """A new conversation of the signed-in person, waiting for a person."""
    conversation_id = new_conversation(client)
    send(client, conversation_id, "How many days of leave do I get?")
    response = client.post(f"/api/conversations/{conversation_id}/handover")
    assert response.status_code == 200, response.text
    return conversation_id


def error_code(response: Any) -> str:
    return str(response.json()["code"])


# --- The Check's flow through the API ----------------------------------------------------------


def test_check_flow_ask_pick_reply_see_name_return_assistant_answers(
    user: TestClient, env: dict[str, Any]
) -> None:
    conversation_id = waiting(user)
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        queue = agent.get("/api/agent/queue").json()
        assert [item["conversation_id"] for item in queue["waiting"]] == [conversation_id]
        assert queue["waiting"][0]["reason"] == "user_request"
        assert queue["waiting"][0]["person"] == USER
        assert queue["mine"] == []

        # The agent sees the transcript before picking it, then picks it.
        seen = agent.get(f"/api/agent/conversations/{conversation_id}").json()
        assert [m["role"] for m in seen["messages"]] == ["user", "assistant"]
        assert seen["mine"] is False
        accepted = agent.post(f"/api/agent/conversations/{conversation_id}/accept")
        assert accepted.status_code == 200, accepted.text
        assert accepted.json() == {"state": "with_agent"}

        # The person follows the conversation live while the agent replies.
        with connect(user) as ws:
            assert subscribe(ws, conversation_id)["type"] == "subscribed"
            replied = agent.post(
                f"/api/agent/conversations/{conversation_id}/reply", json={"text": REPLY}
            )
            assert replied.status_code == 200, replied.text
            event = ws.receive_json()
        assert event["type"] == "message.new"
        assert event["message"]["role"] == "agent"
        assert event["message"]["text"] == REPLY
        assert event["message"]["author_name"] == "Alex Agent"

        # The person's own view shows the agent's name and reply.
        detail = user.get(f"/api/conversations/{conversation_id}").json()
        assert detail["state"] == "with_agent"
        assert detail["agent_name"] == "Alex Agent"
        assert detail["messages"][-1]["role"] == "agent"
        assert detail["messages"][-1]["author_name"] == "Alex Agent"
        assert detail["messages"][-1]["text"] == REPLY

        # While the agent handles it, the person's message goes to the agent, not the model.
        forwarded = send(user, conversation_id, "Great, and for part-time staff?")
        assert names(forwarded) == ["forwarded"]

        returned = agent.post(f"/api/agent/conversations/{conversation_id}/return")
        assert returned.status_code == 200, returned.text
        assert returned.json() == {"state": "bot"}

    # The assistant answers the next question again.
    answer = send(user, conversation_id, "And how do I book it?")
    assert names(answer)[-1] == "done"
    assert answer[-1][1]["text"] == MODEL_TEXT
    assert state_of(env, conversation_id) == "bot"
    assert handover_events(env, conversation_id) == [
        ("requested", "user_request"),
        ("accepted", None),
        ("message", None),
        ("returned_to_bot", None),
    ]


def test_the_owner_hears_the_state_change_with_the_agents_name(
    user: TestClient, env: dict[str, Any]
) -> None:
    conversation_id = waiting(user)
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        with connect(user) as ws:
            subscribe(ws, conversation_id)
            agent.post(f"/api/agent/conversations/{conversation_id}/accept")
            event = ws.receive_json()
    assert event == {
        "type": "conversation.state",
        "conversation_id": conversation_id,
        "state": "with_agent",
        "agent_name": "Alex Agent",
    }


# --- Picking: first click wins -----------------------------------------------------------------


def test_the_first_agent_to_pick_wins(user: TestClient, env: dict[str, Any]) -> None:
    conversation_id = waiting(user)
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        assert agent.post(f"/api/agent/conversations/{conversation_id}/accept").status_code == 200
        sign_in(agent, SECOND_AGENT)
        late = agent.post(f"/api/agent/conversations/{conversation_id}/accept")
        assert late.status_code == 409
        assert error_code(late) == "already_taken"
        # Once it is someone else's, the second agent no longer sees it.
        assert agent.get(f"/api/agent/conversations/{conversation_id}").status_code == 404
        assert agent.get("/api/agent/queue").json()["waiting"] == []
    owner = query(
        env["dsn"],
        "SELECT u.email FROM conversations c JOIN users u ON u.id = c.agent_id WHERE c.id = $1",
        uuid.UUID(conversation_id),
    )
    assert owner[0]["email"] == AGENT


def test_the_queue_is_oldest_first_with_the_wait_and_the_reason(
    user: TestClient, env: dict[str, Any]
) -> None:
    first = waiting(user)
    second = waiting(user)
    query(
        env["dsn"],
        "UPDATE handover_events SET created_at = now() - interval '5 minutes' "
        "WHERE conversation_id = $1",
        uuid.UUID(first),
    )
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        queue = agent.get("/api/agent/queue").json()
    assert [item["conversation_id"] for item in queue["waiting"]] == [first, second]
    assert queue["waiting"][0]["waited_seconds"] >= 299
    assert queue["waiting"][1]["waited_seconds"] < 60
    assert queue["wait_alert_seconds"] == 120


# --- Who may use the console and see what ------------------------------------------------------


def test_only_agents_use_the_console(user: TestClient, env: dict[str, Any]) -> None:
    conversation_id = waiting(user)
    for response in (
        user.get("/api/agent/queue"),
        user.put("/api/agent/status", json={"status": "available"}),
        user.get(f"/api/agent/conversations/{conversation_id}"),
        user.post(f"/api/agent/conversations/{conversation_id}/accept"),
    ):
        assert response.status_code == 403
        assert error_code(response) == "agents_only"
    assert state_of(env, conversation_id) == "waiting_for_agent"


def test_an_agent_sees_only_waiting_or_own_conversations(
    user: TestClient, env: dict[str, Any]
) -> None:
    with_bot = new_conversation(user)
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        for path in ("", "/accept", "/close"):
            response = (
                agent.get(f"/api/agent/conversations/{with_bot}")
                if not path
                else agent.post(f"/api/agent/conversations/{with_bot}{path}")
            )
            assert response.status_code == 404, path
        assert (
            agent.put(f"/api/agent/conversations/{with_bot}/notes", json={"notes": "x"}).status_code
            == 404
        )
    assert state_of(env, with_bot) == "bot"


def test_only_the_agent_handling_it_replies_and_returns_it(
    user: TestClient, env: dict[str, Any]
) -> None:
    conversation_id = waiting(user)
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        early = agent.post(f"/api/agent/conversations/{conversation_id}/reply", json={"text": "Hi"})
        assert early.status_code == 409
        assert error_code(early) == "not_your_conversation"
        assert agent.post(f"/api/agent/conversations/{conversation_id}/return").status_code == 409
        blank = agent.post(f"/api/agent/conversations/{conversation_id}/reply", json={"text": " "})
        assert blank.status_code == 422
    roles = query(
        env["dsn"],
        "SELECT role FROM messages WHERE conversation_id = $1",
        uuid.UUID(conversation_id),
    )
    assert "agent" not in [row["role"] for row in roles]


def test_a_widget_session_never_reaches_the_console(user: TestClient, env: dict[str, Any]) -> None:
    made = make_widget(sign_in(env["client"], AGENT))
    client = signed_out(env["client"])
    response = start(client, made, host_token(made, sub=AGENT))
    assert response.status_code == 201, response.text
    refused = client.get("/api/agent/queue", headers=as_widget(response.json()["token"]))
    assert refused.status_code == 403


# --- Status, notes, summary, Suggest reply, close ----------------------------------------------


def test_available_or_away(user: TestClient, env: dict[str, Any]) -> None:
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        assert agent.get("/api/agent/queue").json()["status"] == "away"
        assert agent.put("/api/agent/status", json={"status": "available"}).json() == {
            "status": "available"
        }
        assert agent.get("/api/agent/queue").json()["status"] == "available"
        assert agent.put("/api/agent/status", json={"status": "busy"}).status_code == 422
        assert agent.get("/api/me").json()["user"]["is_agent"] is True
    assert user.get("/api/me").json()["user"]["is_agent"] is False


def test_notes_are_shared_and_stored_encrypted(user: TestClient, env: dict[str, Any]) -> None:
    conversation_id = waiting(user)
    note = "Customer number 4711, call back after lunch"
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        agent.post(f"/api/agent/conversations/{conversation_id}/accept")
        saved = agent.put(f"/api/agent/conversations/{conversation_id}/notes", json={"notes": note})
        assert saved.status_code == 200, saved.text
        assert agent.get(f"/api/agent/conversations/{conversation_id}").json()["notes"] == note
    raw = query(
        env["dsn"],
        "SELECT agent_notes_enc FROM conversations WHERE id = $1",
        uuid.UUID(conversation_id),
    )[0]["agent_notes_enc"]
    assert b"4711" not in bytes(raw)
    # The person never sees the notes.
    assert "notes" not in user.get(f"/api/conversations/{conversation_id}").json()


def test_suggest_reply_only_drafts_and_summary_reads_the_transcript(
    user: TestClient, env: dict[str, Any]
) -> None:
    conversation_id = waiting(user)
    before = len(
        query(
            env["dsn"],
            "SELECT id FROM messages WHERE conversation_id = $1",
            uuid.UUID(conversation_id),
        )
    )
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        agent.post(f"/api/agent/conversations/{conversation_id}/accept")
        draft = agent.post(f"/api/agent/conversations/{conversation_id}/suggest")
        assert draft.status_code == 200, draft.text
        assert draft.json()["text"] == MODEL_TEXT
        summary = agent.post(f"/api/agent/conversations/{conversation_id}/summary")
        assert summary.status_code == 200, summary.text
        assert summary.json()["text"] == MODEL_TEXT
    after = query(
        env["dsn"],
        "SELECT id FROM messages WHERE conversation_id = $1",
        uuid.UUID(conversation_id),
    )
    assert len(after) == before  # nothing was sent to the person


def test_sources_used_are_listed_once(user: TestClient, env: dict[str, Any]) -> None:
    conversation_id = waiting(user)
    citation = {
        "n": 1,
        "chunk_id": str(uuid.uuid4()),
        "document_id": "d1",
        "title": "Leave policy",
        "url": "https://intranet/leave",
    }
    query(
        env["dsn"],
        "UPDATE messages SET citations = $2::jsonb WHERE conversation_id = $1 "
        "AND role = 'assistant'",
        uuid.UUID(conversation_id),
        json.dumps([citation, citation]),
    )
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        seen = agent.get(f"/api/agent/conversations/{conversation_id}").json()
    assert seen["sources"] == [
        {"document_id": "d1", "title": "Leave policy", "url": "https://intranet/leave"}
    ]


def test_closing_a_waiting_or_own_conversation(user: TestClient, env: dict[str, Any]) -> None:
    waiting_one = waiting(user)
    own = waiting(user)
    with second_process(env) as agent:
        sign_in(agent, AGENT)
        assert agent.post(f"/api/agent/conversations/{waiting_one}/close").json() == {
            "state": "closed"
        }
        agent.post(f"/api/agent/conversations/{own}/accept")
        assert agent.post(f"/api/agent/conversations/{own}/close").json() == {"state": "closed"}
        # Closed is final: it is no longer the agent's, nor in the queue.
        queue = agent.get("/api/agent/queue").json()
        assert queue["waiting"] == [] and queue["mine"] == []
    assert state_of(env, waiting_one) == "closed"
    assert state_of(env, own) == "closed"
