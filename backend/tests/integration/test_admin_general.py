"""Portal settings and the audit page (task 6.2, DESIGN §17.3 Settings and Audit): the
assistant's persona and greeting, email (SMTP), retention, audit search and CSV export.

Check: changing the assistant name changes the greeting. Real Postgres and the real app
(fixtures from test_admin_api)."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import csv
import io
import json
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient

from lumen import mail
from lumen.access.principals import forget
from lumen.llm import fake

from .test_admin_api import env, query, sign_in  # noqa: F401 (fixture)
from .test_conversations_api import add_model, new_conversation, send


@pytest.fixture
def admin(env: dict[str, Any]) -> TestClient:
    forget()
    return sign_in(env["client"], "admin@example.com")


ASSISTANT = {
    "assistant_name": "Aria",
    "company_name": "ABC Ltd",
    "tone": "Be friendly and brief.",
    "greeting": "Hello! I'm {assistant_name} from {company_name}. {Not a placeholder}",
}


# --- Check: changing the assistant name changes the greeting ------------------------------


def test_check_changing_the_assistant_name_changes_the_greeting(
    admin: TestClient, env: dict[str, Any]
) -> None:
    user = sign_in(env["client"], "user@example.com")
    before = user.get("/api/assistant")
    assert before.status_code == 200, before.text
    public_url = env["client"].app.state.settings.server.public_url.rstrip("/")
    assert before.json() == {
        "assistant_name": "Lumen",
        "company_name": "your company",
        "greeting": "Hi, I'm Lumen. Ask me anything about your company.",
        "suggested_questions": [],
        # Task 7.3: the web app has no widget look and always offers handover.
        "look": None,
        "handover_enabled": True,
        # The embed code's Lumen address (pilot under a portal path, 2026-12-08).
        "public_url": public_url,
    }

    admin = sign_in(env["client"], "admin@example.com")
    saved = admin.put("/api/admin/settings/assistant", json=ASSISTANT)
    assert saved.status_code == 200, saved.text
    assert saved.json()["greeting_preview"] == ("Hello! I'm Aria from ABC Ltd. {Not a placeholder}")

    user = sign_in(env["client"], "user@example.com")
    assert user.get("/api/assistant").json()["greeting"] == (
        "Hello! I'm Aria from ABC Ltd. {Not a placeholder}"
    )

    admin = sign_in(env["client"], "admin@example.com")
    admin.put("/api/admin/settings/assistant", json={**ASSISTANT, "assistant_name": "Nova"})
    user = sign_in(env["client"], "user@example.com")
    assert user.get("/api/assistant").json()["greeting"].startswith("Hello! I'm Nova from")


def test_the_greeting_needs_sign_in(env: dict[str, Any]) -> None:
    assert env["client"].get("/api/assistant").status_code == 401


def test_the_persona_goes_into_the_system_prompt_and_the_change_is_audited(
    admin: TestClient, env: dict[str, Any]
) -> None:
    add_model(env["dsn"])
    admin.put("/api/admin/settings/assistant", json=ASSISTANT)
    (row,) = query(env["dsn"], "SELECT details FROM audit_log WHERE target = 'settings:assistant'")
    assert json.loads(row["details"]) == {
        "fields": ["assistant_name", "company_name", "greeting", "tone"]
    }

    fake.requests.clear()
    user = sign_in(env["client"], "user@example.com")
    send(user, new_conversation(user), "Hello?")
    system = next(
        messages[0]["content"]
        for model, messages in fake.requests
        if model.endswith("chat") and messages[0]["role"] == "system"
    )
    assert "You are Aria, the assistant for ABC Ltd." in system
    assert "Be friendly and brief." in system
    assert "Hello!" not in system  # the greeting is never sent to the model


def test_suggested_questions_are_saved_and_shown_on_the_chat_screen(
    admin: TestClient, env: dict[str, Any]
) -> None:
    """Task 6.1 (decided 2026-12-05): the empty chat screen's suggested questions are an
    admin setting next to the greeting; blank entries are dropped, the rest trimmed."""
    questions = ["  How many days of leave do I get? ", "", "Who approves travel?"]
    saved = admin.put(
        "/api/admin/settings/assistant", json={**ASSISTANT, "suggested_questions": questions}
    )
    assert saved.status_code == 200, saved.text
    expected = ["How many days of leave do I get?", "Who approves travel?"]
    assert saved.json()["suggested_questions"] == expected
    assert admin.get("/api/admin/settings/assistant").json()["suggested_questions"] == expected
    (row,) = query(env["dsn"], "SELECT details FROM audit_log WHERE target = 'settings:assistant'")
    assert "suggested_questions" in json.loads(row["details"])["fields"]

    user = sign_in(env["client"], "user@example.com")
    assert user.get("/api/assistant").json()["suggested_questions"] == expected

    admin = sign_in(env["client"], "admin@example.com")
    admin.put("/api/admin/settings/assistant", json=ASSISTANT)  # left out = none
    user = sign_in(env["client"], "user@example.com")
    assert user.get("/api/assistant").json()["suggested_questions"] == []


@pytest.mark.parametrize(
    "change",
    [
        {"assistant_name": ""},
        {"company_name": "x" * 101},
        {"greeting": ""},
        {"extra": "x"},
        {"suggested_questions": ["a", "b", "c", "d", "e"]},
        {"suggested_questions": ["x" * 151]},
    ],
)
def test_assistant_input_is_checked(admin: TestClient, change: dict[str, Any]) -> None:
    assert (
        admin.put("/api/admin/settings/assistant", json={**ASSISTANT, **change}).status_code == 422
    )


# --- Email (SMTP) --------------------------------------------------------------------------


class FakeSmtp:
    """Stands in for smtplib.SMTP; records what a real server would have received."""

    sent: ClassVar[list[Any]] = []
    logins: ClassVar[list[tuple[str, str]]] = []
    starttls_calls: ClassVar[int] = 0

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.host, self.port = host, port

    def __enter__(self) -> FakeSmtp:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def starttls(self, context: object) -> None:
        FakeSmtp.starttls_calls += 1

    def login(self, username: str, password: str) -> None:
        FakeSmtp.logins.append((username, password))

    def send_message(self, message: Any) -> None:
        FakeSmtp.sent.append(message)


EMAIL = {
    "enabled": True,
    "host": "smtp.example.com",
    "port": 587,
    "security": "starttls",
    "username": "lumen@example.com",
    "from_address": "lumen@example.com",
    "password": "smtp-secret-password",
}


def test_smtp_password_is_encrypted_never_returned_and_used_to_send(
    admin: TestClient, env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSmtp)
    FakeSmtp.sent.clear()
    FakeSmtp.logins.clear()

    saved = admin.put("/api/admin/settings/email", json=EMAIL)
    assert saved.status_code == 200, saved.text
    assert saved.json()["has_password"] is True
    assert "smtp-secret-password" not in saved.text
    assert "smtp-secret-password" not in admin.get("/api/admin/settings/email").text
    (row,) = query(
        env["dsn"], "SELECT value::text AS value FROM settings WHERE key = 'portal.email'"
    )
    assert "smtp-secret-password" not in row["value"]

    # Leaving the password out keeps it.
    kept = admin.put("/api/admin/settings/email", json={**EMAIL, "password": None})
    assert kept.json()["has_password"] is True

    sent = admin.post("/api/admin/settings/email/test", json={"to": "admin@example.com"})
    assert sent.status_code == 200, sent.text
    assert FakeSmtp.logins == [("lumen@example.com", "smtp-secret-password")]
    (message,) = FakeSmtp.sent
    assert message["To"] == "admin@example.com"
    assert message["From"] == "lumen@example.com"
    for record in query(env["dsn"], "SELECT details::text AS d FROM audit_log"):
        assert "smtp-secret" not in record["d"]

    cleared = admin.put(
        "/api/admin/settings/email", json={**EMAIL, "password": None, "clear_password": True}
    )
    assert cleared.json()["has_password"] is False


def test_email_settings_are_checked(admin: TestClient) -> None:
    assert admin.put("/api/admin/settings/email", json={**EMAIL, "host": ""}).status_code == 400
    bad_sender = {**EMAIL, "from_address": "lumen@example.com\nBcc: x@evil.test"}
    assert admin.put("/api/admin/settings/email", json=bad_sender).status_code == 422
    assert (
        admin.post("/api/admin/settings/email/test", json={"to": "not an address"}).status_code
        == 422
    )


def test_a_test_email_without_settings_or_with_a_failing_server_is_explained(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    unset = admin.post("/api/admin/settings/email/test", json={"to": "admin@example.com"})
    assert unset.status_code == 502
    assert unset.json()["code"] == "mail_failed"

    class Refusing(FakeSmtp):
        def __init__(self, host: str, port: int, timeout: float) -> None:
            raise ConnectionRefusedError("refused")

    monkeypatch.setattr(mail.smtplib, "SMTP", Refusing)
    admin.put("/api/admin/settings/email", json=EMAIL)
    refused = admin.post("/api/admin/settings/email/test", json={"to": "admin@example.com"})
    assert refused.status_code == 502
    assert "ConnectionRefusedError" in refused.json()["message"]
    assert "smtp-secret" not in refused.text


# --- Retention -----------------------------------------------------------------------------


def test_retention_is_saved_and_applied(admin: TestClient, env: dict[str, Any]) -> None:
    assert admin.get("/api/admin/settings/retention").json() == {
        "conversations_days": 365,
        "chat_files_days": 30,
        "audit_days": 730,
    }
    body = {"conversations_days": 90, "chat_files_days": 7, "audit_days": 400}
    saved = admin.put("/api/admin/settings/retention", json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json() == body
    assert admin.get("/api/admin/settings/retention").json() == body
    (row,) = query(env["dsn"], "SELECT details FROM audit_log WHERE target = 'settings:retention'")
    assert json.loads(row["details"]) == {
        "fields": ["audit_days", "chat_files_days", "conversations_days"]
    }
    too_short = {**body, "audit_days": 5}
    assert admin.put("/api/admin/settings/retention", json=too_short).status_code == 422


def test_an_environment_variable_wins_over_the_portal_retention(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LUMEN_RETENTION__AUDIT_DAYS", "730")
    admin.put(
        "/api/admin/settings/retention",
        json={"conversations_days": 90, "chat_files_days": 7, "audit_days": 400},
    )
    retention = admin.get("/api/admin/settings/retention").json()
    assert retention["audit_days"] == 730  # the configured value, not the portal's
    assert retention["conversations_days"] == 90


# --- Audit ---------------------------------------------------------------------------------


def test_audit_search_filters_and_pages(admin: TestClient, env: dict[str, Any]) -> None:
    admin.put("/api/admin/settings/assistant", json=ASSISTANT)
    admin.put(
        "/api/admin/settings/retention",
        json={"conversations_days": 90, "chat_files_days": 7, "audit_days": 400},
    )
    query(
        env["dsn"],
        "INSERT INTO audit_log (actor_id, action, target) "
        "VALUES (NULL, 'system.cleanup', '100%_done')",
    )

    everything = admin.get("/api/admin/audit").json()
    assert everything["total"] >= 3
    assert everything["items"][0]["action"] == "system.cleanup"  # newest first
    assert everything["items"][0]["actor_email"] is None

    by_action = admin.get("/api/admin/audit", params={"action": "settings.update"}).json()
    assert {i["target"] for i in by_action["items"]} == {
        "settings:assistant",
        "settings:retention",
    }
    by_actor = admin.get("/api/admin/audit", params={"actor": "ADMIN@example"}).json()
    assert by_actor["total"] >= 2
    assert all(i["actor_email"] == "admin@example.com" for i in by_actor["items"])
    by_text = admin.get("/api/admin/audit", params={"q": "retention"}).json()
    assert [i["target"] for i in by_text["items"]] == ["settings:retention"]
    literal = admin.get("/api/admin/audit", params={"q": "0%_d"}).json()  # % and _ literally
    assert [i["target"] for i in literal["items"]] == ["100%_done"]
    assert admin.get("/api/admin/audit", params={"q": "0x_d"}).json()["total"] == 0

    page = admin.get("/api/admin/audit", params={"limit": 1, "offset": 1}).json()
    assert len(page["items"]) == 1
    assert page["items"][0]["id"] == everything["items"][1]["id"]
    assert "settings.update" in admin.get("/api/admin/audit/actions").json()


def test_csv_export_is_audited_and_safe_to_open(admin: TestClient, env: dict[str, Any]) -> None:
    query(
        env["dsn"],
        "INSERT INTO audit_log (actor_id, action, target) "
        "VALUES (NULL, 'x.test', '=HYPERLINK(\"http://evil.test\")')",
    )
    response = admin.get("/api/admin/audit/export", params={"action": "x.test"})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0] == ["id", "at", "actor_email", "actor_id", "action", "target", "details"]
    (row,) = rows[1:]
    assert row[5] == '\'=HYPERLINK("http://evil.test")'
    (exported,) = query(env["dsn"], "SELECT details FROM audit_log WHERE action = 'audit.export'")
    assert json.loads(exported["details"]) == {"filters": ["action"], "rows": 1}
