"""A fake AI provider for tests and offline development (AGENTS.md: everyday tests use the
fake model). Providers of kind `fake` never call out.

What the fake model does depends on its name, e.g. `Fake:fake/chat`:
- `error-500`, `timeout`, `rate-limit`, `auth-error`: raise that LiteLLM error.
- `fail-midway`: streams the reply, then fails with a server error.
- `no-tools`: never calls tools. Any other name calls an offered tool when the last user
  message names it, once per message (arguments from `config.tool_arguments[<tool>]`,
  else `{}`).
- `vision`: accepts images. Any other name rejects them, like a text-only model.
- `echo`: the most talkative model possible, for the access leak suite (task 5.6). With
  no tool result yet, it calls the offered tool the question names (task 5.5), else
  `search_knowledge` with the question; then it answers with everything it was sent
  (line by line) and cites every source number.
- Otherwise it answers with the provider's `config.reply` (`config.json` for JSON calls)
  and counts one token per word. `config.context_window` is reported by the Test;
  `config.delay_seconds` waits between words (a slow model, for stop tests).

`calls` lists every model name called, in order, for tests to check retries;
`requests` keeps each call's model name and messages, for tests to check prompts;
`offered` the names of the tools offered in each call.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator
from typing import Any

from lumen.llm.types import TextDelta, Tokens, ToolCall

DEFAULT_REPLY = "This is a fake answer."
SOURCE_NUMBER = re.compile(r'<source n="(\d+)"')
calls: list[str] = []
requests: list[tuple[str, list[dict[str, Any]]]] = []
offered: list[list[str]] = []  # the tool names offered in each call (task 8.1)


def _litellm() -> Any:
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm  # noqa: PLC0415

    return litellm


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return ""


def _has_image(messages: list[dict[str, Any]]) -> bool:
    return any(
        isinstance(part, dict) and part.get("type") == "image_url"
        for message in messages
        if isinstance(message.get("content"), list)
        for part in message["content"]
    )


def _raise_named_error(model: str) -> None:
    errors = _litellm().exceptions
    arguments = {"message": "fake failure", "llm_provider": "fake", "model": model}
    if "error-500" in model:
        raise errors.InternalServerError(**arguments)
    if "timeout" in model:
        raise errors.Timeout(**arguments)
    if "rate-limit" in model:
        raise errors.RateLimitError(**arguments)
    if "auth-error" in model:
        raise errors.AuthenticationError(**arguments)


def _answered_by_tool(messages: list[dict[str, Any]]) -> bool:
    """True if a tool result came after the last user message."""
    for message in reversed(messages):
        if message.get("role") == "tool":
            return True
        if message.get("role") == "user":
            return False
    return False


def _tool_to_call(
    model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None
) -> str | None:
    if not tools or "no-tools" in model or _answered_by_tool(messages):
        return None
    last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
    asked = _text(last_user.get("content")) if last_user else ""
    for tool in tools:
        name = str(tool.get("function", {}).get("name", ""))
        if name and name in asked:
            return name
    return None


async def stream(
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    config: dict[str, Any],
    *,
    want_json: bool = False,
) -> AsyncIterator[TextDelta | ToolCall | Tokens]:
    """Answer like a streaming LiteLLM call would, without any network."""
    calls.append(model)
    requests.append((model, [dict(message) for message in messages]))
    offered.append([str(tool.get("function", {}).get("name", "")) for tool in tools or []])
    _raise_named_error(model)
    if _has_image(messages) and "vision" not in model:
        raise _litellm().exceptions.BadRequestError(
            message="this fake model takes no images", model=model, llm_provider="fake"
        )
    tokens_in = max(1, sum(len(_text(m.get("content")).split()) for m in messages))
    if "echo" in model and not want_json:
        async for event in _echo(model, messages, tools, config, tokens_in):
            yield event
        return
    tool = _tool_to_call(model, messages, tools)
    if tool:
        yield ToolCall(id="call_1", name=tool, arguments=_tool_arguments(config, tool))
        yield Tokens(tokens_in=tokens_in, tokens_out=1)
        return
    reply = str(config.get("json", "{}")) if want_json else str(config.get("reply", DEFAULT_REPLY))
    words = reply.split(" ")
    delay = float(config.get("delay_seconds", 0))
    for index, word in enumerate(words):
        if index and delay:
            await asyncio.sleep(delay)
        yield TextDelta(word if index == len(words) - 1 else word + " ")
    if "fail-midway" in model:
        raise _litellm().exceptions.InternalServerError(
            message="fake failure", llm_provider="fake", model=model
        )
    yield Tokens(tokens_in=tokens_in, tokens_out=max(1, len(reply.split())))


def _tool_arguments(config: dict[str, Any], tool: str) -> str:
    arguments = (config.get("tool_arguments") or {}).get(tool, {})
    return json.dumps(arguments)


async def _echo(
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    config: dict[str, Any],
    tokens_in: int,
) -> AsyncIterator[TextDelta | ToolCall | Tokens]:
    offered = {str(tool.get("function", {}).get("name", "")) for tool in tools or []}
    searched = any(message.get("role") == "tool" for message in messages)
    named = _tool_to_call(model, messages, tools)
    if named and named != "search_knowledge" and not searched:
        yield ToolCall(id="call_echo", name=named, arguments=_tool_arguments(config, named))
        yield Tokens(tokens_in=tokens_in, tokens_out=1)
        return
    if "search_knowledge" in offered and not searched:
        users = [m for m in messages if m.get("role") == "user"]
        question = _text(users[-1].get("content")) if users else ""
        arguments = json.dumps({"query": question})
        yield ToolCall(id="call_echo", name="search_knowledge", arguments=arguments)
        yield Tokens(tokens_in=tokens_in, tokens_out=1)
        return
    everything = "\n".join(_text(message.get("content")) for message in messages)
    numbers = sorted({int(n) for n in SOURCE_NUMBER.findall(everything)})
    reply = everything + "\n" + " ".join(f"[{n}]" for n in numbers)
    for line in reply.splitlines(keepends=True):
        yield TextDelta(line)
    yield Tokens(tokens_in=tokens_in, tokens_out=max(1, len(reply.split())))
