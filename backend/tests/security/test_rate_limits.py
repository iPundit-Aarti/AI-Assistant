"""Task 11.2 Check (DESIGN §19.1): rate limits on chat and live updates, counted per
person (behind the company portal's bridge every employee comes from one address). The
sign-in limit has its own tests (tests/unit/test_auth_units.py, tests/integration/test_auth.py).

The API tests use real Postgres and the fake model (fixtures from the integration tests)."""

# The fixtures are imported and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from lumen.app import create_app
from lumen.auth.limits import RateLimit, take
from lumen.config import Settings

from ..integration.test_admin_api import env, sign_in  # noqa: F401 (fixture)
from ..integration.test_conversations_api import new_conversation, poll, user  # noqa: F401
from ..integration.test_live import BASE_URL, connect

TRY_AGAIN_LATER = 1013  # WebSocket close code


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def someone_else(client: TestClient) -> TestClient:
    """Sign in a second person from the same address (like every employee behind the
    portal's bridge). The new client shares `client`'s event loop: the app's database pools
    belong to that loop, and a client without one would run each request on a new loop."""
    other = TestClient(client.app, base_url=BASE_URL)
    other.portal = client.portal
    return sign_in(other, "admin@example.com")


# --- The counter ------------------------------------------------------------------------------


def test_a_limit_allows_its_number_then_says_how_long_to_wait() -> None:
    clock = Clock()
    minute = RateLimit(3, 60, clock)
    assert [take([minute], "a") for _ in range(3)] == [0, 0, 0]
    assert take([minute], "a") == 60
    assert take([minute], "b") == 0  # each person has their own count
    clock.now = 59.5
    assert take([minute], "a") == 1
    clock.now = 60
    assert take([minute], "a") == 0


def test_the_app_uses_the_limits_from_the_settings(lumen_home: Path) -> None:
    app = create_app(Settings(), start_worker=False)
    assert [(limit.limit, limit.window_seconds) for limit in app.state.chat_limits] == [
        (10, 60),
        (100, 3600),
    ]
    assert app.state.live_sockets_per_person == 10
    assert app.state.live_requests_per_minute == 120


def test_zero_switches_a_limit_off() -> None:
    off = RateLimit(0, 60)
    assert all(take([off], "a") == 0 for _ in range(1000))


def test_a_refused_try_counts_in_no_window() -> None:
    clock = Clock()
    minute, hour = RateLimit(2, 60, clock), RateLimit(3, 3600, clock)
    assert [take([minute, hour], "a") for _ in range(3)] == [0, 0, 60]
    clock.now = 60
    assert take([minute, hour], "a") == 0  # the hour counted 2 tries, not 3
    clock.now = 120
    assert take([minute, hour], "a") == 3600 - 120


# --- Chat -------------------------------------------------------------------------------------


def ask(client: TestClient, conversation_id: str, text: str) -> Any:
    return client.post(
        f"/api/conversations/{conversation_id}/messages", json={"text": text, "wait": False}
    )


def test_asking_too_fast_is_refused_with_how_long_to_wait(user: TestClient) -> None:
    user.app.state.chat_limits = [RateLimit(2, 60)]  # type: ignore[attr-defined]
    conversation_id = new_conversation(user)
    for text in ("How much leave?", "And sick leave?"):
        assert ask(user, conversation_id, text).status_code == 202
        poll(user, conversation_id)
    refused = ask(user, conversation_id, "And holidays?")
    assert refused.status_code == 429
    assert refused.json()["code"] == "too_many_questions"
    assert int(refused.headers["retry-after"]) > 0
    # Asking again and editing count too; reading the conversation (polling) doesn't.
    assert user.post(f"/api/conversations/{conversation_id}/regenerate").status_code == 429
    edited = user.post(
        f"/api/conversations/{conversation_id}/edit", json={"text": "How much annual leave?"}
    )
    assert edited.status_code == 429
    detail = poll(user, conversation_id)
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"] * 2
    assert detail["answering"] is False  # a refused question leaves nothing running


def test_limits_count_per_person_not_per_address(env: dict[str, Any], user: TestClient) -> None:
    user.app.state.chat_limits = [RateLimit(1, 60)]  # type: ignore[attr-defined]
    mine = new_conversation(user)
    assert ask(user, mine, "How much leave?").status_code == 202
    assert ask(user, new_conversation(user), "And sick leave?").status_code == 429
    other = someone_else(user)
    assert ask(other, new_conversation(other), "How much leave?").status_code == 202
    poll(user, mine)


# --- Live updates -----------------------------------------------------------------------------


def ping(ws: Any) -> dict[str, Any]:
    ws.send_json({"type": "ping"})
    reply: dict[str, Any] = ws.receive_json()
    return reply


def test_one_person_may_open_only_so_many_live_sockets(user: TestClient) -> None:
    user.app.state.live_sockets_per_person = 2  # type: ignore[attr-defined]
    other = someone_else(user)
    with connect(user) as one, connect(user) as two:
        assert ping(one) == ping(two) == {"type": "pong"}
        with connect(user) as three:
            with pytest.raises(WebSocketDisconnect) as closed:
                ping(three)
            assert closed.value.code == TRY_AGAIN_LATER
        with connect(other) as theirs:  # counted per person
            assert ping(theirs) == {"type": "pong"}


def test_a_socket_sending_too_fast_is_told_to_slow_down(user: TestClient) -> None:
    user.app.state.live_requests_per_minute = 3  # type: ignore[attr-defined]
    with connect(user) as ws:
        assert [ping(ws) for _ in range(3)] == [{"type": "pong"}] * 3
        assert ping(ws) == {"type": "error", "code": "slow_down"}
