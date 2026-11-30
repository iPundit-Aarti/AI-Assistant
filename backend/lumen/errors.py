"""Base error class (AGENTS §3: raise LumenError subclasses).

The API turns these into `{"code", "message", "details"}` (added with the API).
Messages must never contain secrets, message text or personal data.
"""

from __future__ import annotations


class LumenError(Exception):
    """Base for all errors Lumen raises on purpose."""

    code = "error"
