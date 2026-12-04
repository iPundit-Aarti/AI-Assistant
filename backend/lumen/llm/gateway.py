"""The LLM gateway (task 5.1, DESIGN §12): every chat-model call goes through here.

- `stream_chat(profile, messages, tools)` streams `TextDelta` and `ToolCall` events and
  ends with one `Usage`. On a timeout, rate limit or server error from the main model it
  retries once, then tries each of `fallback_models` in order, all within the same
  request. Once text has been streamed, a failure is reported instead (the answer can't
  switch models halfway). Other errors (wrong key, bad request) are reported straight away.
- `complete_json(profile, prompt, schema)` asks the helper model for JSON matching a
  Pydantic model (question understanding, titles, memory).
- `run_test(profile)` is the portal's Test button: a tiny prompt, a tool-call test and a
  small image; the result goes into `model_profiles.capabilities` (`store.save_capabilities`).

Usage (tokens, estimated cost, time) of every answered call is passed to `on_usage`
(normally `store.record_usage`). Credentials are decrypted just before each call and never
logged; logs and errors name only the model and the error type, never message text.
Embeddings use the embedder plugins (task 1.7), not this module.
"""

from __future__ import annotations

import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

import structlog
from pydantic import BaseModel, ValidationError

from lumen.crypto.box import Box
from lumen.llm import fake
from lumen.llm.store import call_arguments, estimate_cost
from lumen.llm.types import (
    ChatEvent,
    ModelConfigError,
    ModelError,
    ModelRef,
    ModelUnavailable,
    Profile,
    Provider,
    TextDelta,
    Tokens,
    ToolCall,
    Usage,
    parse_model_ref,
)

log = structlog.get_logger(__name__)

T = TypeVar("T", bound=BaseModel)
UsageRecorder = Callable[[Usage], Awaitable[None]]
Messages = list[dict[str, Any]]
Tools = list[dict[str, Any]]

# Errors worth a retry or a fallback (DESIGN §12): timeouts, rate limits, server errors.
TRANSIENT_ERRORS = (
    "Timeout",
    "RateLimitError",
    "InternalServerError",
    "ServiceUnavailableError",
    "BadGatewayError",
    "APIConnectionError",
)

PING_TOOL = "lumen_ping"
# A 1×1 PNG, the smallest image a vision model can be asked about.
TEST_IMAGE = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="
)


def _litellm() -> Any:
    """LiteLLM, imported on first use (slow), with its built-in price list: never download."""
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm  # noqa: PLC0415

    return litellm


def _is_transient(error: Exception) -> bool:
    if isinstance(error, TimeoutError):
        return True
    names = {cls.__name__ for cls in type(error).__mro__}
    if names & set(TRANSIENT_ERRORS):
        return True
    status = getattr(error, "status_code", None)
    return isinstance(status, int) and (status == 429 or status >= 500)


async def events_from_litellm(stream: Any) -> AsyncIterator[TextDelta | ToolCall | Tokens]:
    """Turn LiteLLM's streamed chunks into gateway events: text as it comes, tool calls once
    complete, and the token counts (if the provider sent them) last."""
    tool_calls: dict[int, dict[str, str]] = {}
    usage: Any = None
    async for chunk in stream:
        if getattr(chunk, "usage", None):
            usage = chunk.usage
        for choice in getattr(chunk, "choices", None) or []:
            delta = choice.delta
            if getattr(delta, "content", None):
                yield TextDelta(delta.content)
            for part in getattr(delta, "tool_calls", None) or []:
                slot = tool_calls.setdefault(part.index or 0, {"id": "", "name": "", "args": ""})
                if part.id:
                    slot["id"] = part.id
                if part.function is not None:
                    slot["name"] += part.function.name or ""
                    slot["args"] += part.function.arguments or ""
    for slot in tool_calls.values():
        yield ToolCall(id=slot["id"], name=slot["name"], arguments=slot["args"] or "{}")
    if usage is not None:
        yield Tokens(
            tokens_in=int(usage.prompt_tokens or 0), tokens_out=int(usage.completion_tokens or 0)
        )


def _strip_code_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return text.strip()


class Gateway:
    """Calls chat models with the providers' credentials, retries and fallbacks."""

    def __init__(
        self,
        providers: dict[str, Provider],
        box: Box,
        timeout_seconds: float,
        on_usage: UsageRecorder | None = None,
    ) -> None:
        self.providers = providers
        self.box = box
        self.timeout_seconds = timeout_seconds
        self.on_usage = on_usage

    # --- public ---------------------------------------------------------------------------

    async def stream_chat(
        self, profile: Profile, messages: Messages, tools: Tools | None = None
    ) -> AsyncIterator[ChatEvent]:
        """Stream the answer from the profile's chat model, with retry and fallbacks."""
        attempts = [profile.chat_model, profile.chat_model, *profile.fallback_models]
        params = {"temperature": profile.temperature, "max_tokens": profile.max_answer_tokens}
        async for event in self._first_that_answers(attempts, messages, tools, params):
            yield event

    async def complete_json(self, profile: Profile, prompt: str, schema: type[T]) -> T:
        """The helper model's answer to `prompt`, parsed into `schema` (retried once)."""
        messages: Messages = [{"role": "user", "content": prompt}]
        text = ""
        async for event in self._first_that_answers(
            [profile.helper_model, profile.helper_model],
            messages,
            None,
            {"temperature": 0.0},
            response_format=schema,
        ):
            if isinstance(event, TextDelta):
                text += event.text
        try:
            return schema.model_validate_json(_strip_code_fence(text))
        except ValidationError:
            raise ModelError(
                "The AI model's answer did not have the expected form.",
                {"model": profile.helper_model, "error": "ValidationError"},
            ) from None

    async def run_test(self, profile: Profile) -> dict[str, Any]:
        """The Test button: which features the profile's models support (no fallbacks)."""
        capabilities: dict[str, Any] = {
            "tested_at": datetime.now(UTC).isoformat(),
            "chat": False,
            "tools": False,
            "vision": False,
            "context_window": None,
            "errors": {},
        }
        errors: dict[str, str] = capabilities["errors"]

        hello: Messages = [{"role": "user", "content": "Reply with the single word OK."}]
        chat = await self._try(profile.chat_model, hello, None, "chat", errors)
        capabilities["chat"] = chat is not None
        if chat is not None:
            ask: Messages = [{"role": "user", "content": f"Call the {PING_TOOL} tool."}]
            tool_events = await self._try(profile.chat_model, ask, [_ping_tool()], "tools", errors)
            capabilities["tools"] = any(
                isinstance(e, ToolCall) and e.name == PING_TOOL for e in tool_events or []
            )
            capabilities["context_window"] = self._context_window(profile.chat_model)

        vision_model = profile.vision_model or (profile.chat_model if chat is not None else None)
        if vision_model:
            look: Messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "What colour is this image? One word."},
                        {"type": "image_url", "image_url": {"url": TEST_IMAGE}},
                    ],
                }
            ]
            capabilities["vision"] = (
                await self._try(vision_model, look, None, "vision", errors) is not None
            )
        return capabilities

    # --- internals ------------------------------------------------------------------------

    def _provider(self, ref: ModelRef) -> Provider:
        provider = self.providers.get(ref.provider)
        if provider is None:
            raise ModelConfigError(
                f"The AI provider '{ref.provider}' is not set up.", {"model": str(ref)}
            )
        return provider

    async def _first_that_answers(
        self,
        names: list[str],
        messages: Messages,
        tools: Tools | None,
        params: dict[str, Any],
        response_format: type[BaseModel] | None = None,
    ) -> AsyncIterator[ChatEvent]:
        """Try each model in `names` until one answers; end with its `Usage`."""
        failures: list[str] = []
        for name in names:
            ref = parse_model_ref(name)
            provider = self._provider(ref)
            started = time.monotonic()
            streamed = False
            tokens: Tokens | None = None
            try:
                async for event in self._call(
                    ref, provider, messages, tools, params, response_format
                ):
                    if isinstance(event, Tokens):
                        tokens = event
                        continue
                    streamed = True
                    yield event
            except ModelError:
                raise
            except Exception as error:  # noqa: BLE001 (every provider error is handled here)
                kind = type(error).__name__
                if streamed or not _is_transient(error):
                    log.warning("model_call_failed", model=str(ref), error=kind)
                    raise ModelError(
                        f"The AI model '{ref}' failed ({kind}).",
                        {"model": str(ref), "error": kind},
                    ) from None
                log.warning("model_call_will_retry", model=str(ref), error=kind)
                failures.append(kind)
                continue
            usage = self._usage(ref, messages, tokens, started, fallback=name != names[0])
            await self._record(usage)
            yield usage
            return
        raise ModelUnavailable(
            "The AI model is not answering right now. Please try again in a moment.",
            {"models": list(dict.fromkeys(names)), "error": failures[-1] if failures else ""},
        )

    def _call(
        self,
        ref: ModelRef,
        provider: Provider,
        messages: Messages,
        tools: Tools | None,
        params: dict[str, Any],
        response_format: type[BaseModel] | None,
    ) -> AsyncIterator[TextDelta | ToolCall | Tokens]:
        if provider.kind == "fake":
            return fake.stream(
                ref.model, messages, tools, provider.config, want_json=response_format is not None
            )
        return self._litellm_stream(ref, provider, messages, tools, params, response_format)

    async def _litellm_stream(
        self,
        ref: ModelRef,
        provider: Provider,
        messages: Messages,
        tools: Tools | None,
        params: dict[str, Any],
        response_format: type[BaseModel] | None,
    ) -> AsyncIterator[TextDelta | ToolCall | Tokens]:
        arguments: dict[str, Any] = {
            **call_arguments(provider, self.box),  # credentials: never log `arguments`
            **params,
            "model": ref.model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "timeout": self.timeout_seconds,
            "drop_params": True,  # providers without an option ignore it
        }
        if tools:
            arguments["tools"] = tools
        if response_format is not None:
            arguments["response_format"] = response_format
        stream = await _litellm().acompletion(**arguments)
        async for event in events_from_litellm(stream):
            yield event

    def _usage(
        self,
        ref: ModelRef,
        messages: Messages,
        tokens: Tokens | None,
        started: float,
        *,
        fallback: bool,
    ) -> Usage:
        if tokens is None:  # the provider sent no counts: estimate the question's size
            tokens = Tokens(tokens_in=self._count_tokens(ref, messages), tokens_out=0)
        cost = (
            None
            if self.providers[ref.provider].kind == "fake"
            else estimate_cost(ref.model, tokens.tokens_in, tokens.tokens_out)
        )
        return Usage(
            model=str(ref),
            tokens_in=tokens.tokens_in,
            tokens_out=tokens.tokens_out,
            cost_usd=cost,
            latency_ms=int((time.monotonic() - started) * 1000),
            fallback_used=fallback,
        )

    def _count_tokens(self, ref: ModelRef, messages: Messages) -> int:
        try:
            return int(_litellm().token_counter(model=ref.model, messages=messages))
        except Exception:  # noqa: BLE001 (an estimate only)
            return 0

    async def _record(self, usage: Usage) -> None:
        if self.on_usage is None:
            return
        try:
            await self.on_usage(usage)
        except Exception as error:  # noqa: BLE001 (usage must never break an answer)
            log.warning("model_usage_not_recorded", model=usage.model, error=type(error).__name__)

    async def _try(
        self,
        name: str,
        messages: Messages,
        tools: Tools | None,
        step: str,
        errors: dict[str, str],
    ) -> list[ChatEvent] | None:
        """One Test step without fallbacks: its events, or None (error type in `errors`)."""
        try:
            return [
                event
                async for event in self._first_that_answers(
                    [name], messages, tools, {"max_tokens": 20}
                )
            ]
        except ModelError as error:
            errors[step] = str(error.details.get("error") or error.code)
            return None

    def _context_window(self, name: str) -> int | None:
        try:
            ref = parse_model_ref(name)
            provider = self._provider(ref)
            if provider.kind == "fake":
                value = provider.config.get("context_window")
                return int(value) if value else None
            info = _litellm().get_model_info(ref.model)
            return int(info["max_input_tokens"]) if info.get("max_input_tokens") else None
        except Exception:  # noqa: BLE001 (unknown models have no listed context window)
            return None


def _ping_tool() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": PING_TOOL,
            "description": "Checks that tools work. Call it when asked to.",
            "parameters": {"type": "object", "properties": {}},
        },
    }
