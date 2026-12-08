"""The `request_human` tool (task 10.2, DESIGN §10.6): the model asks for a person on the
user's behalf. Offered to everyone while handover is available in the conversation (the
setting and, in a widget, its switch). The model's `reason` text is never stored or
logged (it may hold personal data); the handover is recorded as `user_request`."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg

from lumen.config import HandoverSettings
from lumen.handover import triggers
from lumen.handover.states import HandoverUnavailable, InvalidTransition, NobodyAvailable

REQUEST_HUMAN = "request_human"

DEFINITION: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": REQUEST_HUMAN,
        "description": (
            "Ask a person from the support team to join this conversation. Use it only when "
            "the user asks to talk to a person, or clearly needs help you can't give."
        ),
        "parameters": {
            "type": "object",
            "properties": {"reason": {"type": "string", "description": "Why a person is needed."}},
            "required": ["reason"],
        },
    },
}


@dataclass(frozen=True)
class ToolOutput:
    """What goes back to the model, and whether a person was asked for."""

    text: str
    ok: bool


async def request_human(
    conn: asyncpg.Connection,
    settings: HandoverSettings,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
) -> ToolOutput:
    """Ask for a person (`bot → waiting_for_agent`, reason `user_request`)."""
    try:
        await triggers.request(conn, settings, conversation_id, user_id)
    except HandoverUnavailable:
        return ToolOutput("Talking to a person isn't available here.", ok=False)
    except NobodyAvailable:
        # Task 10.4: outside business hours or no agent Available.
        return ToolOutput(
            "No one from the support team is available right now. Tell the user they can "
            "press Talk to a person below the chat to leave a message for the support team, "
            "or try again later.",
            ok=False,
        )
    except InvalidTransition:
        return ToolOutput(
            "A person has already been asked for, or is already handling this conversation.",
            ok=False,
        )
    return ToolOutput(
        "A person from the support team has been asked to join. Tell the user someone will "
        "be with them shortly; they can keep asking you questions while they wait.",
        ok=True,
    )
