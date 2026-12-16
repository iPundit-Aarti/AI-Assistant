"""JSON-lines logging (structlog) with secrets redacted (DESIGN §20, AGENTS rule 6).

Call `configure_logging()` once at start-up, then use `structlog.get_logger()`.
The `redact` processor runs last before rendering, so every key and value of
every log line passes through it, including formatted exceptions.

Task 11.2 (final review of log redaction): log lines also lose personal data that can
reach them by accident, as email addresses and the values a database error repeats
("Key (email)=(…) already exists"); the web server's access lines keep only the names
of a URL's query parameters (a sign-in's `?code=…` is a secret).
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any, TextIO
from urllib.parse import parse_qsl

import structlog

REDACTED = "[redacted]"
EMAIL_REDACTED = "[email]"

# A key is secret if it is one of these words, or starts or ends with one
# (`db_password`, `secret_key`, `x-api-key`). Matching is case-insensitive.
SECRET_KEY_WORDS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
    "credentials",
    "private_key",
    "content",
)

# Values that look like keys, wherever they appear in a string.
_KEY_LIKE_VALUES = [
    re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{3,}"),  # OpenAI, Anthropic
    re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}"),  # AWS access key ID
    re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}"),  # GitHub
    re.compile(r"(?<![A-Za-z0-9])xox[abprs]-[A-Za-z0-9\-]{10,}"),  # Slack
    re.compile(r"(?<![A-Za-z0-9])eyJ[\w\-]+\.[\w\-]+\.[\w\-]+"),  # JWT
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S
    ),
]
_BEARER = re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=\-]+")
_URL_PASSWORD = re.compile(r"(://[^/\s:@]+:)[^@\s/]+@")
# Personal data that reaches a log line by accident (task 11.2).
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
# Postgres repeats the values of a broken constraint: "Key (email)=(ann@x.com) already
# exists". The column names stay; the values (one level of brackets inside) go.
_KEY_VALUES = re.compile(r"(\bKey \((?:[^()]|\([^()]*\))*\)=\()(?:[^()]|\([^()]*\))*(\))")


def is_secret_key(key: str) -> bool:
    """True if a log key's value must never be written (`api_key`, `db_password`...)."""
    name = key.lower().replace("-", "_")
    return any(
        name == word or name.startswith(word + "_") or name.endswith("_" + word)
        for word in SECRET_KEY_WORDS
    )


def redact_text(text: str) -> str:
    """Replace key-like values inside a string (`sk-...`, bearer tokens, URL passwords)."""
    for pattern in _KEY_LIKE_VALUES:
        text = pattern.sub(REDACTED, text)
    text = _BEARER.sub(rf"\g<1>{REDACTED}", text)
    return _URL_PASSWORD.sub(rf"\g<1>{REDACTED}@", text)


def redact_personal(text: str) -> str:
    """Replace personal data that may reach a log line or a stored error by accident:
    email addresses and the values a database error repeats (task 11.2)."""
    text = _KEY_VALUES.sub(rf"\g<1>{REDACTED}\g<2>", text)
    return _EMAIL.sub(EMAIL_REDACTED, text)


def hide_query_values(target: str) -> str:
    """A URL path with its query values replaced (`/cb?code=x&state=y` gives
    `/cb?code=[redacted]&state=[redacted]`): parameter names help, values may be secret."""
    path, mark, query = target.partition("?")
    if not mark:
        return target
    names = [name for name, _ in parse_qsl(query, keep_blank_values=True)]
    if not names:
        return f"{path}?{REDACTED}"
    return path + "?" + "&".join(f"{name}={REDACTED}" for name in names)


class _HideQueryValues(logging.Filter):
    """On uvicorn's access lines (`client, method, path, version, status`), hide the
    query values of the path before the line is formatted."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            record.args = (args[0], args[1], hide_query_values(args[2]), args[3], args[4])
        return True


def redact(value: Any) -> Any:
    """Redact secrets in any log value: dicts by key, strings by pattern, lists item by
    item. Strings also lose email addresses and database key values (task 11.2)."""
    if isinstance(value, Mapping):
        return {
            k: REDACTED if isinstance(k, str) and is_secret_key(k) else redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return redact_personal(redact_text(value))
    return value


def redact_processor(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> Mapping[str, Any]:
    """structlog processor: redact every key and value of a log line."""
    redacted: Mapping[str, Any] = redact(event_dict)
    return redacted


def configure_logging(level: str = "INFO", stream: TextIO | None = None) -> None:
    """Write JSON lines (one per event) to `stream` (default stderr), secrets redacted."""
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,  # request_id and similar, bound per request
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            redact_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelNamesMapping()[level]),
        logger_factory=structlog.PrintLoggerFactory(file=stream or sys.stderr),
        cache_logger_on_first_use=False,
    )


def route_standard_logging(level: str = "INFO", stream: TextIO | None = None) -> None:
    """Send logs from the standard `logging` module (uvicorn, libraries) through the same
    JSON lines and redaction as structlog."""
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=[
                structlog.stdlib.add_log_level,
                structlog.stdlib.add_logger_name,
                structlog.processors.TimeStamper(fmt="iso", utc=True),
                structlog.processors.format_exc_info,
                redact_processor,
            ],
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.JSONRenderer(),
            ],
        )
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _HideQueryValues) for f in access.filters):
        access.addFilter(_HideQueryValues())
