"""Live updates over a WebSocket (task 10.1 Check, DESIGN §15.4):

- with two API processes, a message sent through one reaches a browser on the other in
  under 300 ms (two app instances sharing only the database, so events must pass through
  Postgres `LISTEN/NOTIFY`);

plus: sign-in by session cookie (this site only) or by a widget session sent as the first
request (task 10.3, from the widget's own site only), other sites refused, a person
follows only their own conversations, agents follow waiting or assigned ones and the
queue, the NOTIFY payload holds IDs only, and an ended session closes the socket. Real
Postgres and the real app (fixtures from test_admin_api)."""

# The `env` fixture is imported and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from lumen.api import live as live_api
from lumen.app import create_app
from lumen.handover import events

from .test_admin_api import env, query, sign_in  # noqa: F401 (fixture)
from .test_personal_tools import use_model
from .test_widget_session import SITE, as_widget, host_token, make_widget, signed_out, start

USER, OTHER = "user@example.com", "admin@example.com"
BASE_URL = "http://127.0.0.1:8600"
WS_URL = "ws://127.0.0.1:8600/api/live"
LIMIT_SECONDS = 0.3


def connect(client: TestClient, **headers: str) -> Any:
    """Open /api/live as a browser on this site would: same host as the REST calls, with
    the session cookie. (TestClient's `websocket_connect` would otherwise go to
    `ws://testserver` and leave out cookies set for 127.0.0.1.)"""
    cookie = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
    if cookie:
        headers["cookie"] = cookie
    return client.websocket_connect(WS_URL, headers=headers)


@contextmanager
def second_process(env: dict[str, Any]) -> Iterator[TestClient]:
    """Another API process: a second app with its own pools and hub, same database."""
    app = create_app(env["settings"], start_worker=False)
    with TestClient(app, base_url=BASE_URL) as client:
        yield client


def new_conversation(client: TestClient) -> str:
    response = client.post("/api/conversations", json={})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def send(client: TestClient, conversation_id: str, text: str) -> None:
    response = client.post(f"/api/conversations/{conversation_id}/messages", json={"text": text})
    assert response.status_code == 200, response.text


def subscribe(ws: Any, conversation_id: str) -> dict[str, Any]:
    ws.send_json({"type": "subscribe", "conversation_id": conversation_id})
    return dict(ws.receive_json())


def notify(dsn: str, kind: str, conversation_id: str | None = None) -> None:
    async def go() -> None:
        conn = await asyncpg.connect(dsn)
        try:
            await events.publish(
                conn, kind, uuid.UUID(conversation_id) if conversation_id else None
            )
        finally:
            await conn.close()

    asyncio.run(go())


def refused(client: TestClient, **headers: str) -> int:
    """The close code when opening /api/live is refused. Without a cookie session the
    first request must be `auth` (a widget session, task 10.3); anything else is refused
    at once."""
    with (
        pytest.raises(WebSocketDisconnect) as error,
        connect(client, **headers) as ws,
    ):
        ws.send_json({"type": "ping"})
        ws.receive_json()
    return int(error.value.code)


# --- Check: two processes, under 300 ms ------------------------------------------------------


def test_check_a_message_through_one_process_reaches_a_browser_on_the_other_fast(
    env: dict[str, Any],
) -> None:
    use_model(env["dsn"])
    one = sign_in(env["client"], USER)
    conversation_id = new_conversation(one)
    arrivals: list[tuple[float, dict[str, Any]]] = []
    with second_process(env) as two:
        sign_in(two, USER)
        with connect(two) as ws:
            assert subscribe(ws, conversation_id) == {
                "type": "subscribed",
                "conversation_id": conversation_id,
            }

            def listen() -> None:
                for _ in range(2):  # the question, then the answer
                    event = ws.receive_json()
                    arrivals.append((time.time(), event))

            listener = threading.Thread(target=listen)
            listener.start()
            send(one, conversation_id, "When is the office closed?")
            listener.join(timeout=10)
    assert [event["message"]["role"] for _, event in arrivals] == ["user", "assistant"]
    assert arrivals[0][1]["message"]["text"] == "When is the office closed?"
    saved = {
        str(row["id"]): row["created_at"].timestamp()
        for row in query(
            env["dsn"],
            "SELECT id, created_at FROM messages WHERE conversation_id = $1",
            uuid.UUID(conversation_id),
        )
    }
    for arrived, event in arrivals:
        assert event["type"] == "message.new"
        assert event["conversation_id"] == conversation_id
        delay = arrived - saved[event["message"]["id"]]
        assert delay < LIMIT_SECONDS, f"{event['message']['role']} took {delay:.3f} s"


# --- Signing in --------------------------------------------------------------------------------


def test_nobody_signed_in_is_refused(env: dict[str, Any]) -> None:
    assert refused(env["client"]) == 1008


def test_another_site_is_refused_and_the_same_site_is_not(env: dict[str, Any]) -> None:
    client = sign_in(env["client"], USER)
    assert refused(client, origin="https://evil.example") == 1008
    with connect(client, origin=BASE_URL) as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_an_ended_session_closes_the_socket(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live_api, "SESSION_CHECK_SECONDS", 0.1)
    client = sign_in(env["client"], USER)
    with connect(client) as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}
        assert client.post("/api/auth/logout").status_code == 204
        with pytest.raises(WebSocketDisconnect) as error:
            ws.receive_json()
    assert error.value.code == 1008


def test_bad_requests_get_an_error_and_the_socket_stays_open(env: dict[str, Any]) -> None:
    client = sign_in(env["client"], USER)
    with connect(client) as ws:
        ws.send_text("not json")
        assert ws.receive_json()["code"] == "bad_request"
        ws.send_json({"type": "subscribe", "conversation_id": "not-a-uuid"})
        assert ws.receive_json()["code"] == "bad_request"
        ws.send_json({"type": "dance"})
        assert ws.receive_json()["code"] == "bad_request"
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


# --- Who may follow what -----------------------------------------------------------------------


def test_a_person_never_follows_someone_elses_conversation(env: dict[str, Any]) -> None:
    use_model(env["dsn"])
    client = sign_in(env["client"], USER)
    mine = new_conversation(client)
    with second_process(env) as other:
        sign_in(other, OTHER)
        theirs = new_conversation(other)
        with connect(client) as ws:
            assert subscribe(ws, theirs) == {
                "type": "error",
                "code": "not_found",
                "conversation_id": theirs,
            }
            assert subscribe(ws, mine)["type"] == "subscribed"
            send(other, theirs, "Something private about me")
            send(client, mine, "My own question")
            # Events arrive in order, so the first one would be theirs if it leaked.
            first = ws.receive_json()
    assert first["conversation_id"] == mine
    assert first["message"]["text"] == "My own question"


def test_the_queue_is_for_agents_only(env: dict[str, Any]) -> None:
    client = sign_in(env["client"], USER)
    with connect(client) as ws:
        ws.send_json({"type": "subscribe", "queue": True})
        assert ws.receive_json() == {"type": "error", "code": "agents_only"}
    query(env["dsn"], "UPDATE users SET is_agent = true WHERE email = $1", USER)
    with connect(client) as ws:
        ws.send_json({"type": "subscribe", "queue": True})
        assert ws.receive_json() == {"type": "subscribed", "queue": True}
        notify(env["dsn"], events.QUEUE_CHANGED)
        assert ws.receive_json() == {"type": "queue.changed"}


def test_an_agent_follows_only_waiting_or_assigned_conversations(env: dict[str, Any]) -> None:
    use_model(env["dsn"])
    query(env["dsn"], "UPDATE users SET is_agent = true WHERE email = $1", OTHER)
    client = sign_in(env["client"], USER)
    conversation_id = new_conversation(client)
    with second_process(env) as agent:
        sign_in(agent, OTHER)
        with connect(agent) as ws:
            assert subscribe(ws, conversation_id)["code"] == "not_found"  # still with the bot
            query(
                env["dsn"],
                "UPDATE conversations SET state = 'waiting_for_agent' WHERE id = $1",
                uuid.UUID(conversation_id),
            )
            assert subscribe(ws, conversation_id)["type"] == "subscribed"
            notify(env["dsn"], events.CONVERSATION_STATE, conversation_id)
            assert ws.receive_json() == {
                "type": "conversation.state",
                "conversation_id": conversation_id,
                "state": "waiting_for_agent",
            }
            # Back with the bot (not assigned to this agent): nothing more reaches them.
            query(
                env["dsn"],
                "UPDATE conversations SET state = 'bot' WHERE id = $1",
                uuid.UUID(conversation_id),
            )
            send(client, conversation_id, "Are you still there?")
            ws.send_json({"type": "subscribe", "queue": True})
            notify(env["dsn"], events.QUEUE_CHANGED)
            received = [ws.receive_json(), ws.receive_json()]
    assert {"type": "subscribed", "queue": True} in received
    assert {"type": "queue.changed"} in received  # and no message.new before it


def test_the_owner_gets_state_changes(env: dict[str, Any]) -> None:
    client = sign_in(env["client"], USER)
    conversation_id = new_conversation(client)
    with connect(client) as ws:
        subscribe(ws, conversation_id)
        notify(env["dsn"], events.CONVERSATION_STATE, conversation_id)
        assert ws.receive_json() == {
            "type": "conversation.state",
            "conversation_id": conversation_id,
            "state": "bot",
        }


# --- Between processes: IDs only ---------------------------------------------------------------


def test_the_notify_payload_holds_ids_only(env: dict[str, Any]) -> None:
    use_model(env["dsn"])
    client = sign_in(env["client"], USER)
    conversation_id = new_conversation(client)
    payloads: list[str] = []

    async def go() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.add_listener(events.CHANNEL, lambda *args: payloads.append(args[3]))
            await asyncio.to_thread(send, client, conversation_id, "A secret question 4711")
            await asyncio.sleep(0.3)
        finally:
            await conn.close()

    asyncio.run(go())
    assert len(payloads) == 2
    for payload in payloads:
        assert "4711" not in payload
        assert events.parse(payload) is not None
        assert set(events.parse(payload) or {}) <= {"kind", "conversation_id", "message_id"}
    assert events.parse("not json") is None
    assert events.parse('{"kind": "something.else"}') is None


# --- Widget sessions (task 10.3) ---------------------------------------------------------------


def widget_session(env: dict[str, Any]) -> tuple[str, str]:
    """A widget for SITE and a widget session for the user there: (token, conversation)."""
    made = make_widget(sign_in(env["client"], OTHER))
    client = signed_out(env["client"])
    response = start(client, made, host_token(made))
    assert response.status_code == 200, response.text
    token = str(response.json()["token"])
    created = client.post("/api/conversations", json={}, headers=as_widget(token, SITE))
    assert created.status_code == 201, created.text
    return token, str(created.json()["id"])


def test_a_widget_session_signs_in_with_its_first_request(env: dict[str, Any]) -> None:
    token, conversation_id = widget_session(env)
    with env["client"].websocket_connect(WS_URL, headers={"origin": SITE}) as ws:
        ws.send_json({"type": "auth", "token": token})
        assert ws.receive_json() == {"type": "signed_in"}
        assert subscribe(ws, conversation_id) == {
            "type": "subscribed",
            "conversation_id": conversation_id,
        }
        ws.send_json({"type": "subscribe", "queue": True})
        assert ws.receive_json() == {"type": "error", "code": "agents_only"}


def test_a_widget_session_works_only_from_its_own_site(env: dict[str, Any]) -> None:
    token, _ = widget_session(env)
    with (
        pytest.raises(WebSocketDisconnect) as error,
        env["client"].websocket_connect(WS_URL, headers={"origin": "https://evil.example"}) as ws,
    ):
        ws.send_json({"type": "auth", "token": token})
        ws.receive_json()
    assert error.value.code == 1008


def test_a_wrong_token_or_no_auth_in_time_is_refused(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    with (
        pytest.raises(WebSocketDisconnect) as error,
        env["client"].websocket_connect(WS_URL, headers={"origin": SITE}) as ws,
    ):
        ws.send_json({"type": "auth", "token": "not-a-session"})
        ws.receive_json()
    assert error.value.code == 1008
    monkeypatch.setattr(live_api, "AUTH_SECONDS", 0.2)
    with (
        pytest.raises(WebSocketDisconnect) as error,
        env["client"].websocket_connect(WS_URL, headers={"origin": SITE}) as ws,
    ):
        ws.receive_json()
    assert error.value.code == 1008


def test_a_cookie_from_another_site_never_counts(env: dict[str, Any]) -> None:
    """A page on another site can't use the person's Lumen cookie: without a widget
    session the socket is refused."""
    client = sign_in(env["client"], USER)
    assert refused(client, origin="https://intranet.example.com") == 1008
