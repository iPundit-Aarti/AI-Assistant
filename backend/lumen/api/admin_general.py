"""General portal settings (task 6.2, DESIGN §17.3 Settings): the assistant's persona
(assistant and company names, tone, greeting), outgoing email (SMTP), retention periods
and the memory policy text (task 9.1: a changed text gets a new version, and people are
asked for their memory choices again).
Every change is audited with the names of the changed fields only, never values.

Retention periods are only stored here; the clean-up jobs that apply them to
conversations and the audit log come with task 11.3 (chat files already use theirs).
"""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Annotated, Any

import asyncpg
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from lumen import audit
from lumen.api.deps import SignedIn, admin_connection, require_admin, settings_of
from lumen.chat.prompt import DEFAULT_GREETING, PERSONA_KEY, Persona, greeting_text, load_persona
from lumen.config import RetentionSettings
from lumen.crypto.box import load_box
from lumen.errors import LumenError
from lumen.mail import MailError, Security, SmtpConfig, load_smtp, save_smtp, send_mail
from lumen.memory.policy import MAX_POLICY_CHARACTERS, load_policy, save_policy
from lumen.runtime_settings import PORTAL_RETENTION_KEY, load_runtime_settings, read_retention

router = APIRouter(prefix="/api/admin/settings", tags=["admin: settings"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]
# An email address: no spaces or line breaks (they could add mail headers), one "@".
Address = Annotated[str, Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
# Suggested questions on the empty chat screen (task 6.1).
MAX_SUGGESTED_QUESTIONS = 4
MAX_QUESTION_CHARACTERS = 150


class MailFailed(LumenError):
    code = "mail_failed"
    status = 502


async def _save(conn: asyncpg.Connection, key: str, value: dict[str, Any], admin: SignedIn) -> None:
    await conn.execute(
        """
        INSERT INTO settings (key, value, updated_by) VALUES ($1, $2::jsonb, $3)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
            updated_by = EXCLUDED.updated_by, updated_at = now()
        """,
        key,
        json.dumps(value),
        admin.id,
    )


# --- Assistant (persona) ---------------------------------------------------------------------


class AssistantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assistant_name: str = Field(min_length=1, max_length=60)
    company_name: str = Field(min_length=1, max_length=100)
    tone: str = Field(default="", max_length=500)
    greeting: str = Field(default=DEFAULT_GREETING, min_length=1, max_length=500)
    # Shown on the empty chat screen (task 6.1); blank entries are dropped.
    suggested_questions: list[Annotated[str, Field(max_length=MAX_QUESTION_CHARACTERS)]] = Field(
        default_factory=list, max_length=MAX_SUGGESTED_QUESTIONS
    )


class AssistantSettingsOut(AssistantIn):
    greeting_preview: str  # the greeting with the names filled in


def _assistant_out(persona: Persona) -> AssistantSettingsOut:
    return AssistantSettingsOut(
        assistant_name=persona.assistant_name,
        company_name=persona.company_name,
        tone=persona.tone,
        greeting=persona.greeting,
        suggested_questions=list(persona.suggested_questions),
        greeting_preview=greeting_text(persona),
    )


@router.get("/assistant")
async def get_assistant(_: Admin, conn: Conn) -> AssistantSettingsOut:
    """The assistant's names, tone and greeting (defaults before anything is saved)."""
    return _assistant_out(await load_persona(conn))


@router.put("/assistant")
async def update_assistant(body: AssistantIn, admin: Admin, conn: Conn) -> AssistantSettingsOut:
    """Save the persona. The names and tone go into the system prompt; the greeting is
    shown before the first message (`{assistant_name}` and `{company_name}` are filled in)."""
    clean: dict[str, Any] = {
        key: value.strip() for key, value in body.model_dump().items() if isinstance(value, str)
    }
    clean["suggested_questions"] = [q.strip() for q in body.suggested_questions if q.strip()]
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", PERSONA_KEY)
        current = await load_persona(conn)
        before = {**asdict(current), "suggested_questions": list(current.suggested_questions)}
        changed = [key for key, value in clean.items() if before.get(key) != value]
        await _save(conn, PERSONA_KEY, clean, admin)
        await audit.write(
            conn,
            admin.id,
            "settings.update",
            target="settings:assistant",
            details={"fields": sorted(changed)},
        )
    return _assistant_out(await load_persona(conn))


# --- Email (SMTP) ----------------------------------------------------------------------------


class EmailIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    host: str = Field(default="", max_length=255)
    port: int = Field(default=587, ge=1, le=65535)
    security: Security = "starttls"
    username: str = Field(default="", max_length=255)
    from_address: Address | None = None
    password: str | None = Field(default=None, max_length=1000)  # None keeps the saved one
    clear_password: bool = False


class EmailOut(BaseModel):
    enabled: bool
    host: str
    port: int
    security: Security
    username: str
    from_address: str
    has_password: bool  # the password itself is never shown


class EmailTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: Address


class EmailTestOut(BaseModel):
    sent_to: str


class InvalidEmailSettings(LumenError):
    code = "invalid_email_settings"
    status = 400


def _email_out(config: SmtpConfig) -> EmailOut:
    return EmailOut(
        enabled=config.enabled,
        host=config.host,
        port=config.port,
        security=config.security,
        username=config.username,
        from_address=config.from_address,
        has_password=config.password is not None,
    )


@router.get("/email")
async def get_email(_: Admin, conn: Conn, request: Request) -> EmailOut:
    """The SMTP settings (the password is never shown)."""
    box = await load_box(conn, settings_of(request))
    return _email_out(await load_smtp(conn, box))


@router.put("/email")
async def update_email(body: EmailIn, admin: Admin, conn: Conn, request: Request) -> EmailOut:
    """Save the SMTP settings; leave `password` out to keep the saved one."""
    if body.enabled and (not body.host.strip() or not body.from_address):
        raise InvalidEmailSettings("To turn email on, enter the server and the sender address.")
    box = await load_box(conn, settings_of(request))
    config = SmtpConfig(
        enabled=body.enabled,
        host=body.host.strip(),
        port=body.port,
        security=body.security,
        username=body.username.strip(),
        from_address=body.from_address or "",
    )
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('portal.email'))")
        changed = await save_smtp(
            conn,
            box,
            config,
            admin.id,
            new_password=body.password or None,
            clear_password=body.clear_password,
        )
        await audit.write(
            conn,
            admin.id,
            "settings.update",
            target="settings:email",
            details={"fields": sorted(changed)},
        )
    return _email_out(await load_smtp(conn, box))


@router.post("/email/test")
async def test_email(body: EmailTestIn, admin: Admin, conn: Conn, request: Request) -> EmailTestOut:
    """Send a test email with the saved settings."""
    box = await load_box(conn, settings_of(request))
    config = await load_smtp(conn, box)
    persona = await load_persona(conn)
    try:
        await send_mail(
            config,
            body.to,
            f"{persona.assistant_name}: test email",
            f"This is a test email from {persona.assistant_name}. Email is set up correctly.",
        )
    except MailError as error:
        raise MailFailed(str(error)) from None
    await audit.write(conn, admin.id, "settings.email_test", target="settings:email")
    return EmailTestOut(sent_to=body.to)


# --- Retention -------------------------------------------------------------------------------


class RetentionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversations_days: int = Field(ge=1, le=3650)
    chat_files_days: int = Field(ge=1, le=3650)
    audit_days: int = Field(ge=30, le=3650)


@router.get("/retention")
async def get_retention(_: Admin, conn: Conn, request: Request) -> RetentionSettings:
    """The retention periods in effect (portal values beneath environment variables)."""
    return (await load_runtime_settings(conn, settings_of(request))).retention


@router.put("/retention")
async def update_retention(
    body: RetentionIn, admin: Admin, conn: Conn, request: Request
) -> RetentionSettings:
    """Save the retention periods."""
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", PORTAL_RETENTION_KEY)
        current = (await load_runtime_settings(conn, settings_of(request))).retention
        values = body.model_dump()
        changed = [key for key, value in values.items() if getattr(current, key) != value]
        saved = await read_retention(conn)
        await _save(conn, PORTAL_RETENTION_KEY, {**saved, **values}, admin)
        await audit.write(
            conn,
            admin.id,
            "settings.update",
            target="settings:retention",
            details={"fields": sorted(changed)},
        )
    return (await load_runtime_settings(conn, settings_of(request))).retention


# --- Memory policy (task 9.1) ----------------------------------------------------------------


class MemoryPolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_POLICY_CHARACTERS)


class MemoryPolicyOut(BaseModel):
    text: str
    version: str


@router.get("/memory-policy")
async def get_memory_policy(_: Admin, conn: Conn) -> MemoryPolicyOut:
    """The text the consent card shows, and its version."""
    policy = await load_policy(conn)
    return MemoryPolicyOut(text=policy.text, version=policy.version)


@router.put("/memory-policy")
async def update_memory_policy(body: MemoryPolicyIn, admin: Admin, conn: Conn) -> MemoryPolicyOut:
    """Save the text. A changed text gets the next version: everyone sees the consent
    card again, and earlier answers no longer count."""
    if not body.text.strip():
        raise InvalidPolicy("Write the text people see before they choose.")
    async with conn.transaction():
        before = await load_policy(conn)
        policy = await save_policy(conn, body.text, admin.id)
        await audit.write(
            conn,
            admin.id,
            "settings.update",
            target="settings:memory_policy",
            details={"version": policy.version, "changed": policy.version != before.version},
        )
    return MemoryPolicyOut(text=policy.text, version=policy.version)


class InvalidPolicy(LumenError):
    code = "invalid_policy"
    status = 400
