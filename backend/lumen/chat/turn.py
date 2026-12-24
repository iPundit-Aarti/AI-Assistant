"""Answering a message (task 5.2, DESIGN §10.1): one turn, steps 1-10.

```
1. Who is this?              principals of the user; their own conversation only
2. Is a person handling it?  state with_agent → forward to the agent (hook), stop
3. Attachments               images to a model that takes them, else their text as
                             sources; documents are searched in step 5 (task 5.4)
4. Understand the question   helper model: {search_query, needs_search, wants_person_data,
                             wants_human}; if it fails, search the question as written
5. Search, memories, tools   hybrid search if needed; memories (task 9.2);
                             tools allowed for the person: search_knowledge, the
                             personal-data tools (task 5.5) and live tools (8.1); a
                             model without tools gets the person's own records
                             directly when they ask for them
6. Rerank                    best sources that fit the budget
7. Build the prompt          system rules + memories + sources + history + question
8. Stream the answer         text → caller; run tool calls (max 4 rounds)
9. Check the answer          remove invalid citations; compute confidence
10. Save and follow up       message (encrypted), trace, audit; handover triggers (task
                             10.2: offer a person, or ask for one with `handover.auto`);
                             `extract_memories` queued (task 9.2)
```

`run_turn` yields `Started` (the new answer's ID and model), `Status`, `TextDelta` events
while the model answers (`ToolState` around tool calls; `ToolConfirm` before a live tool
call that needs the person's Allow, task 8.1), then one `AnswerDone` with the
cleaned text (invalid citations removed), the citations and the confidence; or one
`Forwarded` when a person is handling the conversation. After `AnswerDone` may come
`SearchElsewhere` when the person may use Search link sources (pilot 2026-12-24, never
for personal questions). Just before `AnswerDone` comes
`HandoverOffered` when a trigger offers a person, or `HandoverStarted` when one was asked
for (the `request_human` tool, or a trigger with `handover.auto` on). Setting `stop` ends
the model call at once (task 5.3); what was streamed so far is saved. With `regenerate`,
the last answer is replaced by a new answer to the same question. Run it on a
`lumen_app` connection. Logs and the audit log never hold message text (AGENTS §2 rule 6).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import html
import json
import string
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Sequence
from dataclasses import dataclass, replace
from typing import Any

import asyncpg
import structlog
from pydantic import BaseModel

from lumen import audit
from lumen.access.principals import principals_for
from lumen.chat.answer import BEST_RRF, LOW_CONFIDENCE, clean_citations, confidence
from lumen.chat.files import (
    IMAGE_NOTE,
    Attachment,
    attachments_json,
    load_active_attachments,
    load_attachments,
)
from lumen.chat.memory import SummaryOut, safe_summary, summary_prompt
from lumen.chat.prompt import (
    UNDERSTAND_PROMPT,
    PageContext,
    Persona,
    Source,
    build_messages,
    estimate_tokens,
    load_prompt,
    neutralise,
    page_context_text,
    render_sources,
)
from lumen.chat.sources import find_sources, fit_budget
from lumen.chat.store import (
    HISTORY_MESSAGES,
    Answer,
    Conversation,
    conversation_summary,
    edit_last_question,
    load_conversation,
    prepare_regenerate,
    recent_history,
    save_answer,
    save_conversation_summary,
    save_trace,
    save_user_message,
)
from lumen.config import Settings
from lumen.crypto.box import Box
from lumen.handover import triggers
from lumen.handover.states import USER_REQUEST
from lumen.ids import uuid7
from lumen.llm.gateway import Gateway
from lumen.llm.types import ChatEvent, ModelError, Profile, TextDelta, ToolCall, Usage
from lumen.memory.consent import consented_categories, memory_allowed
from lumen.memory.extract import queue_extraction
from lumen.memory.recall import Recalled, recall
from lumen.plugins.registry import make_pii_screener
from lumen.plugins.types import Embedder, Reranker
from lumen.searchlinks import store as link_store
from lumen.searchlinks.links import is_personal, personal_warning, topical_query
from lumen.searchlinks.offers import OFFERS
from lumen.tools import handover as handover_tool
from lumen.tools import live as live_tools
from lumen.tools import personal
from lumen.tools import registry as tool_registry
from lumen.tools.confirm import Confirmations
from lumen.websearch import live as live_web
from lumen.websearch import research
from lumen.websearch import service as web_search
from lumen.websearch.types import SearchResult

log = structlog.get_logger(__name__)

MAX_TOOL_ROUNDS = 4  # §10.1 step 8
DEFAULT_CONTEXT_WINDOW = 8192  # when the profile's Test hasn't reported one
SOURCE_SHARE = 0.5  # sources get half the context window, minus history and memories
HISTORY_SHARE = 0.25

SEARCH_KNOWLEDGE = {
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": "Search the company documents again with a different query.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "What to search for."}},
            "required": ["query"],
        },
    },
}


class Understanding(BaseModel):
    """What the helper model makes of the message (§10.1 step 4)."""

    search_query: str = ""
    needs_search: bool = True
    wants_person_data: bool = False
    wants_human: bool = False


@dataclass(frozen=True)
class TurnContext:
    """What a turn needs, made once per request."""

    settings: Settings
    gateway: Gateway
    profile: Profile
    box: Box
    embedder: Embedder
    reranker: Reranker
    persona: Persona
    admin_db: asyncpg.Pool | None = None  # `lumen_admin` logins, for lookup_person_record
    # Tool calls waiting for the person's Allow or Cancel (task 8.1). Without it, a tool
    # that needs confirmation never runs.
    confirmations: Confirmations | None = None


@dataclass(frozen=True)
class Started:
    """The answer has started: the ID its message will have, and the main model."""

    message_id: uuid.UUID
    model: str


@dataclass(frozen=True)
class Status:
    """What is happening now, for the person waiting (e.g. "Reading 3 sources")."""

    text: str


@dataclass(frozen=True)
class ToolState:
    """A tool call starts (`running`) or ends (`done`, `failed`)."""

    call_id: str
    name: str
    state: str


@dataclass(frozen=True)
class ToolConfirm:
    """A live tool call waits for the person's Allow or Cancel (task 8.1, §13 step 2):
    answer with `POST /api/tools/confirm/{call_id}`."""

    call_id: uuid.UUID
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Forwarded:
    """A person is handling the conversation; the message went to them."""

    message_id: uuid.UUID


@dataclass(frozen=True)
class AnswerDone:
    """The finished answer, as saved."""

    message_id: uuid.UUID
    text: str  # invalid citations removed
    citations: list[dict[str, Any]]  # as saved, plus a `snippet` of each source
    confidence: float
    low_confidence: bool
    model: str | None
    stopped: bool = False  # the person pressed stop


@dataclass(frozen=True)
class HandoverOffered:
    """A trigger fired: offer the person a human (§15.2; the chat shows a button)."""

    reason: str


@dataclass(frozen=True)
class HandoverStarted:
    """A person was asked for: the conversation now waits for an agent."""

    reason: str


@dataclass(frozen=True)
class SearchElsewhere:
    """After an answer (pilot 2026-12-24): "Search a website too?" with the Search link
    sources the person may open in their own browser (best description match first) and a
    short topic with personal data removed. Only the open card is kept, in memory."""

    offer_id: str  # the card, tied to this person and conversation (searchlinks.offers)
    prominent: bool  # nothing confident found: the full card, else a small line
    query: str  # the suggested topic
    warning: str | None  # the topic looks like a name, an ID or other personal data
    sources: list[dict[str, str]]  # id, name, description


TurnEvent = (
    Started
    | Status
    | TextDelta
    | ToolState
    | ToolConfirm
    | Forwarded
    | HandoverOffered
    | HandoverStarted
    | SearchElsewhere
    | AnswerDone
)
SNIPPET_CHARACTERS = 200


# --- Hooks: filled in by later tasks ---------------------------------------------------------


async def forward_to_agent(conn: asyncpg.Connection, conversation: Conversation) -> None:
    """Step 2: tell the agent about the new message (task 10.1)."""


async def recall_memories(
    conn: asyncpg.Connection,
    ctx: TurnContext,
    conversation: Conversation,
    principals: frozenset[str],
    question: str,
) -> list[Recalled]:
    """Step 5b (task 9.2, §14.3): the person's memories for this question, if memory is
    on, the conversation remembers and they consent to at least one category now."""
    if not ctx.settings.memory.enabled or not conversation.remember:
        return []
    categories = await consented_categories(conn, conversation.user_id)
    return await recall(
        conn,
        ctx.box,
        ctx.embedder,
        user_id=conversation.user_id,
        principals=principals,
        categories=categories,
        question=question,
        expire_months=ctx.settings.memory.expire_months,
    )


async def other_tools(
    conn: asyncpg.Connection, ctx: TurnContext, principals: frozenset[str]
) -> list[dict[str, Any]]:
    """Step 5c: tools besides `search_knowledge` the person may use: the personal-data
    tools (task 5.5, §10.6). `request_human` (task 10.2) and the live tools (task 8.1)
    are added in `run_turn`, where the conversation is known."""
    datasets = await personal.list_datasets(conn)
    return personal.tool_definitions(datasets, principals, can_look_up=ctx.admin_db is not None)


async def person_data_without_tools(
    conn: asyncpg.Connection,
    ctx: TurnContext,
    principals: frozenset[str],
    user_id: uuid.UUID,
) -> str | None:
    """§10.6: the direct `get_my_record` path for models without tools: the person's own
    records, each wrapped in `<tool_result>`, or None if there are no datasets."""
    texts = await personal.all_my_records(conn, ctx.box, principals, user_id)
    return "\n".join(_tool_result(personal.GET_MY_RECORD, text) for text in texts) or None


async def check_handover(
    conn: asyncpg.Connection,
    ctx: TurnContext,
    conversation: Conversation,
    understanding: Understanding,
    done: AnswerDone,
    *,
    requested: bool,
) -> HandoverOffered | HandoverStarted | None:
    """Step 10 (task 10.2): `requested` when the `request_human` tool asked for a person
    in this turn; otherwise check the triggers (none after a stopped answer)."""
    if requested:
        return HandoverStarted(USER_REQUEST)
    if done.stopped:
        return None
    outcome = await triggers.after_answer(
        conn, ctx.settings.handover, conversation.id, wants_human=understanding.wants_human
    )
    if outcome is None:
        return None
    return HandoverStarted(outcome.reason) if outcome.started else HandoverOffered(outcome.reason)


async def queue_memory_job(
    conn: asyncpg.Connection, ctx: TurnContext, conversation: Conversation
) -> bool:
    """Step 10: extract memories later. The gate (task 9.1, §14.2: memory on, the
    conversation remembers, the person consented to at least one category of the current
    policy), then `extract_memories` 10 minutes after this message (task 9.2). True when
    it was queued."""
    allowed = await memory_allowed(
        conn,
        enabled=ctx.settings.memory.enabled,
        user_id=conversation.user_id,
        remember=conversation.remember,
    )
    if allowed:
        await queue_extraction(conn, conversation.id)
    return allowed


# --- The turn --------------------------------------------------------------------------------


async def understand(
    ctx: TurnContext,
    question: str,
    history: list[dict[str, str]],
    page: PageContext | None = None,
) -> Understanding:
    """Step 4. If the helper model fails, search the question as written. `page` (what the
    host page says the person is looking at) only helps write the search query."""
    recent = "\n".join(f"{m['role']}: {m['content']}" for m in history[-4:]) or "(none)"
    prompt = string.Template(load_prompt(UNDERSTAND_PROMPT)).safe_substitute(
        history=recent, question=question, page_context=page_context_text(page)
    )
    try:
        result = await ctx.gateway.complete_json(ctx.profile, prompt, Understanding)
    except ModelError as error:
        log.warning("understanding_failed", error=error.code)
        return Understanding(search_query=question, needs_search=True)
    if result.needs_search and not result.search_query.strip():
        result = result.model_copy(update={"search_query": question})
    return result


def _trim_history(history: list[dict[str, str]], budget_tokens: int) -> list[dict[str, str]]:
    kept: list[dict[str, str]] = []
    used = 0
    for message in reversed(history):
        used += estimate_tokens(message["content"])
        if used > budget_tokens:
            break
        kept.append(message)
    return list(reversed(kept))


def _ms(since: float) -> int:
    return int((time.monotonic() - since) * 1000)


async def until_stopped(
    events: AsyncIterator[Any], stop: asyncio.Event | None
) -> AsyncIterator[Any]:
    """Pass `events` on until `stop` is set; then end the stream at once, cancelling the
    model call that is waiting for its next part (task 5.3: within 1 s)."""
    if stop is None:
        async for event in events:
            yield event
        return
    stopper = asyncio.ensure_future(stop.wait())
    try:
        while not stop.is_set():
            following = asyncio.ensure_future(anext(events))
            await asyncio.wait({following, stopper}, return_when=asyncio.FIRST_COMPLETED)
            if not following.done():
                following.cancel()
                with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                    await following
                return
            try:
                event = following.result()
            except StopAsyncIteration:
                return
            yield event
    finally:
        stopper.cancel()
        aclose = getattr(events, "aclose", None)
        if aclose is not None:
            with contextlib.suppress(Exception):
                await aclose()


async def run_turn(
    conn: asyncpg.Connection,
    ctx: TurnContext,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    text: str,
    *,
    stop: asyncio.Event | None = None,
    regenerate: bool = False,
    edited: bool = False,
    file_ids: Sequence[uuid.UUID] = (),
    page: PageContext | None = None,
) -> AsyncIterator[TurnEvent]:
    """Answer one message from `user_id` in their conversation, with the chat files
    `file_ids` attached (with `regenerate`, answer their last message again, with its
    attachments; `text`, `file_ids` and `page` are then ignored). With `regenerate` and
    `edited`, the last message's text is first replaced by `text` (the Edit button,
    pilot request 2026-12-14; the caller checked it may be edited). `page` is the host
    page's hint of what the person is looking at (task 7.1), used only in step 4."""
    started = time.monotonic()
    timings: dict[str, int] = {}

    # 1. Who is this? Their own conversation only.
    principals = await principals_for(conn, user_id)
    conversation = await load_conversation(conn, conversation_id, user_id)
    rolling_summary = (
        await conversation_summary(conn, ctx.box, conversation_id)
        if conversation.remember
        else None
    )
    if regenerate:
        if edited:
            question_id = await edit_last_question(conn, ctx.box, conversation_id, text)
            await audit.write(
                conn,
                user_id,
                "chat.edit",
                target=f"conversation:{conversation_id}",
                details={"message_id": str(question_id)},  # never the text
            )
        text, earlier_files = await prepare_regenerate(conn, ctx.box, conversation_id)
        attachments = await load_attachments(
            conn,
            ctx.settings,
            ctx.box,
            conversation_id,
            user_id,
            earlier_files,
            strict=False,
        )
        history = (await recent_history(conn, ctx.box, conversation_id))[:-1]
    else:
        message_attachments = await load_attachments(
            conn, ctx.settings, ctx.box, conversation_id, user_id, list(file_ids)
        )
        attachments = await load_active_attachments(
            conn, ctx.settings, ctx.box, conversation_id, user_id
        )
        history = await recent_history(conn, ctx.box, conversation_id)
        user_message_id = await save_user_message(
            conn,
            ctx.box,
            conversation_id,
            user_id,
            text,
            attachments_json(message_attachments),
        )

        # 2. Is a person handling it?
        if conversation.state == "with_agent":
            await forward_to_agent(conn, conversation)
            yield Forwarded(user_message_id)
            return

    # 3. Attachments: images to a model that takes them, else the text found in them.
    images = [a for a in attachments if a.kind == "image"]
    sees_images = bool(images) and bool(ctx.profile.capabilities.get("vision"))
    profile = _vision_profile(ctx.profile) if sees_images else ctx.profile
    image_sources = [] if sees_images else _image_sources(images)
    message_id = uuid7()
    yield Started(message_id, profile.chat_model)

    # 4. Understand the question.
    step = time.monotonic()
    understanding = await understand(ctx, text, history, None if regenerate else page)
    timings["understand_ms"] = _ms(step)

    # 5-6. Memories, tools, search and rerank, within the context budget.
    window = int(ctx.profile.capabilities.get("context_window") or DEFAULT_CONTEXT_WINDOW)
    history = _trim_history(history, int(window * HISTORY_SHARE))
    attachment_question = bool(attachments)
    if attachment_question:
        rolling_summary = None
        history = [message for message in history if message["role"] == "user"]
    memories = (
        []
        if attachment_question
        else await recall_memories(conn, ctx, conversation, principals, text)
    )
    tools: list[dict[str, Any]] = []
    live: dict[str, tool_registry.LiveTool] = {}
    if not attachment_question and ctx.profile.capabilities.get("tools"):
        tools = [SEARCH_KNOWLEDGE, *await other_tools(conn, ctx, principals)]
        if await triggers.available(conn, ctx.settings.handover, conversation_id):
            tools.append(handover_tool.DEFINITION)
        live = {tool.name: tool for tool in await tool_registry.allowed_tools(conn, principals)}
        tools += [tool_registry.definition(tool) for tool in live.values()]
    offered_names = {str(tool["function"]["name"]) for tool in tools}
    sources: list[Source] | None = image_sources or None
    documents = [attachment for attachment in attachments if attachment.kind == "document"]
    attachment_texts = [
        (attachment.name, attachment.text)
        for attachment in documents
        if attachment.text and len(attachment.text.split()) < 6000
    ]
    large_documents = [
        attachment
        for attachment in documents
        if attachment.text and len(attachment.text.split()) >= 6000
    ]
    if large_documents:
        found = await find_sources(
            conn,
            ctx.settings,
            ctx.embedder,
            ctx.reranker,
            understanding.search_query,
            principals,
            user_id,
            first_number=len(image_sources) + 1,
            conversation_id=conversation_id,
            box=ctx.box,
            attachments_only=True,
            chat_file_ids=[attachment.id for attachment in large_documents],
        )
        timings["search_ms"], timings["rerank_ms"] = found.search_ms, found.rerank_ms
        used_by_others = sum(estimate_tokens(m["content"]) for m in history) + sum(
            estimate_tokens(m.text) for m in memories
        )
        searched = fit_budget(found.sources, int(window * SOURCE_SHARE) - used_by_others)
        sources = [*image_sources, *searched]
        yield Status(f"Reading {len(sources)} sources" if sources else "No matching sources")
    elif attachment_question:
        sources = image_sources or None
        yield Status("Reading attached files")
    elif understanding.needs_search:
        found = await find_sources(
            conn,
            ctx.settings,
            ctx.embedder,
            ctx.reranker,
            understanding.search_query,
            principals,
            user_id,
            first_number=len(image_sources) + 1,
            conversation_id=conversation_id,
            box=ctx.box,
        )
        timings["search_ms"], timings["rerank_ms"] = found.search_ms, found.rerank_ms
        used_by_others = sum(estimate_tokens(m["content"]) for m in history) + sum(
            estimate_tokens(m.text) for m in memories
        )
        searched = fit_budget(found.sources, int(window * SOURCE_SHARE) - used_by_others)
        sources = [*image_sources, *searched]
        yield Status(f"Reading {len(sources)} sources" if sources else "No matching sources")
    else:
        yield Status("Answering")

    # 5b. Live web answers (pilot C2) and links to research (C3); never for personal data.
    research_found: research.Research | None = None
    if not attachment_question and not understanding.wants_person_data:
        numbered = len(sources or []) + 1
        urls = research.find_urls(text)
        if urls and await research.may_research(conn, user_id):
            yield Status(f"Reading {len(urls)} link" + ("s" if len(urls) != 1 else ""))
            step = time.monotonic()
            research_found = await research.read_urls(
                urls, understanding.search_query or text, first_number=numbered
            )
            timings["research_ms"] = _ms(step)
            sources = [*(sources or []), *research_found.sources]
            numbered += len(research_found.sources)
        if understanding.needs_search:
            web = await web_sources(conn, ctx, principals, understanding, text, numbered)
            if web is not None:
                yield Status("Searching the web")
                sources = [*(sources or []), *(await web)]

    # 7. Build the prompt.
    messages = build_messages(
        ctx.persona,
        sources,
        [m.text for m in memories],
        history,
        text,
        images=[_data_url(a) for a in images] if sees_images else None,
        conversation_summary=rolling_summary,
        attachment_texts=attachment_texts,
        attachment_question=attachment_question,
    )
    if research_found is not None:
        messages[0]["content"] += "\n\n" + research.research_rules(research_found)
    if not attachment_question and not tools and understanding.wants_person_data:
        record = await person_data_without_tools(conn, ctx, principals, user_id)
        if record:
            messages[0]["content"] += "\n\n" + record

    # 8. Stream the answer, running tool calls.
    all_sources = list(sources or [])
    parts: list[str] = []
    tool_log: list[dict[str, Any]] = []
    usages: list[Usage] = []
    first_token: int | None = None
    requested_human = False  # the request_human tool asked for a person (task 10.2)
    for round_number in range(MAX_TOOL_ROUNDS + 1):
        offered = tools if round_number < MAX_TOOL_ROUNDS else []
        calls: list[ToolCall] = []
        model_events: AsyncIterator[ChatEvent] = ctx.gateway.stream_chat(
            profile, messages, offered or None
        )
        async for event in until_stopped(model_events, stop):
            if isinstance(event, TextDelta):
                if first_token is None:
                    first_token = _ms(started)
                parts.append(event.text)
                yield event
            elif isinstance(event, ToolCall):
                calls.append(event)
            else:
                usages.append(event)
        if not calls or (stop is not None and stop.is_set()):
            break
        messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": call.arguments},
                    }
                    for call in calls
                ],
            }
        )
        for call in calls:
            # §13 step 2: a live tool that needs confirmation runs only after Allow.
            confirmed: bool | None = None
            live_tool = live.get(call.name) if call.name in offered_names else None
            if live_tool is not None and live_tool.needs_confirmation:
                confirmed = False
                if ctx.confirmations is not None:
                    arguments = _arguments(call)
                    pending = ctx.confirmations.open(user_id, conversation_id, call.name, arguments)
                    yield ToolConfirm(pending.call_id, call.name, arguments)
                    confirmed = await ctx.confirmations.wait(pending.call_id, stop=stop)
                if not confirmed:
                    await live_tools.record_cancel(conn, call.name, principals, user_id)
                    yield ToolState(call.id, call.name, "cancelled")
                    tool_log.append(
                        {"name": call.name, "args_summary": _argument_names(call), "ok": False}
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": _tool_result(call.name, live_tools.CANCELLED),
                        }
                    )
                    continue
            yield ToolState(call.id, call.name, "running")
            result, ok, new_sources = await _run_tool(
                conn,
                ctx,
                call,
                principals,
                user_id,
                offered=offered_names,
                first_number=len(all_sources) + 1,
                call_conversation=conversation_id,
                confirmed=confirmed,
            )
            yield ToolState(call.id, call.name, "done" if ok else "failed")
            if ok and call.name == handover_tool.REQUEST_HUMAN:
                requested_human = True
            all_sources += new_sources
            tool_log.append({"name": call.name, "args_summary": _argument_names(call), "ok": ok})
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
    timings["first_token_ms"] = first_token if first_token is not None else _ms(started)
    stopped = stop is not None and stop.is_set()
    if images and not sees_images and not stopped:
        note = "\n\n" + IMAGE_NOTE  # §11: the model couldn't see the image itself
        parts.append(note)
        yield TextDelta(note)

    # 9. Check the answer.
    by_number = {source.n: source for source in all_sources}
    answer_text, cited = clean_citations("".join(parts).strip(), set(by_number))
    score = confidence(answer_text, all_sources, searched=understanding.needs_search)
    citations = [
        {
            "n": n,
            "chunk_id": str(by_number[n].chunk_id),
            "document_id": str(by_number[n].document_id),
            "title": by_number[n].title,
            "url": by_number[n].url,
            "origin": by_number[n].origin,
        }
        for n in cited
    ]

    # 10. Save and follow up.
    timings["total_ms"] = _ms(started)
    answer = Answer(
        text=answer_text,
        citations=citations,
        tool_calls=tool_log,
        confidence=score,
        model=usages[-1].model if usages else None,
        tokens_in=sum(u.tokens_in for u in usages),
        tokens_out=sum(u.tokens_out for u in usages),
        latency_ms=timings["total_ms"],
    )
    async with conn.transaction():
        await save_answer(conn, ctx.box, conversation_id, answer, message_id=message_id)
        await save_trace(
            conn,
            message_id,
            search_query_hash=(
                hashlib.sha256(understanding.search_query.encode("utf-8")).hexdigest()
                if understanding.needs_search
                else None
            ),
            results=[
                {
                    "chunk_id": str(source.chunk_id),
                    "rrf_score": source.rrf_score,
                    "rerank_score": source.rerank_score,
                    "used": source.n in cited,
                }
                for source in all_sources
            ],
            tool_names=[entry["name"] for entry in tool_log],
            timings=timings,
            memory_ids=[m.id for m in memories],
        )
        await audit.write(
            conn,
            user_id,
            "chat.answer",
            target=f"conversation:{conversation_id}",
            details={
                "message_id": str(message_id),
                "searched": understanding.needs_search,
                "sources": len(all_sources),
                "cited": len(cited),
                "tools": [entry["name"] for entry in tool_log],
                "confidence": round(score, 3),
                "stopped": stopped,
                "regenerated": regenerate,
                "edited": edited,
            },
        )
    if conversation.remember:
        await _update_rolling_summary(conn, ctx, conversation_id)
    done = AnswerDone(
        message_id=message_id,
        text=answer_text,
        citations=[
            {**citation, "snippet": by_number[n].text[:SNIPPET_CHARACTERS]}
            for n, citation in zip(cited, citations, strict=True)
        ],
        confidence=score,
        low_confidence=score < LOW_CONFIDENCE,
        model=answer.model,
        stopped=stopped,
    )
    handover = await check_handover(
        conn, ctx, conversation, understanding, done, requested=requested_human
    )
    await queue_memory_job(conn, ctx, conversation)
    if handover is not None:
        yield handover
    yield done
    # Pilot 2026-12-24: after the answer has ended (never delays it), offer to search a
    # website too; prominent when nothing confident was found. Never for personal data.
    if (
        not stopped
        and understanding.needs_search
        and not understanding.wants_person_data
        and not attachment_question
        and not is_personal(text)
    ):
        try:
            elsewhere = await search_elsewhere(
                conn, ctx, principals, conversation_id, user_id, understanding, text, done
            )
        except Exception as error:  # noqa: BLE001 (the answer is already complete)
            log.warning("search_link_offer_failed", error=type(error).__name__)
            elsewhere = None
        if elsewhere is not None:
            yield elsewhere


async def search_elsewhere(
    conn: asyncpg.Connection,
    ctx: TurnContext,
    principals: frozenset[str],
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    understanding: Understanding,
    text: str,
    done: AnswerDone,
) -> SearchElsewhere | None:
    """The "Search a website" card, or None: no Search link source this person may use,
    the conversation turned offers off, or this question's card was dismissed. The
    suggested topic is screened for personal data; a screener that can't run suggests
    none. Lumen sends nothing to these sites."""
    off = await conn.fetchval(
        "SELECT search_offers_off FROM conversations WHERE id = $1", conversation_id
    )
    if off is not False or OFFERS.was_dismissed(conversation_id, text):
        return None
    sources = link_store.ranked(await link_store.usable_sources(conn, principals), text)
    if not sources:
        return None
    topic, warning = "", None
    try:
        screener = await asyncio.to_thread(make_pii_screener, ctx.settings)
        topic = await asyncio.to_thread(topical_query, text, screener)
        if not topic and understanding.search_query:  # the helper model's search words
            topic = await asyncio.to_thread(topical_query, understanding.search_query, screener)
        warning = await asyncio.to_thread(personal_warning, topic, screener) if topic else None
    except Exception:  # no suggestion; the person types their own
        log.warning("search_link_screen_failed")
    offer = OFFERS.create(
        user_id,
        conversation_id,
        text,
        topic,
        [s.id for s in sources],
        prominent=done.low_confidence,
    )
    for source in sources:
        await audit.write(conn, user_id, "search_link.offered", target=f"source:{source.id}")
    return SearchElsewhere(
        offer_id=offer.id,
        prominent=offer.prominent,
        query=topic,
        warning=warning,
        sources=[
            {"id": str(s.id), "name": s.name, "description": s.config.description} for s in sources
        ],
    )


async def web_sources(
    conn: asyncpg.Connection,
    ctx: TurnContext,
    principals: frozenset[str],
    understanding: Understanding,
    text: str,
    first_number: int,
) -> Awaitable[list[Source]] | None:
    """The live web search for this person (pilot C2), or None when there is none to run:
    no Live website source they may use, no screener (fail closed), or nothing left of
    the query once personal data is removed."""
    sites = await live_web.live_sites(conn, principals)
    if not sites:
        return None
    try:
        screener = await asyncio.to_thread(make_pii_screener, ctx.settings)
        query = await asyncio.to_thread(
            live_web.safe_query, understanding.search_query or text, screener
        )
    except Exception:  # a screener that can't run means no web search
        log.warning("live_web_screen_failed")
        return None
    if query is None:
        return None

    async def search(site_query: str) -> list[SearchResult]:
        outcome = await web_search.search(conn, ctx.box, site_query)
        return outcome.results if outcome else []

    audience = hashlib.sha256(",".join(sorted(principals)).encode()).hexdigest()
    return live_web.retrieve(sites, query, search, first_number=first_number, audience=audience)


async def _update_rolling_summary(
    conn: asyncpg.Connection, ctx: TurnContext, conversation_id: uuid.UUID
) -> None:
    """Keep a PII-screened summary beside the last ten encrypted Q&A exchanges."""
    history = await recent_history(conn, ctx.box, conversation_id, HISTORY_MESSAGES)
    if len(history) < HISTORY_MESSAGES:
        return
    previous = await conversation_summary(conn, ctx.box, conversation_id)
    try:
        generated = await ctx.gateway.complete_json(
            ctx.profile, summary_prompt(previous, history), SummaryOut
        )
    except ModelError as error:
        log.warning("conversation_summary_failed", error=type(error).__name__)
        return
    findings = make_pii_screener(ctx.settings).screen(generated.summary)
    summary = safe_summary(generated.summary, findings)
    if summary is None:
        log.info("conversation_summary_dropped", findings=findings.counts())
        return
    await save_conversation_summary(conn, ctx.box, conversation_id, summary)


def _vision_profile(profile: Profile) -> Profile:
    """The profile answering a question with images: its vision model if it has one
    (whose fallbacks are unknown), else the chat model, which takes images."""
    if profile.vision_model:
        return replace(profile, chat_model=profile.vision_model, fallback_models=[])
    return profile


def _image_sources(images: list[Attachment]) -> list[Source]:
    """For a model without images: the text found in each image, as a source."""
    return [
        Source(
            n=index,
            chunk_id=image.id,
            document_id=image.id,
            title=f"Attached image: {image.name}",
            heading=None,
            url=None,
            updated_at=None,
            text=image.text or "(No text was found in the image.)",
            rrf_score=BEST_RRF,  # the person chose it: as relevant as a source can be
            rerank_score=None,
            origin="chat_file",
        )
        for index, image in enumerate(images, start=1)
    ]


def _data_url(image: Attachment) -> str:
    data = base64.b64encode(image.content or b"").decode("ascii")
    return f"data:{image.mime_type};base64,{data}"


def _argument_names(call: ToolCall) -> str:
    """Which arguments the model sent, never their values (they may hold personal data)."""
    try:
        arguments = json.loads(call.arguments or "{}")
    except json.JSONDecodeError:
        return ""
    return ",".join(sorted(arguments)) if isinstance(arguments, dict) else ""


async def _run_tool(
    conn: asyncpg.Connection,
    ctx: TurnContext,
    call: ToolCall,
    principals: frozenset[str],
    user_id: uuid.UUID,
    *,
    offered: set[str],
    first_number: int,
    call_conversation: uuid.UUID,
    confirmed: bool | None = None,
) -> tuple[str, bool, list[Source]]:
    """Run one tool call; the result goes back to the model inside `<tool_result>`. Only
    tools offered to this person in this turn run. `confirmed` is True when the person
    allowed a live tool's call (task 8.1)."""
    if call.name not in offered:
        return _tool_result(call.name, "This tool is not available."), False, []
    arguments = _arguments(call)
    if call.name in (personal.GET_MY_RECORD, personal.LOOKUP_PERSON_RECORD):
        output = await _run_personal_tool(conn, ctx, call.name, arguments, principals, user_id)
        return _tool_result(call.name, output.text), output.ok, []
    if call.name == handover_tool.REQUEST_HUMAN:
        asked = await handover_tool.request_human(
            conn, ctx.settings.handover, call_conversation, user_id
        )
        return _tool_result(call.name, asked.text), asked.ok, []
    if call.name != "search_knowledge":  # a live tool (task 8.1), checked again there
        ran = await live_tools.run_live_tool(
            conn,
            ctx.settings,
            ctx.box,
            call.name,
            arguments,
            principals,
            user_id,
            confirmed=confirmed,
        )
        return _tool_result(call.name, ran.text), ran.ok, []
    query = str(arguments.get("query", "")).strip()
    if not query:
        return _tool_result(call.name, "A query is needed."), False, []
    found = await find_sources(
        conn,
        ctx.settings,
        ctx.embedder,
        ctx.reranker,
        query,
        principals,
        user_id,
        first_number=first_number,
        conversation_id=call_conversation,
        box=ctx.box,
    )
    return _tool_result(call.name, render_sources(found.sources)), True, found.sources


def _arguments(call: ToolCall) -> dict[str, Any]:
    """The call's arguments as a dict (empty if the model sent something else)."""
    try:
        arguments = json.loads(call.arguments or "{}")
    except json.JSONDecodeError:
        return {}
    return arguments if isinstance(arguments, dict) else {}


async def _run_personal_tool(
    conn: asyncpg.Connection,
    ctx: TurnContext,
    name: str,
    arguments: dict[str, Any],
    principals: frozenset[str],
    user_id: uuid.UUID,
) -> personal.ToolOutput:
    """`get_my_record` on the person's own connection; `lookup_person_record` on a
    `lumen_admin` connection, which checks roles and the reason itself (§6.4)."""
    dataset = str(arguments.get("dataset") or "")
    if name == personal.GET_MY_RECORD:
        fields = arguments.get("fields")
        wanted = [str(f) for f in fields] if isinstance(fields, list) else None
        return await personal.get_my_record(conn, ctx.box, principals, user_id, dataset, wanted)
    if ctx.admin_db is None:  # never offered then; refuse if called anyway (fail closed)
        return personal.ToolOutput("This tool is not available.", ok=False)
    async with ctx.admin_db.acquire() as admin_conn:
        return await personal.lookup_person_record(
            admin_conn,
            ctx.box,
            principals,
            user_id,
            dataset,
            str(arguments.get("person_email") or ""),
            str(arguments.get("reason") or ""),
        )


def _tool_result(name: str, content: str) -> str:
    """A tool's output for the model, as data: the content can't close the tag or open a
    `<source>` (AGENTS rule 5; task 11.2 review: records are data from other systems)."""
    tag = f'<tool_result name="{html.escape(name, quote=True)}">'
    return f"{tag}\n{neutralise(content)}\n</tool_result>"
