"""Base error class (AGENTS §3: raise LumenError subclasses).

The API turns these into `{"code", "message", "details"}` with `status` as the HTTP
status (`lumen.api.errors`). Messages must never contain secrets, message text or
personal data.
"""

from __future__ import annotations

from typing import Any


class LumenError(Exception):
    """Base for all errors Lumen raises on purpose."""

    code = "error"
    status = 400  # HTTP status when this reaches the API

    def __init__(self, message: str = "", details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.details = details or {}
