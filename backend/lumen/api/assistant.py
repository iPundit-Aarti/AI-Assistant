"""What the chat screens show before the first message (task 6.2): the assistant's name,
the company name, the greeting and the suggested questions (task 6.1) set on the portal's
Settings page.

In a widget session (task 7.3) the widget's own settings come first: its greeting and
suggested questions (when set), its look (accent colour, window title) and whether
"Talk to a person" is offered (never when `handover.enabled` is off, task 10.2). The
widget reads them each time it loads."""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from lumen.api.deps import SignedIn, db_connection, require_user, settings_of
from lumen.chat.prompt import greeting_text, load_persona
from lumen.chat.widget_settings import load_widget_chat
from lumen.config import Settings

router = APIRouter(prefix="/api", tags=["chat"])


class WidgetLookOut(BaseModel):
    """How the widget looks; None = Lumen's default."""

    accent_color: str | None  # "#rrggbb"
    title: str | None  # the chat window's title; None = the assistant's name


class AssistantOut(BaseModel):
    assistant_name: str
    company_name: str
    greeting: str  # with the names filled in
    suggested_questions: list[str]  # offered on the empty chat screen (task 6.1)
    look: WidgetLookOut | None = None  # widget sessions only (task 7.3)
    handover_enabled: bool = True  # False: don't offer "Talk to a person" (task 7.3)


@router.get("/assistant")
async def get_assistant(
    user: Annotated[SignedIn, Depends(require_user)],
    conn: Annotated[asyncpg.Connection, Depends(db_connection)],
    settings: Annotated[Settings, Depends(settings_of)],
) -> AssistantOut:
    """The assistant's name and greeting, with the widget's own settings in a widget."""
    persona = await load_persona(conn)
    widget = await load_widget_chat(conn, user.widget_id) if user.widget_id else None
    if widget is None:
        return AssistantOut(
            assistant_name=persona.assistant_name,
            company_name=persona.company_name,
            greeting=greeting_text(persona),
            suggested_questions=list(persona.suggested_questions),
            handover_enabled=settings.handover.enabled,
        )
    if widget.greeting:
        persona = replace(persona, greeting=widget.greeting)
    return AssistantOut(
        assistant_name=persona.assistant_name,
        company_name=persona.company_name,
        greeting=greeting_text(persona),
        suggested_questions=list(widget.suggested_questions or persona.suggested_questions),
        look=WidgetLookOut(accent_color=widget.accent_color, title=widget.title),
        handover_enabled=settings.handover.enabled and widget.handover_enabled,
    )
