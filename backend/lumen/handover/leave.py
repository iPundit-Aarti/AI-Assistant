"""The "leave a message" form (task 10.4, DESIGN §15.1, §15.3): when nobody can join
(outside business hours or no agent Available), or the person no longer wants to wait,
they leave a message and their email address. Lumen emails it to the support address
(`handover.support_email`) with the SMTP settings from the portal, `Reply-To` set to the
person, so support answers them by email (assumption A9: tickets go by email in v1).

A person who was waiting goes back to the assistant (`waiting_for_agent → bot`, event
`no_agent`). The audit log records that a message was left, never its text or the email
address (AGENTS §2 rule 6). At most `MAX_PER_HOUR` messages per person per hour.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import asyncpg

from lumen import audit
from lumen.chat.prompt import load_persona
from lumen.config import Settings
from lumen.crypto.box import load_box
from lumen.errors import LumenError
from lumen.handover import triggers
from lumen.handover.desk import can_leave_message
from lumen.handover.states import (
    BOT,
    WAITING,
    HandoverConversationNotFound,
    HandoverUnavailable,
    InvalidTransition,
    change_state,
)
from lumen.mail import MailError, load_smtp, send_mail

MAX_PER_HOUR = 3
VISITOR = "A visitor"


class LeaveMessageUnavailable(LumenError):
    """No support address or email isn't set up: the form can't send anything."""

    code = "leave_message_unavailable"
    status = 409


class TooManyMessages(LumenError):
    code = "too_many_messages"
    status = 429


class MessageNotSent(LumenError):
    """The email server refused or didn't answer; nothing changed."""

    code = "message_not_sent"
    status = 502


@dataclass(frozen=True)
class Note:
    """One message for support, ready to send."""

    sender_name: str  # the account's name, or "A visitor" (a widget's anonymous visitor)
    account_email: str | None  # None for a visitor
    contact_email: str  # where the answer goes (from the form)
    assistant_name: str
    conversation_id: uuid.UUID
    sent_at: datetime
    text: str


def _one_line(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit]


def compose(note: Note) -> tuple[str, str]:
    """The email's subject and plain-text body."""
    name = _one_line(note.sender_name, 100) or VISITOR
    subject = f"Message for support from {name} ({note.contact_email})"
    account = note.account_email or "a visitor (not signed in)"
    body = "\n".join(
        [
            f"{name} left a message for the support team in {note.assistant_name} "
            "when no one from support could join the chat.",
            "",
            f"Answer to: {note.contact_email}",
            f"Account: {account}",
            f"Conversation: {note.conversation_id}",
            f"Sent: {note.sent_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC",
            "",
            "Message:",
            note.text,
            "",
            "Reply to this email to answer them.",
        ]
    )
    return subject, body


async def _messages_this_hour(conn: asyncpg.Connection, user_id: uuid.UUID) -> int:
    count: int = await conn.fetchval(
        "SELECT count(*) FROM audit_log WHERE action = 'handover.message_left' "
        "AND actor_id = $1 AND at > now() - interval '1 hour'",
        user_id,
    )
    return count


async def leave_message(
    conn: asyncpg.Connection,
    settings: Settings,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    contact_email: str,
    text: str,
) -> str:
    """Email the message to support; the conversation's state afterwards (`bot`). The
    conversation must be the person's own (checked by the caller)."""
    handover = settings.handover
    if not await triggers.available(conn, handover, conversation_id):
        raise HandoverUnavailable("Talking to a person isn't available here.")
    state = await conn.fetchval("SELECT state FROM conversations WHERE id = $1", conversation_id)
    if state is None:
        raise HandoverConversationNotFound("Conversation not found.")
    if state not in (BOT, WAITING):
        raise InvalidTransition("A person is already handling this conversation, or it's closed.")
    if not await can_leave_message(conn, handover):
        raise LeaveMessageUnavailable("Leaving a message for support isn't set up here.")
    if await _messages_this_hour(conn, user_id) >= MAX_PER_HOUR:
        raise TooManyMessages("You've left several messages already. Please try again later.")

    person = await conn.fetchrow(
        "SELECT email, display_name, kind FROM users WHERE id = $1", user_id
    )
    visitor = person is None or person["kind"] == "anonymous"
    persona = await load_persona(conn)
    note = Note(
        sender_name=VISITOR if visitor else (person["display_name"] or person["email"]),
        account_email=None if visitor else str(person["email"]),
        contact_email=contact_email,
        assistant_name=persona.assistant_name,
        conversation_id=conversation_id,
        sent_at=datetime.now(UTC),
        text=text,
    )
    subject, body = compose(note)
    config = await load_smtp(conn, await load_box(conn, settings))
    try:
        await send_mail(config, handover.support_email, subject, body, reply_to=contact_email)
    except MailError:
        raise MessageNotSent(
            "Your message couldn't be sent. Please try again in a moment."
        ) from None

    if state == WAITING:
        await change_state(conn, conversation_id, BOT, event="no_agent", actor_id=user_id)
    await audit.write(
        conn,
        user_id,
        "handover.message_left",
        target=f"conversation:{conversation_id}",
        details={"while": state},
    )
    return BOT
