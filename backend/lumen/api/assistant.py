"""What the chat screens show before the first message (task 6.2): the assistant's name,
the company name, the greeting and the suggested questions (task 6.1) set on the portal's
Settings page. For signed-in users;
the widget's own greeting and anonymous visitors come with tasks 7.2 and 7.3."""

from __future__ import annotations

from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from lumen.api.deps import SignedIn, db_connection, require_user
from lumen.chat.prompt import greeting_text, load_persona

router = APIRouter(prefix="/api", tags=["chat"])


class AssistantOut(BaseModel):
    assistant_name: str
    company_name: str
    greeting: str  # with the names filled in
    suggested_questions: list[str]  # offered on the empty chat screen (task 6.1)


@router.get("/assistant")
async def get_assistant(
    _: Annotated[SignedIn, Depends(require_user)],
    conn: Annotated[asyncpg.Connection, Depends(db_connection)],
) -> AssistantOut:
    """The assistant's name and greeting."""
    persona = await load_persona(conn)
    return AssistantOut(
        assistant_name=persona.assistant_name,
        company_name=persona.company_name,
        greeting=greeting_text(persona),
        suggested_questions=list(persona.suggested_questions),
    )
