"""Outgoing email (DESIGN §15.2, §17.3 Settings): the SMTP settings edited in the portal
(task 6.2) and `send_mail`, used by the portal's test button and by the "leave a
message" form for support (task 10.4).

The settings live in the `settings` table under `portal.email`; the password is encrypted
with the `secrets` data key (§19.3) and never returned or logged.
"""

from __future__ import annotations

import asyncio
import base64
import json
import smtplib
import ssl
import uuid
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any, Literal

import asyncpg

from lumen.crypto.box import Box

EMAIL_KEY = "portal.email"
TIMEOUT_SECONDS = 20
Security = Literal["starttls", "tls", "none"]


@dataclass(frozen=True)
class SmtpConfig:
    """The SMTP settings, with the password decrypted (never log this object)."""

    enabled: bool = False
    host: str = ""
    port: int = 587
    security: Security = "starttls"
    username: str = ""
    from_address: str = ""
    password: str | None = field(default=None, repr=False)


def _json(value: Any) -> dict[str, Any]:
    parsed = json.loads(value) if isinstance(value, str) else value
    return parsed if isinstance(parsed, dict) else {}


async def _stored(conn: asyncpg.Connection) -> dict[str, Any]:
    return _json(await conn.fetchval("SELECT value FROM settings WHERE key = $1", EMAIL_KEY))


async def smtp_ready(conn: asyncpg.Connection) -> bool:
    """True if email is turned on with a server and a sender (no password needed)."""
    stored = await _stored(conn)
    return bool(stored.get("enabled") and stored.get("host") and stored.get("from_address"))


async def load_smtp(conn: asyncpg.Connection, box: Box) -> SmtpConfig:
    """The saved SMTP settings (defaults before anything is saved)."""
    stored = await _stored(conn)
    password = None
    if encrypted := stored.get("password_enc"):
        password = box.decrypt("secrets", base64.b64decode(encrypted)).decode("utf-8")
    return SmtpConfig(
        enabled=bool(stored.get("enabled", False)),
        host=str(stored.get("host", "")),
        port=int(stored.get("port", 587)),
        security=stored.get("security", "starttls"),
        username=str(stored.get("username", "")),
        from_address=str(stored.get("from_address", "")),
        password=password,
    )


async def save_smtp(
    conn: asyncpg.Connection,
    box: Box,
    config: SmtpConfig,
    actor_id: uuid.UUID,
    *,
    new_password: str | None,
    clear_password: bool,
) -> list[str]:
    """Save the settings; `new_password` None keeps the saved one unless `clear_password`.
    Returns the names of the changed fields (for the audit, never values)."""
    stored = await _stored(conn)
    new: dict[str, Any] = {
        "enabled": config.enabled,
        "host": config.host,
        "port": config.port,
        "security": config.security,
        "username": config.username,
        "from_address": config.from_address,
    }
    changed = [key for key, value in new.items() if stored.get(key) != value]
    if new_password:
        sealed = box.encrypt("secrets", new_password.encode("utf-8"))
        new["password_enc"] = base64.b64encode(sealed).decode("ascii")
        changed.append("password")
    elif clear_password:
        if stored.get("password_enc"):
            changed.append("password")
    elif stored.get("password_enc"):
        new["password_enc"] = stored["password_enc"]
    await conn.execute(
        """
        INSERT INTO settings (key, value, updated_by) VALUES ($1, $2::jsonb, $3)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
            updated_by = EXCLUDED.updated_by, updated_at = now()
        """,
        EMAIL_KEY,
        json.dumps(new),
        actor_id,
    )
    return changed


class MailError(Exception):
    """Sending failed. The message names only the kind of error, never credentials."""


def _send(config: SmtpConfig, message: EmailMessage) -> None:
    context = ssl.create_default_context()
    smtp: smtplib.SMTP
    if config.security == "tls":
        smtp = smtplib.SMTP_SSL(config.host, config.port, timeout=TIMEOUT_SECONDS, context=context)
    else:
        smtp = smtplib.SMTP(config.host, config.port, timeout=TIMEOUT_SECONDS)
    with smtp:
        if config.security == "starttls":
            smtp.starttls(context=context)
        if config.username and config.password:
            smtp.login(config.username, config.password)
        smtp.send_message(message)


async def send_mail(
    config: SmtpConfig, to: str, subject: str, body: str, *, reply_to: str | None = None
) -> None:
    """Send a plain-text email; MailError if email isn't set up or the server refuses.
    `reply_to`: where answers go (the person who left a message for support)."""
    if not config.enabled or not config.host or not config.from_address:
        raise MailError("Email isn't set up. Turn it on and enter the server and sender.")
    message = EmailMessage()
    message["From"] = config.from_address
    message["To"] = to
    if reply_to:
        message["Reply-To"] = reply_to
    message["Subject"] = subject
    message.set_content(body)
    try:
        await asyncio.to_thread(_send, config, message)
    except (OSError, smtplib.SMTPException) as error:
        raise MailError(
            f"The email server refused or didn't answer ({type(error).__name__})."
        ) from None
