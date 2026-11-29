"""Log redaction (task 0.5 Check; AGENTS rule 6: no secrets in logs)."""

from __future__ import annotations

import io
import json

import pytest
import structlog

from lumen.log import REDACTED, configure_logging, is_secret_key, redact, redact_text

# Built from pieces so the secret scanner (gitleaks) does not flag this file.
FAKE_AWS_KEY = "AKIA" + "EXAMPLE" + "000000000"
FAKE_GITHUB_TOKEN = "ghp" + "_" + "x" * 36


@pytest.fixture
def log_output() -> io.StringIO:
    """Configure logging to write into a buffer instead of stderr."""
    stream = io.StringIO()
    configure_logging(stream=stream)
    return stream


def last_line(stream: io.StringIO) -> dict[str, object]:
    """The last JSON log line written."""
    line: dict[str, object] = json.loads(stream.getvalue().strip().splitlines()[-1])
    return line


def test_check_api_key_is_not_logged(log_output: io.StringIO) -> None:
    """The Check: logging {"api_key": "sk-123", "message": "hi"} hides the key."""
    structlog.get_logger().info("test", **{"api_key": "sk-123", "message": "hi"})
    out = log_output.getvalue()
    assert "sk-123" not in out
    assert last_line(log_output)["api_key"] == REDACTED
    assert last_line(log_output)["message"] == "hi"


def test_check_dict_value_is_redacted_inside(log_output: io.StringIO) -> None:
    """The same dict passed as one value is redacted inside."""
    structlog.get_logger().info("test", payload={"api_key": "sk-123", "message": "hi"})
    assert "sk-123" not in log_output.getvalue()
    assert last_line(log_output)["payload"] == {"api_key": REDACTED, "message": "hi"}


def test_output_is_json_lines_with_level_and_time(log_output: io.StringIO) -> None:
    structlog.get_logger().warning("disk almost full", free_gb=3)
    line = last_line(log_output)
    assert line["event"] == "disk almost full"
    assert line["level"] == "warning"
    assert line["free_gb"] == 3
    assert str(line["timestamp"]).endswith("Z")


def test_key_like_value_in_message_is_redacted(log_output: io.StringIO) -> None:
    structlog.get_logger().info("calling provider with sk-abc123def")
    assert "sk-abc123def" not in log_output.getvalue()


def test_exception_text_is_redacted(log_output: io.StringIO) -> None:
    try:
        raise ValueError("bad key sk-live-999")
    except ValueError:
        structlog.get_logger().exception("provider failed")
    out = log_output.getvalue()
    assert "sk-live-999" not in out
    assert "ValueError" in out


def test_level_filter_drops_debug() -> None:
    stream = io.StringIO()
    configure_logging(level="INFO", stream=stream)
    structlog.get_logger().debug("noise")
    assert stream.getvalue() == ""


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "db_password",
        "secret",
        "client_secret",
        "secret_key",
        "token",
        "access_token",
        "api_key",
        "x-api-key",
        "API_KEY",
        "Authorization",
        "content",
        "message_content",
        "cookie",
        "credentials",
        "private_key",
    ],
)
def test_secret_keys(key: str) -> None:
    assert is_secret_key(key)


@pytest.mark.parametrize(
    "key", ["message", "event", "user_id", "prompt_tokens", "source_id", "keyring"]
)
def test_ordinary_keys(key: str) -> None:
    assert not is_secret_key(key)


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("key sk-123", "sk-123"),
        ("key sk-ant-api03-abcdef", "sk-ant-api03-abcdef"),
        ("Authorization: Bearer abc.def-ghi", "abc.def-ghi"),
        ("aws " + FAKE_AWS_KEY, FAKE_AWS_KEY),
        ("gh token " + FAKE_GITHUB_TOKEN, FAKE_GITHUB_TOKEN),
        ("slack xoxb-1234567890-abcdef", "xoxb-1234567890-abcdef"),
        ("jwt eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl", "eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl"),
        ("postgresql://lumen_app:hunter2@db/lumen", "hunter2"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIE", "MIIE"),
    ],
)
def test_key_like_values(text: str, secret: str) -> None:
    assert secret not in redact_text(text)


@pytest.mark.parametrize(
    "text",
    [
        "task-123 finished",
        "postgresql://lumen_app@localhost/lumen",
        "document 0193a5b2-7c1e-7d4f-9a2b-3c4d5e6f7a8b indexed",
    ],
)
def test_ordinary_text_is_unchanged(text: str) -> None:
    assert redact_text(text) == text


def test_redact_nested_lists_and_dicts() -> None:
    value = {"items": [{"token": "t1"}, "Bearer xyz", 5], "ok": ("fine", None)}
    assert redact(value) == {
        "items": [{"token": REDACTED}, f"Bearer {REDACTED}", 5],
        "ok": ["fine", None],
    }
