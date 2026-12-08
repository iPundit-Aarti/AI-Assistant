"""The user side of handover and out-of-hours (task 10.4, DESIGN §15.2, §15.3, §17.2):
business hours, nobody available, the "leave a message" form and its email to the support
address, the waiting information, and the portal's Handover page (settings and agents).

The Check: outside business hours the person gets the form, and the support address
receives the email from a test SMTP server listening on this machine."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import socketserver
import threading
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from lumen.access.principals import forget

from .test_admin_api import env, query, sign_in  # noqa: F401 (fixture)
from .test_conversations_api import new_conversation

SUPPORT = "support@example.com"
CLOSED = {"timezone": "UTC", "days": {}}  # business hours with no open day: always closed


# --- A test SMTP server -------------------------------------------------------------------------


@dataclass
class Received:
    sender: str
    recipients: list[str]
    message: EmailMessage


@dataclass
class SmtpServer:
    port: int
    received: list[Received] = field(default_factory=list)


class _SmtpHandler(socketserver.StreamRequestHandler):
    """Just enough SMTP for smtplib: EHLO, MAIL, RCPT, DATA, RSET, NOOP, QUIT."""

    def _reply(self, text: str) -> None:
        self.wfile.write(f"{text}\r\n".encode())

    def handle(self) -> None:
        received: list[Received] = self.server.received  # type: ignore[attr-defined]
        self._reply("220 test ESMTP")
        sender, recipients, lines, in_data = "", [], [], False
        while line := self.rfile.readline():
            if in_data:
                if line == b".\r\n":
                    message = message_from_bytes(b"".join(lines), policy=policy.default)
                    received.append(Received(sender, recipients, cast(EmailMessage, message)))
                    sender, recipients, lines, in_data = "", [], [], False
                    self._reply("250 queued")
                else:
                    lines.append(line[1:] if line.startswith(b"..") else line)
                continue
            command = line.decode().strip()
            verb = command[:4].upper()
            if verb == "EHLO":
                self._reply("250-test")
                self._reply("250 8BITMIME")
            elif verb == "HELO" or verb in ("RSET", "NOOP"):
                self._reply("250 ok")
            elif verb == "MAIL":
                sender = command.split(":", 1)[1].strip().strip("<>").split(">")[0]
                self._reply("250 ok")
            elif verb == "RCPT":
                recipients.append(command.split(":", 1)[1].strip().strip("<>").split(">")[0])
                self._reply("250 ok")
            elif verb == "DATA":
                in_data = True
                self._reply("354 end with .")
            elif verb == "QUIT":
                self._reply("221 bye")
                return
            else:
                self._reply("502 not here")


@pytest.fixture
def smtp() -> Iterator[SmtpServer]:
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _SmtpHandler)
    server.daemon_threads = True
    state = SmtpServer(port=server.server_address[1])
    server.received = state.received  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield state
    server.shutdown()
    server.server_close()


# --- Helpers -------------------------------------------------------------------------------------


@pytest.fixture
def admin(env: dict[str, Any]) -> TestClient:
    forget()
    return sign_in(env["client"], "admin@example.com")


def set_email(admin: TestClient, port: int) -> None:
    saved = admin.put(
        "/api/admin/settings/email",
        json={
            "enabled": True,
            "host": "127.0.0.1",
            "port": port,
            "security": "none",
            "from_address": "lumen@example.com",
        },
    )
    assert saved.status_code == 200, saved.text


def set_handover(admin: TestClient, **changes: Any) -> dict[str, Any]:
    current = admin.get("/api/admin/handover")
    assert current.status_code == 200, current.text
    body = {**current.json()["settings"], **changes}
    saved = admin.put("/api/admin/handover", json=body)
    assert saved.status_code == 200, saved.text
    return cast(dict[str, Any], saved.json())


def make_available_agent(env: dict[str, Any], email: str = "admin@example.com") -> None:
    query(
        env["dsn"],
        "UPDATE users SET is_agent = true, agent_status = 'available', "
        "display_name = 'Alex Agent' WHERE email = $1",
        email,
    )


def state_of(env: dict[str, Any], conversation_id: str) -> str:
    rows = query(
        env["dsn"], "SELECT state FROM conversations WHERE id = $1", uuid.UUID(conversation_id)
    )
    return str(rows[0]["state"])


def events(env: dict[str, Any], conversation_id: str) -> list[str]:
    rows = query(
        env["dsn"],
        "SELECT event FROM handover_events WHERE conversation_id = $1 ORDER BY id",
        uuid.UUID(conversation_id),
    )
    return [row["event"] for row in rows]


def leave(client: TestClient, conversation_id: str, text: str = "My laptop won't start."):  # type: ignore[no-untyped-def]
    return client.post(
        f"/api/conversations/{conversation_id}/handover/message",
        json={"email": "user@example.com", "message": text},
    )


# --- The Check ----------------------------------------------------------------------------------


def test_check_outside_business_hours_the_form_is_offered_and_support_gets_the_email(
    admin: TestClient, env: dict[str, Any], smtp: SmtpServer
) -> None:
    set_email(admin, smtp.port)
    set_handover(admin, hours=CLOSED, support_email=SUPPORT)
    make_available_agent(env)  # an agent is available, but it is outside business hours

    user = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(user)
    asked = user.post(f"/api/conversations/{conversation_id}/handover")
    assert asked.status_code == 200, asked.text
    body = asked.json()
    # Nobody joins: the person stays with the assistant and gets the form.
    assert body["state"] == "bot"
    assert body["nobody_available"] == "outside_hours"
    assert body["info"]["can_leave_message"] is True
    assert body["info"]["contact_email"] == "user@example.com"
    assert state_of(env, conversation_id) == "bot"
    assert "requested" not in events(env, conversation_id)

    sent = leave(user, conversation_id, "My laptop won't start.\nIt shows a blue screen.")
    assert sent.status_code == 200, sent.text
    assert sent.json()["state"] == "bot"

    assert len(smtp.received) == 1
    mail = smtp.received[0]
    assert mail.recipients == [SUPPORT]
    assert mail.message["To"] == SUPPORT
    assert mail.message["From"] == "lumen@example.com"
    assert mail.message["Reply-To"] == "user@example.com"
    assert "user@example.com" in mail.message["Subject"]
    text = mail.message.get_content().replace("\r\n", "\n")  # SMTP sends CRLF line ends
    assert "My laptop won't start.\nIt shows a blue screen." in text
    assert conversation_id in text

    # The audit log records it without the message.
    rows = query(
        env["dsn"],
        "SELECT action, details::text AS details FROM audit_log WHERE target = $1 ORDER BY id",
        f"conversation:{conversation_id}",
    )
    assert [row["action"] for row in rows] == ["handover.nobody_available", "handover.message_left"]
    assert all("laptop" not in row["details"] for row in rows)
    assert all("user@example.com" not in row["details"] for row in rows)


# --- Nobody available, waiting, leaving a message -------------------------------------------


def test_during_business_hours_with_no_agent_available_the_form_is_offered(
    admin: TestClient, env: dict[str, Any]
) -> None:
    user = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(user)
    asked = user.post(f"/api/conversations/{conversation_id}/handover").json()
    assert asked["state"] == "bot"
    assert asked["nobody_available"] == "no_agent"
    # No support address and no email set up: no form, only the plain message.
    assert asked["info"]["can_leave_message"] is False
    refused = leave(user, conversation_id)
    assert refused.status_code == 409
    assert refused.json()["code"] == "leave_message_unavailable"


def test_with_an_available_agent_the_person_waits_and_sees_the_usual_wait(
    admin: TestClient, env: dict[str, Any]
) -> None:
    make_available_agent(env)
    user = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(user)
    asked = user.post(f"/api/conversations/{conversation_id}/handover").json()
    assert asked["state"] == "waiting_for_agent"
    assert asked["nobody_available"] is None
    assert asked["info"]["waiting_since"] is not None
    assert asked["info"]["usual_wait_minutes"] is None  # no earlier handovers yet
    assert asked["info"]["wait_alert_seconds"] == 120

    # An earlier conversation waited 3 minutes for an agent.
    earlier = new_conversation(user)
    query(
        env["dsn"],
        "INSERT INTO handover_events (conversation_id, event, reason, created_at) VALUES "
        "($1, 'requested', 'user_request', now() - $2::interval), "
        "($1, 'accepted', NULL, now() - $3::interval)",
        uuid.UUID(earlier),
        timedelta(minutes=10),
        timedelta(minutes=7),
    )
    detail = user.get(f"/api/conversations/{conversation_id}").json()
    assert detail["state"] == "waiting_for_agent"
    assert detail["handover"]["usual_wait_minutes"] == 3
    assert detail["handover"]["waiting_since"] == asked["info"]["waiting_since"]

    # Cancelling (§15.1): back to the assistant, no longer waiting.
    cancelled = user.post(f"/api/conversations/{conversation_id}/handover/cancel").json()
    assert cancelled["state"] == "bot"
    assert cancelled["info"]["waiting_since"] is None


def test_leaving_a_message_while_waiting_goes_back_to_the_assistant(
    admin: TestClient, env: dict[str, Any], smtp: SmtpServer
) -> None:
    set_email(admin, smtp.port)
    set_handover(admin, support_email=SUPPORT)
    make_available_agent(env)
    user = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(user)
    assert user.post(f"/api/conversations/{conversation_id}/handover").json()["state"] == (
        "waiting_for_agent"
    )
    sent = leave(user, conversation_id)
    assert sent.status_code == 200, sent.text
    assert sent.json()["state"] == "bot"
    assert state_of(env, conversation_id) == "bot"
    assert events(env, conversation_id) == ["requested", "no_agent"]
    assert len(smtp.received) == 1


def test_a_message_that_cant_be_sent_leaves_the_conversation_as_it_was(
    admin: TestClient, env: dict[str, Any], smtp: SmtpServer
) -> None:
    set_email(admin, smtp.port + 1 if smtp.port < 65535 else smtp.port - 1)  # nobody there
    set_handover(admin, support_email=SUPPORT)
    make_available_agent(env)
    user = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(user)
    user.post(f"/api/conversations/{conversation_id}/handover")
    failed = leave(user, conversation_id)
    assert failed.status_code == 502
    assert failed.json()["code"] == "message_not_sent"
    assert state_of(env, conversation_id) == "waiting_for_agent"


def test_no_message_while_a_person_is_answering_and_not_too_many(
    admin: TestClient, env: dict[str, Any], smtp: SmtpServer
) -> None:
    set_email(admin, smtp.port)
    set_handover(admin, hours=CLOSED, support_email=SUPPORT)
    user = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(user)

    assert leave(user, conversation_id).status_code == 200
    assert leave(user, conversation_id).status_code == 200
    assert leave(user, conversation_id).status_code == 200
    too_many = leave(user, conversation_id)
    assert too_many.status_code == 429
    assert too_many.json()["code"] == "too_many_messages"
    assert len(smtp.received) == 3

    with_agent = new_conversation(user)
    query(
        env["dsn"],
        "UPDATE conversations SET state = 'with_agent', agent_id = $2 WHERE id = $1",
        uuid.UUID(with_agent),
        env["users"]["admin@example.com"],
    )
    assert leave(user, with_agent).status_code == 409


@pytest.mark.parametrize(
    "body",
    [
        {"email": "not an address", "message": "Hello"},
        {"email": "user@example.com", "message": ""},
        {"email": "user@example.com", "message": "x" * 4001},
        {"email": "user@example.com\nBcc: x@example.com", "message": "Hello"},
    ],
)
def test_the_form_is_checked(admin: TestClient, env: dict[str, Any], body: dict[str, str]) -> None:
    user = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(user)
    sent = user.post(f"/api/conversations/{conversation_id}/handover/message", json=body)
    assert sent.status_code == 422


def test_someone_else_cant_leave_a_message_in_my_conversation(
    admin: TestClient, env: dict[str, Any]
) -> None:
    user = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(user)
    other = sign_in(env["client"], "admin@example.com")
    assert leave(other, conversation_id).status_code == 404


# --- The portal's Handover page -----------------------------------------------------------------


def test_handover_settings_are_saved_audited_and_used(
    admin: TestClient, env: dict[str, Any]
) -> None:
    page = admin.get("/api/admin/handover").json()
    assert page["settings"]["enabled"] is True
    assert page["settings"]["hours"] is None
    assert page["settings"]["support_email"] == ""
    assert page["email_ready"] is False
    assert page["open_now"] is True

    saved = set_handover(
        admin,
        hours={"timezone": "Asia/Kolkata", "days": {"mon": "09:30-18:30"}},
        support_email=SUPPORT,
        wait_alert_seconds=90,
    )
    assert saved["settings"]["hours"]["days"] == {"mon": "09:30-18:30"}
    assert saved["settings"]["wait_alert_seconds"] == 90
    rows = query(
        env["dsn"],
        "SELECT details::text AS details FROM audit_log "
        "WHERE action = 'settings.handover' ORDER BY id DESC LIMIT 1",
    )
    assert "support_email" in rows[0]["details"]
    assert SUPPORT not in rows[0]["details"]  # field names only, never values

    # The saved switch is used straight away: no "Talk to a person" anywhere.
    set_handover(admin, enabled=False)
    user = sign_in(env["client"], "user@example.com")
    assert user.get("/api/assistant").json()["handover_enabled"] is False
    conversation_id = new_conversation(user)
    refused = user.post(f"/api/conversations/{conversation_id}/handover")
    assert refused.status_code == 409
    assert refused.json()["code"] == "handover_unavailable"


def test_wrong_handover_settings_are_refused(admin: TestClient) -> None:
    current = admin.get("/api/admin/handover").json()["settings"]
    for change in (
        {"hours": {"timezone": "Nowhere/Here", "days": {}}},
        {"hours": {"timezone": "UTC", "days": {"mon": "18:00-09:00"}}},
        {"support_email": "nobody"},
        {"wait_alert_seconds": -1},
    ):
        assert admin.put("/api/admin/handover", json={**current, **change}).status_code == 422


def test_admins_choose_the_agents(admin: TestClient, env: dict[str, Any]) -> None:
    assert admin.get("/api/admin/handover/agents").json() == []
    added = admin.post("/api/admin/handover/agents", json={"email": "USER@example.com"})
    assert added.status_code == 201, added.text
    agent = added.json()
    assert agent["email"] == "user@example.com"
    assert agent["agent_status"] == "away"
    assert [a["id"] for a in admin.get("/api/admin/handover/agents").json()] == [agent["id"]]

    missing = admin.post("/api/admin/handover/agents", json={"email": "nobody@example.com"})
    assert missing.status_code == 404

    removed = admin.delete(f"/api/admin/handover/agents/{agent['id']}")
    assert removed.status_code == 204
    assert admin.get("/api/admin/handover/agents").json() == []
    actions = [
        row["action"]
        for row in query(
            env["dsn"],
            "SELECT action FROM audit_log WHERE action LIKE 'agent.%' ORDER BY id",
        )
    ]
    assert actions == ["agent.add", "agent.remove"]


def test_only_admins_see_the_handover_page(env: dict[str, Any]) -> None:
    user = sign_in(env["client"], "user@example.com")
    assert user.get("/api/admin/handover").status_code == 403
    assert user.get("/api/admin/handover/agents").status_code == 403
    assert user.post("/api/admin/handover/agents", json={"email": "x@example.com"}).status_code == (
        403
    )
