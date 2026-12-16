"""Task 11.2 Check, DESIGN §19.1 "Leaked secrets": encrypted in the database; redacted from
logs and errors; never in URLs. AGENTS rule 6 also keeps message text and personal data
out of logs and errors.

New in 11.2 (final review of log redaction): email addresses and the values a database
error repeats are removed from log lines and stored errors, and the web server's access
lines keep only the names of a URL's query parameters. Encryption of source secrets comes
from task 2.2; its test is run here too."""

# The fixtures are imported and used as arguments; the imported tests run here as well.
# ruff: noqa: F401, F811

from __future__ import annotations

import io
import json
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from lumen.api.errors import add_error_handlers
from lumen.log import (
    EMAIL_REDACTED,
    REDACTED,
    configure_logging,
    hide_query_values,
    redact,
    redact_personal,
    route_standard_logging,
)

from ..integration.test_admin_api import (
    admin,
    env,
    test_secrets_are_encrypted_never_returned_and_used_by_test,
)

# --- Log lines --------------------------------------------------------------------------------


def test_email_addresses_never_reach_a_log_line() -> None:
    line = redact({"event": "sign-in failed for ann.lee+hr@example.co.uk", "who": "bob@corp.io"})
    assert line == {"event": f"sign-in failed for {EMAIL_REDACTED}", "who": EMAIL_REDACTED}


def test_values_a_database_error_repeats_are_removed() -> None:
    message = (
        'duplicate key value violates unique constraint "users_email_key"\n'
        "DETAIL:  Key (email)=(ann@example.com) already exists."
    )
    cleaned = redact_personal(message)
    assert "ann" not in cleaned
    assert f"Key (email)=({REDACTED}) already exists." in cleaned
    two = redact_personal("Key (source_id, external_id)=(42, /HR/salaries (2026).xlsx) exists")
    assert two == f"Key (source_id, external_id)=({REDACTED}) exists"


def test_text_without_personal_data_is_kept() -> None:
    text = "document_failed: ExtractionError: no text found on page 3 (postgresql://app@db/lumen)"
    assert redact_personal(text) == text


def test_query_values_are_hidden_but_names_kept() -> None:
    assert hide_query_values("/api/auth/oidc/callback?code=abc123&state=xyz") == (
        f"/api/auth/oidc/callback?code={REDACTED}&state={REDACTED}"
    )
    assert hide_query_values("/api/conversations") == "/api/conversations"
    assert hide_query_values("/x?") == f"/x?{REDACTED}"


def test_access_lines_of_the_web_server_hide_query_values() -> None:
    stream = io.StringIO()
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    route_standard_logging(stream=stream)
    try:
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d',
            "127.0.0.1:5000",
            "GET",
            "/api/auth/oidc/callback?code=secret-code-123&state=s1",
            "1.1",
            302,
        )
    finally:
        root.handlers[:] = handlers  # back to the set-up other tests expect
        root.setLevel(level)
        configure_logging()
    line = json.loads(stream.getvalue().strip().splitlines()[-1])
    assert "secret-code-123" not in line["event"]
    assert f"code={REDACTED}" in line["event"]


# --- API errors ---------------------------------------------------------------------------------


class Login(BaseModel):
    email: str
    password: int  # wrong on purpose: a text password makes the request invalid


def test_invalid_requests_never_repeat_the_values_sent() -> None:
    app = FastAPI()
    add_error_handlers(app)

    @app.post("/login")
    async def login(body: Login) -> dict[str, str]:  # pragma: no cover (never valid here)
        return {}

    response = TestClient(app).post(
        "/login", json={"email": "ann@example.com", "password": "hunter2-secret"}
    )
    assert response.status_code == 422
    assert "hunter2-secret" not in response.text
    assert "ann@example.com" not in response.text
    assert response.json()["details"]["fields"][0]["field"] == "password"
