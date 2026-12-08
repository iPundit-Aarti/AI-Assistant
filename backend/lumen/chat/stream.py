"""Streaming an answer to the browser (task 5.3, DESIGN §18.1): Server-Sent Events, the
answers being generated (for stop), and automatic titles.

The stream reads `start → status → token… → citations → done` (with `tool` events around
tool calls), or ends with `error`. Before `citations` may come `offer_human` (a handover
trigger offers a person) or `handover` (a person was asked for; task 10.2). Stop works
within this process: `lumen serve` runs the app in one process (DESIGN §21).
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
    Started,
    Status,
    ToolState,
    TurnContext,
    TurnEvent,
)
from lumen.errors import LumenError
from lumen.llm.types import ModelConfigError, ModelError, ModelUnavailable, TextDelta

log = structlog.get_logger(__name__)

TITLE_PROMPT = "title_v1.txt"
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
    `POST /api/conversations/{id}/stop` can end them."""

    def __init__(self) -> None:
        self._stops: dict[uuid.UUID, asyncio.Event] = {}

    def start(self, conversation_id: uuid.UUID) -> asyncio.Event:
        """Register an answer; its stop signal. AnswerRunning if one is already running."""
        if conversation_id in self._stops:
            raise AnswerRunning("An answer is already being written in this conversation.")
        stop = asyncio.Event()
        self._stops[conversation_id] = stop
        return stop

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
    if isinstance(event, Forwarded):
        return [sse("forwarded", {"message_id": str(event.message_id)})]
    if isinstance(event, HandoverOffered):
        return [sse("offer_human", {"reason": event.reason})]
    if isinstance(event, HandoverStarted):
        return [sse("handover", {"state": "waiting_for_agent", "reason": event.reason})]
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


def error_event(error: Exception) -> str:
    """The `error` event: a plain message, never details of the failure."""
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
    return sse("error", {"code": code, "text": text})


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
