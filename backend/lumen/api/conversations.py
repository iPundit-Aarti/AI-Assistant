"""Conversations API (task 5.3, DESIGN §18, §18.1): the person's own conversations, sending
a message (the answer streams back as Server-Sent Events), stop, regenerate, editing the
last question (pilot request 2026-12-14) and feedback; asking for a person and cancelling
(task 10.2).

Every route works only on the signed-in person's own conversations; anything else is
"not found" (§6.4, tested in the access leak suite, task 5.6). Message text is encrypted
with the `messages` data key and never logged. Files and images are uploaded to a
conversation and attached to a message by ID (task 5.4, §11).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Literal

import asyncpg
import structlog
from fastapi import APIRouter, Depends, FastAPI, File, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from lumen import audit
from lumen.access.principals import principals_for
from lumen.api.deps import SignedIn, db_connection, require_user, settings_of
from lumen.api.source_import import SourceActionCard
from lumen.auth.limits import RateLimit, take
from lumen.chat.answer import LOW_CONFIDENCE
from lumen.chat.files import (
    MAX_DOCUMENT_BYTES,
    MAX_FILES_PER_MESSAGE,
    FileTooBig,
    add_chat_file,
    check_attachable,
    remove_chat_file,
    remove_stored,
    stored_paths,
)
from lumen.chat.prompt import PageContext, load_persona
from lumen.chat.store import (
    ConversationRow,
    NothingToRegenerate,
    check_editable,
    create_conversation,
    delete_conversation,
    get_conversation,
    has_question,
    list_conversations,
    list_messages,
    set_feedback,
    update_conversation,
)
from lumen.chat.stream import (
    AnswerRunning,
    RunningAnswers,
    add_title,
    error_payload,
    event_for,
    sse,
)
from lumen.chat.turn import AnswerDone, TurnContext, run_turn
from lumen.chat.widget_settings import load_widget_chat
from lumen.config import Settings
from lumen.crypto.box import load_box
from lumen.db.session import user_session
from lumen.errors import LumenError
from lumen.handover import desk, triggers
from lumen.handover.console import handling_agent_name
from lumen.handover.leave import leave_message
from lumen.handover.states import NobodyAvailable
from lumen.llm.gateway import Gateway
from lumen.llm.store import load_profile, load_providers, record_usage
from lumen.llm.types import Usage
from lumen.plugins.registry import make_reranker, start_embedder
from lumen.plugins.types import Embedder, Reranker
from lumen.runtime_settings import load_runtime_settings
from lumen.tools.confirm import Confirmations

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/api", tags=["conversations"])

User = Annotated[SignedIn, Depends(require_user)]
Conn = Annotated[asyncpg.Connection, Depends(db_connection)]
AppSettings = Annotated[Settings, Depends(settings_of)]
MAX_MESSAGE_CHARACTERS = 20_000
# The page hint from the host page (task 7.1): a page or form name and a record ID.
MAX_PAGE_CHARACTERS = 200
MAX_RECORD_ID_CHARACTERS = 100
# The "leave a message" form (task 10.4).
MAX_LEFT_MESSAGE_CHARACTERS = 4000
Address = Annotated[str, Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]


class TooManyQuestions(LumenError):
    """The person asked more questions than `security.chat_per_minute` or
    `chat_per_hour` allow (task 11.2). Counted per person: behind the company portal's
    bridge every employee has the same address."""

    code = "too_many_questions"
    status = 429

    def __init__(self, seconds: int) -> None:
        super().__init__(
            f"You're asking very quickly. Please wait {seconds} seconds and ask again.",
            {"retry_after": seconds},
        )
        self.headers = {"Retry-After": str(seconds)}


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
    low_confidence: bool = False  # an answer below the threshold: the chat shows a hint
    feedback: int | None
    created_at: datetime
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    author_name: str | None = None  # an agent's reply: the agent's name (task 10.3)
    source_action: SourceActionCard | None = None


class HandoverInfo(BaseModel):
    """What the chat shows about talking to a person (task 10.4, DESIGN §17.2)."""

    waiting_since: datetime | None  # when the person asked, while they wait
    usual_wait_minutes: int | None  # "Usual wait about N minutes"; None without history
    wait_alert_seconds: int  # waiting longer than this: the message changes, form offered
    can_leave_message: bool  # the "leave a message" form can send its email
    contact_email: str | None  # prefilled in the form; None for a widget's visitor


class ToolConfirmOut(BaseModel):
    """A tool call waiting for the person's decision: `POST /api/tools/confirm/{call_id}`."""

    call_id: uuid.UUID
    name: str
    args: dict[str, Any]


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]
    agent_name: str | None = None  # with a person: who it is (task 10.3)
    handover: HandoverInfo | None = None  # task 10.4
    # An answer is being written now (pilot fix 2026-12-09, for polling callers).
    answering: bool = False
    # The last answer failed: the plain message to show; None after a new question.
    answer_error: str | None = None
    # A live tool call waiting for this person's Allow or Cancel (task 8.1), for callers
    # that poll instead of reading the stream's `confirm_tool` event.
    confirm_tool: ToolConfirmOut | None = None


class NewConversation(BaseModel):
    remember: bool = True


class ConversationChange(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    remember: bool | None = None


class PageContextIn(BaseModel):
    """What the host page says the person is looking at (the widget's `setContext`, task
    7.1): a hint for the search only. It grants nothing and is never trusted."""

    model_config = ConfigDict(extra="forbid")

    page: str | None = Field(default=None, max_length=MAX_PAGE_CHARACTERS)
    record_id: str | None = Field(default=None, max_length=MAX_RECORD_ID_CHARACTERS)


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARACTERS)
    file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_FILES_PER_MESSAGE)
    context: PageContextIn | None = None
    # False: answer 202 at once and write the answer in the background; the caller polls
    # GET /api/conversations/{id} (`answering`, `answer_error`). For server-to-server
    # callers that can't hold a long request (pilot fix 2026-12-09). Left out: stream.
    wait: bool | None = None

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("the message is empty")
        return value


class EditedQuestion(BaseModel):
    """The new text of the person's last question (the Edit button)."""

    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARACTERS)
    # As in NewMessage: False answers 202 at once and the caller polls; left out: stream.
    wait: bool | None = None

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("the message is empty")
        return value


class AnswerStarted(BaseModel):
    """`wait: false`: the answer is being written; poll the conversation for it."""

    conversation_id: uuid.UUID
    answering: bool = True


class ChatFileOut(BaseModel):
    id: uuid.UUID
    name: str
    mime_type: str
    size_bytes: int
    kind: str  # image | document
    status: str


class FeedbackIn(BaseModel):
    value: Literal[1, -1]
    note: str | None = Field(default=None, max_length=1000)


class FeedbackOut(BaseModel):
    """After a thumbs-down the thumbs-down trigger may offer a person (task 10.2)."""

    offer_human: str | None = None  # the reason, when a person is offered
    state: str  # the conversation's state afterwards (waiting_for_agent with handover.auto)


class HandoverOut(BaseModel):
    """The conversation's state after asking for or cancelling a person, or leaving a
    message. `nobody_available`: asking found nobody who can join now (outside business
    hours, or no agent Available, task 10.4); the person stays with the assistant and the
    chat offers the "leave a message" form (when `info.can_leave_message`)."""

    state: str
    nobody_available: Literal["outside_hours", "no_agent"] | None = None
    info: HandoverInfo


class LeaveMessageIn(BaseModel):
    """The "leave a message" form (task 10.4): where support should answer, and the
    message."""

    model_config = ConfigDict(extra="forbid")

    email: Address
    message: str = Field(min_length=1, max_length=MAX_LEFT_MESSAGE_CHARACTERS)

    @field_validator("message")
    @classmethod
    def _words(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("write a message")
        return value


async def handover_info(
    conn: asyncpg.Connection, settings: Settings, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> HandoverInfo:
    """The waiting information and the form's set-up for this conversation."""
    person = await conn.fetchrow("SELECT email, kind FROM users WHERE id = $1", user_id)
    visitor = person is None or person["kind"] == "anonymous"
    return HandoverInfo(
        waiting_since=await desk.waiting_since(conn, conversation_id),
        usual_wait_minutes=await desk.usual_wait_minutes(conn),
        wait_alert_seconds=settings.handover.wait_alert_seconds,
        can_leave_message=await desk.can_leave_message(conn, settings.handover),
        contact_email=None if visitor else str(person["email"]),
    )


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
    """Start a conversation in the web app, or in a widget (a widget session, task 7.2)."""
    if user.kind == "widget":
        conversation_id = await create_conversation(
            conn, user.id, channel="widget", widget_id=user.widget_id
        )
    else:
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
    settings = await load_runtime_settings(conn, settings_of(request))
    box = await load_box(conn, settings)
    running = _running(request)
    # Read before the messages: an answer that ends in between is then already saved.
    answering = running.is_running(conversation_id)
    principals = await principals_for(conn, user.id)
    async with user_session(conn, sorted(principals), user.id):
        messages = await list_messages(conn, box, conversation_id)
    confirmations: Confirmations = request.app.state.tool_confirmations
    pending = confirmations.pending_for(conversation_id, user.id)
    return ConversationDetail(
        **_out(row).model_dump(),
        agent_name=await handling_agent_name(conn, conversation_id),
        handover=await handover_info(conn, settings, conversation_id, user.id),
        answering=answering,
        answer_error=None if answering else running.last_error(conversation_id),
        confirm_tool=(
            ToolConfirmOut(call_id=pending.call_id, name=pending.name, args=pending.arguments)
            if pending is not None
            else None
        ),
        messages=[
            MessageOut(
                id=m.id,
                role=m.role,
                text=m.text,
                citations=m.citations,
                confidence=m.confidence,
                low_confidence=m.confidence is not None and m.confidence < LOW_CONFIDENCE,
                feedback=m.feedback,
                created_at=m.created_at,
                attachments=m.attachments,
                author_name=m.author_name,
                source_action=(
                    SourceActionCard.model_validate(m.source_action)
                    if user.is_admin and m.source_action
                    else None
                ),
            )
            for m in messages
            if not m.source_action_id or user.is_admin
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
async def delete(conversation_id: uuid.UUID, request: Request, user: User, conn: Conn) -> Response:
    """Delete the conversation, its messages and its files (audited without content)."""
    await get_conversation(conn, conversation_id, user.id)
    async with conn.transaction():
        paths = await stored_paths(conn, conversation_id, user.id)
        await delete_conversation(conn, conversation_id, user.id)
        await audit.write(
            conn, user.id, "conversation.delete", target=f"conversation:{conversation_id}"
        )
    await asyncio.to_thread(remove_stored, settings_of(request), paths)
    return Response(status_code=204)


# --- Files and images ------------------------------------------------------------------------


@router.post("/conversations/{conversation_id}/files", response_model=ChatFileOut, status_code=201)
async def add_file(
    conversation_id: uuid.UUID,
    request: Request,
    user: User,
    conn: Conn,
    file: Annotated[UploadFile, File(description="An image or a document, for this chat.")],
) -> ChatFileOut:
    """Upload a file or image to the conversation; attach it to a message by its ID. A
    document is read, screened for personal data and made searchable in this conversation
    only (§11)."""
    await get_conversation(conn, conversation_id, user.id)
    data = await file.read(MAX_DOCUMENT_BYTES + 1)
    if len(data) > MAX_DOCUMENT_BYTES:
        raise FileTooBig(f"Files can be at most {MAX_DOCUMENT_BYTES // (1024 * 1024)} MB.")
    app: FastAPI = request.app
    settings = await load_runtime_settings(conn, app.state.settings)
    box = await load_box(conn, app.state.settings)
    embedder, _ = await _search_models(app, settings)
    async with conn.transaction():
        info, findings = await add_chat_file(
            conn,
            settings=settings,
            box=box,
            embedder=embedder,
            conversation_id=conversation_id,
            user_id=user.id,
            name=file.filename or "file",
            data=data,
        )
        await audit.write(
            conn,
            user.id,
            "chat_file.add",
            target=f"conversation:{conversation_id}",
            details={
                "kind": info.kind,
                "mime": info.mime_type,
                "size_bytes": info.size_bytes,
                "personal_data": findings,
            },
        )
    return ChatFileOut(
        id=info.id,
        name=info.name,
        mime_type=info.mime_type,
        size_bytes=info.size_bytes,
        kind=info.kind,
        status=info.status,
    )


@router.delete("/conversations/{conversation_id}/files/{file_id}", status_code=204)
async def delete_file(
    conversation_id: uuid.UUID, file_id: uuid.UUID, request: Request, user: User, conn: Conn
) -> Response:
    """Remove an owned file from a conversation and delete its stored original."""
    await get_conversation(conn, conversation_id, user.id)
    path = await remove_chat_file(conn, conversation_id, user.id, file_id)
    async with conn.transaction():
        await audit.write(
            conn,
            user.id,
            "chat_file.remove",
            target=f"conversation:{conversation_id}",
            details={"file_id": str(file_id)},
        )
    await asyncio.to_thread(remove_stored, settings_of(request), [path])
    return Response(status_code=204)


# --- Answering -------------------------------------------------------------------------------


@router.post(
    "/conversations/{conversation_id}/messages",
    responses={202: {"model": AnswerStarted, "description": "`wait: false`: answer started"}},
)
async def send(
    conversation_id: uuid.UUID, body: NewMessage, request: Request, user: User, conn: Conn
) -> Response:
    """Send a message; the answer streams back as Server-Sent Events (§18.1). With
    `wait: false`, answers 202 at once instead; poll the conversation for the answer."""
    await get_conversation(conn, conversation_id, user.id)
    await check_attachable(conn, conversation_id, user.id, body.file_ids)
    page = PageContext(**body.context.model_dump()) if body.context else None
    events = _start_answer(
        request,
        user,
        conversation_id,
        body.text,
        regenerate=False,
        file_ids=body.file_ids,
        page=page,
    )
    if body.wait is False:
        started = AnswerStarted(conversation_id=conversation_id)
        return JSONResponse(started.model_dump(mode="json"), status_code=202)
    return _event_stream(events)


@router.post("/conversations/{conversation_id}/regenerate")
async def regenerate(
    conversation_id: uuid.UUID, request: Request, user: User, conn: Conn
) -> StreamingResponse:
    """Replace the last answer with a new answer to the same question (streamed)."""
    await get_conversation(conn, conversation_id, user.id)
    if not await has_question(conn, conversation_id):
        raise NothingToRegenerate("There is no question to answer again.")
    return _event_stream(_start_answer(request, user, conversation_id, "", regenerate=True))


@router.post(
    "/conversations/{conversation_id}/edit",
    responses={202: {"model": AnswerStarted, "description": "`wait: false`: answer started"}},
)
async def edit_last(
    conversation_id: uuid.UUID, body: EditedQuestion, request: Request, user: User, conn: Conn
) -> Response:
    """Edit the person's last question and answer it again (pilot request 2026-12-14):
    its text is replaced, the answers after it are removed, and the new answer streams
    back as for a new message (or 202 with `wait: false`). Its files stay attached. 409
    while an answer is being written, while a person from support is asked for or
    answering, or when a person's reply came after the question."""
    conversation = await get_conversation(conn, conversation_id, user.id)
    if _running(request).is_running(conversation_id):
        raise AnswerRunning("An answer is already being written in this conversation.")
    await check_editable(conn, conversation)
    events = _start_answer(request, user, conversation_id, body.text, regenerate=True, edited=True)
    if body.wait is False:
        started = AnswerStarted(conversation_id=conversation_id)
        return JSONResponse(started.model_dump(mode="json"), status_code=202)
    return _event_stream(events)


@router.post("/conversations/{conversation_id}/stop", response_model=Stopped)
async def stop(conversation_id: uuid.UUID, request: Request, user: User, conn: Conn) -> Stopped:
    """Stop the answer being written; `stopped` is false if none was running."""
    await get_conversation(conn, conversation_id, user.id)
    return Stopped(stopped=_running(request).stop(conversation_id))


@router.post("/messages/{message_id}/feedback", response_model=FeedbackOut)
async def feedback(
    message_id: uuid.UUID, body: FeedbackIn, user: User, conn: Conn, settings: AppSettings
) -> FeedbackOut:
    """Thumbs up or down on an answer in the person's own conversation. After a
    thumbs-down, `offer_human` says when the thumbs-down trigger offers a person."""
    conversation_id = await set_feedback(conn, message_id, user.id, body.value, body.note)
    outcome = None
    if body.value == -1:
        runtime = await load_runtime_settings(conn, settings)  # the portal's handover page
        outcome = await triggers.after_feedback(conn, runtime.handover, conversation_id)
    state = await conn.fetchval("SELECT state FROM conversations WHERE id = $1", conversation_id)
    return FeedbackOut(
        offer_human=outcome.reason if outcome and not outcome.started else None, state=state
    )


# --- Asking for a person (task 10.2, §15.1) -------------------------------------------------


@router.post("/conversations/{conversation_id}/handover", response_model=HandoverOut)
async def ask_for_person(
    conversation_id: uuid.UUID, user: User, conn: Conn, settings: AppSettings
) -> HandoverOut:
    """Ask for a person (the "Talk to a person" button or an accepted offer):
    `bot → waiting_for_agent`. 409 when handover is off here or the conversation isn't
    with the assistant. When nobody can join now (task 10.4), the state stays `bot` and
    `nobody_available` says why."""
    await get_conversation(conn, conversation_id, user.id)
    runtime = await load_runtime_settings(conn, settings)
    try:
        change = await triggers.request(conn, runtime.handover, conversation_id, user.id)
    except NobodyAvailable as nobody:
        return HandoverOut(
            state=await _state(conn, conversation_id),
            nobody_available=nobody.reason,
            info=await handover_info(conn, runtime, conversation_id, user.id),
        )
    return HandoverOut(
        state=change.new, info=await handover_info(conn, runtime, conversation_id, user.id)
    )


@router.post("/conversations/{conversation_id}/handover/cancel", response_model=HandoverOut)
async def cancel_person(
    conversation_id: uuid.UUID, user: User, conn: Conn, settings: AppSettings
) -> HandoverOut:
    """Stop waiting for a person: `waiting_for_agent → bot`. 409 when not waiting."""
    await get_conversation(conn, conversation_id, user.id)
    change = await triggers.cancel(conn, conversation_id, user.id)
    runtime = await load_runtime_settings(conn, settings)
    return HandoverOut(
        state=change.new, info=await handover_info(conn, runtime, conversation_id, user.id)
    )


@router.post("/conversations/{conversation_id}/handover/message", response_model=HandoverOut)
async def leave_a_message(
    conversation_id: uuid.UUID,
    body: LeaveMessageIn,
    user: User,
    conn: Conn,
    settings: AppSettings,
) -> HandoverOut:
    """The "leave a message" form (task 10.4, §15.3): email the message to the support
    address, `Reply-To` the given email. A person who was waiting goes back to the
    assistant. 409 when the form isn't set up or a person is already answering, 429 after
    too many messages, 502 when the email server refuses (nothing changes then)."""
    await get_conversation(conn, conversation_id, user.id)
    runtime = await load_runtime_settings(conn, settings)
    state = await leave_message(conn, runtime, conversation_id, user.id, body.email, body.message)
    return HandoverOut(
        state=state, info=await handover_info(conn, runtime, conversation_id, user.id)
    )


async def _state(conn: asyncpg.Connection, conversation_id: uuid.UUID) -> str:
    state: str = await conn.fetchval(
        "SELECT state FROM conversations WHERE id = $1", conversation_id
    )
    return state


def _start_answer(
    request: Request,
    user: SignedIn,
    conversation_id: uuid.UUID,
    text: str,
    *,
    regenerate: bool,
    edited: bool = False,
    file_ids: list[uuid.UUID] | None = None,
    page: PageContext | None = None,
) -> asyncio.Queue[str | None]:
    """Start writing the answer in a background task; its SSE chunks arrive on the
    returned queue, ended by None. The task doesn't depend on anyone reading the queue:
    if the caller disconnects, the answer is still finished and saved (pilot fix
    2026-12-09). 409 at once if an answer is already running in the conversation."""
    running = _running(request)
    stop_signal = running.start(conversation_id)  # 409 if an answer is already running
    # Questions, asking again and edits count; reading the conversation doesn't (task 11.2).
    limits: list[RateLimit] = request.app.state.chat_limits
    wait = take(limits, f"user:{user.id}")
    if wait:
        running.finish(conversation_id, stop_signal)
        raise TooManyQuestions(wait)
    app: FastAPI = request.app
    chunks: asyncio.Queue[str | None] = asyncio.Queue()

    async def answer() -> None:
        done: AnswerDone | None = None
        try:
            pool: asyncpg.Pool = app.state.db
            async with pool.acquire() as conn:
                try:
                    ctx = await turn_context(app, conn, user.widget_id)
                    async for event in run_turn(
                        conn,
                        ctx,
                        conversation_id,
                        user.id,
                        text,
                        stop=stop_signal,
                        regenerate=regenerate,
                        edited=edited,
                        file_ids=file_ids or (),
                        page=page,
                    ):
                        for chunk in event_for(event):
                            chunks.put_nowait(chunk)
                        if isinstance(event, AnswerDone):
                            done = event
                    # The answer has ended: the next question may start now, while the
                    # helper model writes the title (slow on a local model; 2.9 Check).
                    running.finish(conversation_id, stop_signal)
                    if done is not None and not done.stopped and not regenerate:
                        await add_title(conn, ctx, conversation_id, text, done.text)
                except Exception as error:  # noqa: BLE001 (ends the stream with an error event)
                    log.warning("answer_failed", error=type(error).__name__)
                    if done is None:  # the answer itself failed, not its title
                        payload = error_payload(error)
                        running.fail(conversation_id, payload["text"])
                        chunks.put_nowait(sse("error", payload))
        finally:
            running.finish(conversation_id, stop_signal)
            chunks.put_nowait(None)

    running.keep(asyncio.create_task(answer()))
    return chunks


def _event_stream(chunks: asyncio.Queue[str | None]) -> StreamingResponse:
    """The answer's chunks as Server-Sent Events. Closing the connection only stops the
    reading; the answer goes on (see `_start_answer`)."""

    async def body() -> AsyncIterator[str]:
        while (chunk := await chunks.get()) is not None:
            yield chunk

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- What a turn needs -----------------------------------------------------------------------


async def turn_context(
    app: FastAPI, conn: asyncpg.Connection, widget_id: uuid.UUID | None = None
) -> TurnContext:
    """Settings, models and keys for one answer. In a widget, its AI model profile if it
    has one (task 7.3), else the default profile."""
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
        profile=await load_profile(conn, await _widget_profile(conn, widget_id)),
        box=box,
        embedder=embedder,
        reranker=reranker,
        persona=await load_persona(conn),
        admin_db=app.state.admin_db,  # only lookup_person_record uses it, after its checks
        confirmations=app.state.tool_confirmations,  # tool calls waiting for Allow (8.1)
    )


async def _widget_profile(conn: asyncpg.Connection, widget_id: uuid.UUID | None) -> str | None:
    """The name of the widget's own AI model profile, or None (the default profile)."""
    if widget_id is None:
        return None
    widget = await load_widget_chat(conn, widget_id)
    return widget.model_profile if widget else None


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
