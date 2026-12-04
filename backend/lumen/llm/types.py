"""Plain data the LLM gateway exchanges (task 5.1, DESIGN §12).

A model is always named `<provider name>:<LiteLLM model>`, for example
`Azure prod:azure/gpt-4o` or `Local:ollama_chat/qwen3:4b` (split at the first ":"),
so each model in a profile can use a different provider's credentials.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from lumen.errors import LumenError


class ModelError(LumenError):
    """An AI model call failed. Never carries message text or credentials."""

    code = "model_error"
    status = 502


class ModelUnavailable(ModelError):
    """The main model and every fallback timed out, were rate-limited or failed."""

    code = "model_unavailable"
    status = 503


class ModelConfigError(ModelError):
    """A profile or model name points at something that isn't set up."""

    code = "model_config"
    status = 400


@dataclass(frozen=True)
class ModelRef:
    """One model: the provider row it uses and the LiteLLM model name."""

    provider: str
    model: str

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


def parse_model_ref(value: str) -> ModelRef:
    """Split `<provider name>:<LiteLLM model>`; ModelConfigError if either part is missing."""
    provider, _, model = value.partition(":")
    if not provider.strip() or not model.strip():
        raise ModelConfigError(
            "A model must be written as '<provider name>:<model>', "
            "for example 'Azure prod:azure/gpt-4o'.",
            {"model": value},
        )
    return ModelRef(provider.strip(), model.strip())


@dataclass(frozen=True)
class Provider:
    """A `model_providers` row. Credentials stay encrypted until a call needs them."""

    id: uuid.UUID
    kind: str
    name: str
    config: dict[str, Any]
    secrets_enc: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Profile:
    """A `model_profiles` row."""

    id: uuid.UUID
    name: str
    chat_model: str
    fallback_models: list[str]
    helper_model: str
    vision_model: str | None
    temperature: float
    max_answer_tokens: int
    capabilities: dict[str, Any]
    is_default: bool


@dataclass(frozen=True)
class TextDelta:
    """A piece of the answer's text."""

    text: str


@dataclass(frozen=True)
class ToolCall:
    """The model asks to run a tool; `arguments` is the JSON text it sent."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class Tokens:
    """Token counts of one model call (internal, before the gateway adds cost and time)."""

    tokens_in: int
    tokens_out: int


@dataclass(frozen=True)
class Usage:
    """What one answered request used; always the last event of `stream_chat`."""

    model: str  # the model that answered, `<provider name>:<LiteLLM model>`
    tokens_in: int
    tokens_out: int
    cost_usd: float | None  # None when the model's price is unknown
    latency_ms: int
    fallback_used: bool


ChatEvent = TextDelta | ToolCall | Usage
