"""Agent console API (task 10.3, DESIGN §15.3, §18): `/api/agent/...`.

Only for people with `is_agent`, signed in to the web app (never a widget session). The
rules on who sees and changes which conversation are in `lumen/handover/console.py`:
waiting ones and their own; the first agent to pick a conversation gets it.

    GET  /api/agent/queue                        status, waiting conversations, mine
    PUT  /api/agent/status                       Available / Away
    GET  /api/agent/conversations/{id}           transcript, sources, notes
    POST /api/agent/conversations/{id}/accept    pick it (first click wins)
    POST /api/agent/conversations/{id}/reply     send a reply to the person
    POST /api/agent/conversations/{id}/return    back to the assistant
    POST /api/agent/conversations/{id}/close     close it
    PUT  /api/agent/conversations/{id}/notes     the shared notes
    POST /api/agent/conversations/{id}/summary   a short AI summary
    POST /api/agent/conversations/{id}/suggest   a draft reply (never sent by itself)
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator

from lumen.api.deps import SignedIn, db_connection, require_user, settings_of
from lumen.chat.answer import LOW_CONFIDENCE
from lumen.chat.store import StoredMessage
from lumen.config import Settings
from lumen.crypto.box import load_box
from lumen.handover import console
from lumen.llm.gateway import Gateway
from lumen.llm.store import load_profile, load_providers, record_usage
from lumen.llm.types import Profile, Usage
from lumen.runtime_settings import load_runtime_settings

router = APIRouter(prefix="/api/agent", tags=["agent"])


async def require_agent(user: Annotated[SignedIn, Depends(require_user)]) -> SignedIn:
    """A signed-in agent in the web app (403 for everyone else and for widget sessions)."""
    if not user.is_agent or user.kind != "web":
        raise console.AgentsOnly("Only agents can use the agent console.")
    return user


Agent = Annotated[SignedIn, Depends(require_agent)]
Conn = Annotated[asyncpg.Connection, Depends(db_connection)]


class AgentWaitingOut(BaseModel):
    conversation_id: uuid.UUID
    title: str | None
    channel: str
    person: str
    reason: str | None  # user_request | thumbs_down | low_confidence | time_limit
    waiting_since: datetime
    waited_seconds: int  # at the time of the answer (the browser's clock may differ)


class AgentAssignedOut(BaseModel):
    conversation_id: uuid.UUID
    title: str | None
    channel: str
    person: str
    last_message_at: datetime


class AgentQueueOut(BaseModel):
    status: str  # available | away
    wait_alert_seconds: int  # alert available agents when someone waits longer
    waiting: list[AgentWaitingOut]  # oldest first
    mine: list[AgentAssignedOut]


class AgentStatusIn(BaseModel):
    status: Literal["available", "away"]


class AgentStatusOut(BaseModel):
    status: str


class AgentMessageOut(BaseModel):
    id: uuid.UUID
    role: str  # user | assistant | agent | system
    text: str
    author_name: str | None
    citations: list[dict[str, Any]]
    low_confidence: bool
    feedback: int | None
    created_at: datetime


class AgentSourceOut(BaseModel):
    document_id: str
    title: str
    url: str | None


class AgentConversationOut(BaseModel):
    id: uuid.UUID
    title: str | None
    channel: str
    state: str
    person: str
    reason: str | None
    mine: bool  # this agent handles it
    agent_name: str | None
    notes: str
    messages: list[AgentMessageOut]
    sources: list[AgentSourceOut]


class AgentStateOut(BaseModel):
    state: str


class AgentReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=console.MAX_REPLY_CHARACTERS)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("the reply is empty")
        return value


class AgentNotesIn(BaseModel):
    notes: str = Field(max_length=console.MAX_NOTES_CHARACTERS)


class AgentNotesOut(BaseModel):
    notes: str


class AgentTextOut(BaseModel):
    text: str


def _message(message: StoredMessage) -> AgentMessageOut:
    return AgentMessageOut(
        id=message.id,
        role=message.role,
        text=message.text,
        author_name=message.author_name,
        citations=message.citations,
        low_confidence=message.confidence is not None and message.confidence < LOW_CONFIDENCE,
        feedback=message.feedback,
        created_at=message.created_at,
    )


@router.get("/queue", response_model=AgentQueueOut)
async def queue(agent: Agent, conn: Conn, request: Request) -> AgentQueueOut:
    """The agent's status, the waiting conversations (oldest first) and their own."""
    settings = await load_runtime_settings(conn, settings_of(request))
    return AgentQueueOut(
        status=await console.get_status(conn, agent.id),
        wait_alert_seconds=settings.handover.wait_alert_seconds,
        waiting=[AgentWaitingOut(**vars(item)) for item in await console.waiting_queue(conn)],
        mine=[AgentAssignedOut(**vars(item)) for item in await console.assigned_to(conn, agent.id)],
    )


@router.put("/status", response_model=AgentStatusOut)
async def set_status(body: AgentStatusIn, agent: Agent, conn: Conn) -> AgentStatusOut:
    """Set yourself Available or Away."""
    return AgentStatusOut(status=await console.set_status(conn, agent.id, body.status))


@router.get("/conversations/{conversation_id}", response_model=AgentConversationOut)
async def read(
    conversation_id: uuid.UUID, agent: Agent, conn: Conn, request: Request
) -> AgentConversationOut:
    """A waiting conversation or one of yours: transcript, sources used, notes."""
    box = await load_box(conn, settings_of(request))
    seen = await console.view(conn, box, conversation_id, agent.id)
    return AgentConversationOut(
        id=seen.id,
        title=seen.title,
        channel=seen.channel,
        state=seen.state,
        person=seen.person,
        reason=seen.reason,
        mine=seen.agent_id == agent.id,
        agent_name=seen.agent_name,
        notes=seen.notes,
        messages=[_message(m) for m in seen.messages],
        sources=[AgentSourceOut(**vars(s)) for s in seen.sources],
    )


@router.post("/conversations/{conversation_id}/accept", response_model=AgentStateOut)
async def accept(conversation_id: uuid.UUID, agent: Agent, conn: Conn) -> AgentStateOut:
    """Pick a waiting conversation; 409 `already_taken` when another agent was first."""
    return AgentStateOut(state=(await console.accept(conn, conversation_id, agent.id)).new)


@router.post("/conversations/{conversation_id}/reply", response_model=AgentMessageOut)
async def reply(
    conversation_id: uuid.UUID, body: AgentReplyIn, agent: Agent, conn: Conn, request: Request
) -> AgentMessageOut:
    """Send a reply to the person (only in a conversation you handle)."""
    box = await load_box(conn, settings_of(request))
    return _message(await console.reply(conn, box, conversation_id, agent.id, body.text))


@router.post("/conversations/{conversation_id}/return", response_model=AgentStateOut)
async def give_back(conversation_id: uuid.UUID, agent: Agent, conn: Conn) -> AgentStateOut:
    """Return the conversation to the assistant."""
    return AgentStateOut(state=(await console.give_back(conn, conversation_id, agent.id)).new)


@router.post("/conversations/{conversation_id}/close", response_model=AgentStateOut)
async def close(conversation_id: uuid.UUID, agent: Agent, conn: Conn) -> AgentStateOut:
    """Close the conversation (yours, or one waiting in the queue)."""
    return AgentStateOut(state=(await console.close(conn, conversation_id, agent.id)).new)


@router.put("/conversations/{conversation_id}/notes", response_model=AgentNotesOut)
async def save_notes(
    conversation_id: uuid.UUID, body: AgentNotesIn, agent: Agent, conn: Conn, request: Request
) -> AgentNotesOut:
    """Replace the conversation's shared notes (stored encrypted)."""
    box = await load_box(conn, settings_of(request))
    return AgentNotesOut(
        notes=await console.save_notes(conn, box, conversation_id, agent.id, body.notes)
    )


@router.post("/conversations/{conversation_id}/summary", response_model=AgentTextOut)
async def summary(
    conversation_id: uuid.UUID, agent: Agent, conn: Conn, request: Request
) -> AgentTextOut:
    """A short AI summary of the conversation."""
    gateway, profile, seen = await _for_model(request, conn, conversation_id, agent.id)
    return AgentTextOut(text=await console.summarise(gateway, profile, seen.messages))


@router.post("/conversations/{conversation_id}/suggest", response_model=AgentTextOut)
async def suggest(
    conversation_id: uuid.UUID, agent: Agent, conn: Conn, request: Request
) -> AgentTextOut:
    """A draft reply for the agent to edit; it is never sent by itself."""
    gateway, profile, seen = await _for_model(request, conn, conversation_id, agent.id)
    return AgentTextOut(text=await console.suggest_reply(gateway, profile, seen.messages))


async def _for_model(
    request: Request, conn: asyncpg.Connection, conversation_id: uuid.UUID, agent_id: uuid.UUID
) -> tuple[Gateway, Profile, console.AgentView]:
    """The conversation (checked first) and the default AI model profile to write with."""
    base: Settings = settings_of(request)
    box = await load_box(conn, base)
    seen = await console.view(conn, box, conversation_id, agent_id)
    settings = await load_runtime_settings(conn, base)
    pool: asyncpg.Pool = request.app.state.db

    async def on_usage(usage: Usage) -> None:
        async with pool.acquire() as usage_conn:
            await record_usage(usage_conn, usage)

    gateway = Gateway(
        await load_providers(conn), box, settings.models.chat_timeout_seconds, on_usage
    )
    return gateway, await load_profile(conn), seen
