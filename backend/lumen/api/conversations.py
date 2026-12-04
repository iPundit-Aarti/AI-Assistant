"""Conversations API (task 5.3, DESIGN §18, §18.1): the person's own conversations, sending
a message (the answer streams back as Server-Sent Events), stop, regenerate and feedback.

Every route works only on the signed-in person's own conversations; anything else is
"not found" (§6.4, tested in the access leak suite, task 5.6). Message text is encrypted
with the `messages` data key and never logged.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Literal

import asyncpg
import structlog
from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from lumen import audit
from lumen.api.deps import SignedIn, db_connection, require_user, settings_of
from lumen.chat.prompt import load_persona
from lumen.chat.store import (
    ConversationRow,
    NothingToRegenerate,
    create_conversation,
    delete_conversation,
    get_conversation,
    has_question,
    list_conversations,
    list_messages,
    set_feedback,
    update_conversation,
)
from lumen.chat.stream import RunningAnswers, add_title, error_event, event_for
from lumen.chat.turn import AnswerDone, TurnContext, run_turn
from lumen.config import Settings
from lumen.crypto.box import load_box
from lumen.llm.gateway import Gateway
from lumen.llm.store import load_profile, load_providers, record_usage
from lumen.llm.types import Usage
from lumen.plugins.registry import make_reranker, start_embedder
from lumen.plugins.types import Embedder, Reranker
from lumen.runtime_settings import load_runtime_settings

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/api", tags=["conversations"])

User = Annotated[SignedIn, Depends(require_user)]
Conn = Annotated[asyncpg.Connection, Depends(db_connection)]
MAX_MESSAGE_CHARACTERS = 20_000


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str | None
    channel: str
    state: str
    remember: bool
    started_at: datetime
    last_message_at: datetime


class MessageOut(BaseModel):
    id: uuid.UUID
    role: str
    text: str
    citations: list[dict[str, Any]]
    confidence: float | None
    feedback: int | None
    created_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]


class NewConversation(BaseModel):
    remember: bool = True


class ConversationChange(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    remember: bool | None = None


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARACTERS)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("the message is empty")
        return value


class FeedbackIn(BaseModel):
    value: Literal[1, -1]
    note: str | None = Field(default=None, max_length=1000)


class Stopped(BaseModel):
    stopped: bool


def _out(row: ConversationRow) -> ConversationOut:
    return ConversationOut(
        id=row.id,
        title=row.title,
        channel=row.channel,
        state=row.state,
        remember=row.remember,
        started_at=row.started_at,
        last_message_at=row.last_message_at,
    )


def _running(request: Request) -> RunningAnswers:
    running: RunningAnswers = request.app.state.running_answers
    return running


# --- Conversations ---------------------------------------------------------------------------


@router.get("/conversations", response_model=list[ConversationOut])
async def list_mine(user: User, conn: Conn, limit: int = 50) -> list[ConversationOut]:
    """The person's conversations, the most recent message first."""
    rows = await list_conversations(conn, user.id, limit=max(1, min(limit, 200)))
    return [_out(row) for row in rows]


@router.post("/conversations", response_model=ConversationOut, status_code=201)
async def start(body: NewConversation, user: User, conn: Conn) -> ConversationOut:
    """Start a conversation in the web app."""
    conversation_id = await create_conversation(conn, user.id, channel="app")
    if not body.remember:
        await update_conversation(conn, conversation_id, user.id, remember=False)
    return _out(await get_conversation(conn, conversation_id, user.id))


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def read(
    conversation_id: uuid.UUID, request: Request, user: User, conn: Conn
) -> ConversationDetail:
    """One of the person's conversations with its messages."""
    row = await get_conversation(conn, conversation_id, user.id)
    box = await load_box(conn, settings_of(request))
    messages = await list_messages(conn, box, conversation_id)
    return ConversationDetail(
        **_out(row).model_dump(),
        messages=[
            MessageOut(
                id=m.id,
                role=m.role,
                text=m.text,
                citations=m.citations,
                confidence=m.confidence,
                feedback=m.feedback,
                created_at=m.created_at,
            )
            for m in messages
        ],
    )


@router.patch("/conversations/{conversation_id}", response_model=ConversationOut)
async def change(
    conversation_id: uuid.UUID, body: ConversationChange, user: User, conn: Conn
) -> ConversationOut:
    """Rename the conversation or switch its memory on or off."""
    row = await update_conversation(
        conn, conversation_id, user.id, title=body.title, remember=body.remember
    )
    return _out(row)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete(conversation_id: uuid.UUID, user: User, conn: Conn) -> Response:
    """Delete the conversation and its messages (audited without content)."""
    async with conn.transaction():
        await delete_conversation(conn, conversation_id, user.id)
        await audit.write(
            conn, user.id, "conversation.delete", target=f"conversation:{conversation_id}"
        )
    return Response(status_code=204)


# --- Answering -------------------------------------------------------------------------------


@router.post("/conversations/{conversation_id}/messages")
async def send(
    conversation_id: uuid.UUID, body: NewMessage, request: Request, user: User, conn: Conn
) -> StreamingResponse:
    """Send a message; the answer streams back as Server-Sent Events (§18.1)."""
    await get_conversation(conn, conversation_id, user.id)
    return _stream(request, user, conversation_id, body.text, regenerate=False)


@router.post("/conversations/{conversation_id}/regenerate")
async def regenerate(
    conversation_id: uuid.UUID, request: Request, user: User, conn: Conn
) -> StreamingResponse:
    """Replace the last answer with a new answer to the same question (streamed)."""
    await get_conversation(conn, conversation_id, user.id)
    if not await has_question(conn, conversation_id):
        raise NothingToRegenerate("There is no question to answer again.")
    return _stream(request, user, conversation_id, "", regenerate=True)


@router.post("/conversations/{conversation_id}/stop", response_model=Stopped)
async def stop(conversation_id: uuid.UUID, request: Request, user: User, conn: Conn) -> Stopped:
    """Stop the answer being written; `stopped` is false if none was running."""
    await get_conversation(conn, conversation_id, user.id)
    return Stopped(stopped=_running(request).stop(conversation_id))


@router.post("/messages/{message_id}/feedback", status_code=204)
async def feedback(message_id: uuid.UUID, body: FeedbackIn, user: User, conn: Conn) -> Response:
    """Thumbs up or down on an answer in the person's own conversation."""
    await set_feedback(conn, message_id, user.id, body.value, body.note)
    return Response(status_code=204)


def _stream(
    request: Request,
    user: SignedIn,
    conversation_id: uuid.UUID,
    text: str,
    *,
    regenerate: bool,
) -> StreamingResponse:
    running = _running(request)
    stop_signal = running.start(conversation_id)  # 409 if an answer is already running
    app: FastAPI = request.app

    async def body() -> AsyncIterator[str]:
        try:
            pool: asyncpg.Pool = app.state.db
            async with pool.acquire() as conn:
                try:
                    ctx = await turn_context(app, conn)
                    done: AnswerDone | None = None
                    async for event in run_turn(
                        conn,
                        ctx,
                        conversation_id,
                        user.id,
                        text,
                        stop=stop_signal,
                        regenerate=regenerate,
                    ):
                        for chunk in event_for(event):
                            yield chunk
                        if isinstance(event, AnswerDone):
                            done = event
                    if done is not None and not done.stopped and not regenerate:
                        await add_title(conn, ctx, conversation_id, text, done.text)
                except Exception as error:  # noqa: BLE001 (ends the stream with an error event)
                    log.warning("answer_failed", error=type(error).__name__)
                    yield error_event(error)
        finally:
            running.finish(conversation_id)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- What a turn needs -----------------------------------------------------------------------


async def turn_context(app: FastAPI, conn: asyncpg.Connection) -> TurnContext:
    """Settings, models and keys for one answer."""
    base: Settings = app.state.settings
    settings = await load_runtime_settings(conn, base)
    box = await load_box(conn, base)
    pool: asyncpg.Pool = app.state.db

    async def on_usage(usage: Usage) -> None:
        async with pool.acquire() as usage_conn:
            await record_usage(usage_conn, usage)

    gateway = Gateway(
        await load_providers(conn), box, settings.models.chat_timeout_seconds, on_usage
    )
    embedder, reranker = await _search_models(app, settings)
    return TurnContext(
        settings=settings,
        gateway=gateway,
        profile=await load_profile(conn),
        box=box,
        embedder=embedder,
        reranker=reranker,
        persona=await load_persona(conn),
    )


async def _search_models(app: FastAPI, settings: Settings) -> tuple[Embedder, Reranker]:
    """The embedder and reranker, loaded once per process (loading a model is slow)."""
    search = settings.search
    key = (search.embedder, search.embedding_model, search.reranker, search.reranker_model)
    cache: dict[tuple[str, ...], tuple[Embedder, Reranker]] = app.state.search_models
    lock: asyncio.Lock = app.state.search_models_lock
    async with lock:
        if key not in cache:
            embedder = await asyncio.to_thread(start_embedder, settings)
            cache[key] = (embedder, make_reranker(settings))
        return cache[key]
