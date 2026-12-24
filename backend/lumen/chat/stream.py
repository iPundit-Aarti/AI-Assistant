"""Streaming an answer to the browser (task 5.3, DESIGN §18.1): Server-Sent Events, the
answers being generated (for stop), and automatic titles.

The stream reads `start → status → token… → citations → done` (with `tool` events around
tool calls, and `confirm_tool` when a live tool call waits for the person's Allow, task
8.1; a cancelled call's `tool` state is `cancelled`), or ends with `error`. Before
`citations` may come `offer_human` (a handover trigger offers a person) or `handover` (a
person was asked for; task 10.2). After `done` may come `search_elsewhere` (Search link
sources the person may open in their browser, pilot 2026-12-24). Stop works within this
process: `lumen serve` runs the app in one process (DESIGN §21). The answer is written
by a background task, so it is finished and saved even if the caller disconnects (pilot
fix 2026-12-09, for server-to-server callers that can't hold a long request).
"""

from __future__ import annotations

import asyncio
import json
import string
import uuid
from typing import Any

import asyncpg
import structlog
from pydantic import BaseModel, Field

from lumen.chat.prompt import load_prompt
from lumen.chat.store import needs_title, set_title_if_missing
from lumen.chat.turn import (
    AnswerDone,
    Forwarded,
    HandoverOffered,
    HandoverStarted,
    SearchElsewhere,
    Started,
    Status,
    ToolConfirm,
    ToolState,
    TurnContext,
    TurnEvent,
)
from lumen.errors import LumenError
from lumen.llm.types import ModelConfigError, ModelError, ModelUnavailable, TextDelta

log = structlog.get_logger(__name__)

TITLE_PROMPT = "title_v1.txt"
# Failed answers whose message is kept for polling (the newest; older ones are forgotten).
MAX_ERRORS = 1000
TITLE_CHARACTERS = 80


def sse(event: str, data: Any) -> str:
    """One Server-Sent Event."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


class AnswerRunning(LumenError):
    """An answer is already being written in this conversation."""

    code = "conflict"
    status = 409


class RunningAnswers:
    """The answers being generated in this process, one per conversation, so
    `POST /api/conversations/{id}/stop` can end them, `GET /api/conversations/{id}` can say
    one is being written, and a failed answer's message can be read by polling (pilot fix
    2026-12-09: answers go on after the caller disconnects). The background tasks are kept
    here so they aren't garbage-collected and can be cancelled when the app stops."""

    def __init__(self) -> None:
        self._stops: dict[uuid.UUID, asyncio.Event] = {}
        self._errors: dict[uuid.UUID, str] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    def start(self, conversation_id: uuid.UUID) -> asyncio.Event:
        """Register an answer; its stop signal. AnswerRunning if one is already running.
        Forgets the conversation's last failure."""
        if conversation_id in self._stops:
            raise AnswerRunning("An answer is already being written in this conversation.")
        stop = asyncio.Event()
        self._stops[conversation_id] = stop
        self._errors.pop(conversation_id, None)
        return stop

    def is_running(self, conversation_id: uuid.UUID) -> bool:
        """True while an answer is being written in the conversation."""
        return conversation_id in self._stops

    def fail(self, conversation_id: uuid.UUID, text: str) -> None:
        """Remember the plain message of a failed answer (the newest MAX_ERRORS only)."""
        self._errors.pop(conversation_id, None)
        self._errors[conversation_id] = text
        while len(self._errors) > MAX_ERRORS:
            self._errors.pop(next(iter(self._errors)))

    def last_error(self, conversation_id: uuid.UUID) -> str | None:
        """The message of the conversation's last failed answer, or None."""
        return self._errors.get(conversation_id)

    def keep(self, task: asyncio.Task[None]) -> None:
        """Hold a background answer until it ends."""
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def cancel_all(self) -> None:
        """Cancel the answers still running (the app is stopping) and wait for them."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def stop(self, conversation_id: uuid.UUID) -> bool:
        """Ask the running answer to stop; False if none is running."""
        stop = self._stops.get(conversation_id)
        if stop is None:
            return False
        stop.set()
        return True

    def finish(self, conversation_id: uuid.UUID, stop: asyncio.Event) -> None:
        """The answer with this stop signal has ended (finished, stopped or failed). Only
        that answer is removed: by then the person may already have started the next one
        in the same conversation (the title is written after the answer has ended)."""
        if self._stops.get(conversation_id) is stop:
            del self._stops[conversation_id]


def event_for(event: TurnEvent) -> list[str]:
    """The SSE events for one turn event."""
    if isinstance(event, Started):
        return [sse("start", {"message_id": str(event.message_id), "model": event.model})]
    if isinstance(event, Status):
        return [sse("status", {"text": event.text})]
    if isinstance(event, TextDelta):
        return [sse("token", {"text": event.text})]
    if isinstance(event, ToolState):
        return [sse("tool", {"call_id": event.call_id, "name": event.name, "state": event.state})]
    if isinstance(event, ToolConfirm):
        return [
            sse(
                "confirm_tool",
                {"call_id": str(event.call_id), "name": event.name, "args": event.arguments},
            )
        ]
    if isinstance(event, Forwarded):
        return [sse("forwarded", {"message_id": str(event.message_id)})]
    if isinstance(event, HandoverOffered):
        return [sse("offer_human", {"reason": event.reason})]
    if isinstance(event, HandoverStarted):
        return [sse("handover", {"state": "waiting_for_agent", "reason": event.reason})]
    if isinstance(event, SearchElsewhere):
        return [
            sse(
                "search_elsewhere",
                {
                    "offer_id": event.offer_id,
                    "prominent": event.prominent,
                    "query": event.query,
                    "warning": event.warning,
                    "sources": event.sources,
                },
            )
        ]
    done: AnswerDone = event
    return [
        sse("citations", done.citations),
        sse(
            "done",
            {
                "message_id": str(done.message_id),
                "text": done.text,
                "confidence": round(done.confidence, 3),
                "low_confidence": done.low_confidence,
                "stopped": done.stopped,
            },
        ),
    ]


def error_payload(error: Exception) -> dict[str, str]:
    """`{"code", "text"}` of the `error` event for a failed answer: a plain message, never
    details of the failure."""
    if isinstance(error, ModelUnavailable):
        code, text = error.code, "The AI model didn't respond. Please try again."
    elif isinstance(error, ModelConfigError):
        code, text = error.code, "No AI model is set up yet. Please ask an administrator."
    elif isinstance(error, ModelError):
        code, text = error.code, "The AI model couldn't answer. Please try again."
    elif isinstance(error, LumenError):
        code, text = error.code, str(error) or "Something went wrong. Please try again."
    else:
        code, text = "internal_error", "Something went wrong. Please try again."
    return {"code": code, "text": text}


class Title(BaseModel):
    """The helper model's title for a conversation."""

    title: str = Field(min_length=1)


async def add_title(
    conn: asyncpg.Connection,
    ctx: TurnContext,
    conversation_id: uuid.UUID,
    question: str,
    answer: str,
) -> None:
    """After the first answer, name the conversation with the helper model. Failures are
    ignored: the conversation keeps no title and the next answer tries again."""
    if not await needs_title(conn, conversation_id):
        return
    prompt = string.Template(load_prompt(TITLE_PROMPT)).safe_substitute(
        question=question[:2000], answer=answer[:2000]
    )
    try:
        result = await ctx.gateway.complete_json(ctx.profile, prompt, Title)
    except ModelError as error:
        log.warning("title_failed", error=error.code)
        return
    title = " ".join(result.title.split()).strip(" .\"'")[:TITLE_CHARACTERS]
    if title:
        await set_title_if_missing(conn, conversation_id, title)
