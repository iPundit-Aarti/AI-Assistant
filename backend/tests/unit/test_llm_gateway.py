"""LLM gateway (task 5.1, DESIGN §12): fallbacks, timeouts, usage and the Test function,
all with the fake provider (no network)."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import BaseModel

from lumen.crypto.box import Box
from lumen.llm import fake
from lumen.llm.gateway import Gateway, events_from_litellm
from lumen.llm.store import call_arguments, estimate_cost
from lumen.llm.types import (
    ModelConfigError,
    ModelError,
    ModelUnavailable,
    Profile,
    Provider,
    TextDelta,
    Tokens,
    ToolCall,
    Usage,
    parse_model_ref,
)

QUESTION = [{"role": "user", "content": "What is the leave policy?"}]


@pytest.fixture(autouse=True)
def clear_fake_calls() -> Iterator[None]:
    fake.calls.clear()
    yield
    fake.calls.clear()


def fake_provider(**config: Any) -> Provider:
    return Provider(id=uuid.uuid4(), kind="fake", name="Fake", config=config, secrets_enc=None)


def profile(chat: str, fallbacks: list[str] | None = None, **changes: Any) -> Profile:
    values: dict[str, Any] = dict(
        id=uuid.uuid4(),
        name="Default",
        chat_model=chat,
        fallback_models=fallbacks or [],
        helper_model="Fake:fake/chat",
        vision_model=None,
        temperature=0.2,
        max_answer_tokens=1200,
        capabilities={},
        is_default=True,
    )
    values.update(changes)
    return Profile(**values)


def gateway(recorded: list[Usage] | None = None, **config: Any) -> Gateway:
    async def on_usage(usage: Usage) -> None:
        if recorded is not None:
            recorded.append(usage)

    return Gateway(
        providers={"Fake": fake_provider(**config)},
        box=Box({"secrets": os.urandom(32)}),
        timeout_seconds=5.0,
        on_usage=on_usage,
    )


async def collect(gw: Gateway, chosen: Profile, tools: list[dict[str, Any]] | None = None) -> list:
    return [event async for event in gw.stream_chat(chosen, QUESTION, tools)]


# --- Check: primary returns 500 → fallback answers in the same request ----------------------


async def test_check_primary_500_falls_back_in_the_same_request() -> None:
    recorded: list[Usage] = []
    gw = gateway(recorded, reply="Twenty days a year.")
    events = await collect(gw, profile("Fake:fake/error-500", ["Fake:fake/chat"]))

    text = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert text == "Twenty days a year."
    usage = events[-1]
    assert isinstance(usage, Usage)
    assert usage.model == "Fake:fake/chat"
    assert usage.fallback_used is True
    assert usage.tokens_in > 0 and usage.tokens_out > 0
    assert recorded == [usage]
    # The main model is retried once before the fallback is tried (DESIGN §12).
    assert fake.calls == ["fake/error-500", "fake/error-500", "fake/chat"]


@pytest.mark.parametrize("failing", ["fake/timeout", "fake/rate-limit"])
async def test_timeouts_and_rate_limits_also_fall_back(failing: str) -> None:
    events = await collect(gateway(), profile(f"Fake:{failing}", ["Fake:fake/chat"]))
    assert isinstance(events[-1], Usage) and events[-1].model == "Fake:fake/chat"


async def test_each_fallback_is_tried_in_order() -> None:
    chosen = profile("Fake:fake/error-500", ["Fake:fake/timeout", "Fake:fake/chat"])
    events = await collect(gateway(), chosen)
    assert isinstance(events[-1], Usage) and events[-1].model == "Fake:fake/chat"
    assert fake.calls == ["fake/error-500", "fake/error-500", "fake/timeout", "fake/chat"]


async def test_main_model_answering_uses_no_fallback() -> None:
    recorded: list[Usage] = []
    events = await collect(gateway(recorded), profile("Fake:fake/chat", ["Fake:fake/no-tools"]))
    assert isinstance(events[-1], Usage)
    assert events[-1].fallback_used is False
    assert fake.calls == ["fake/chat"]
    assert len(recorded) == 1


async def test_all_models_failing_raises_model_unavailable() -> None:
    with pytest.raises(ModelUnavailable):
        await collect(gateway(), profile("Fake:fake/error-500", ["Fake:fake/timeout"]))


async def test_a_wrong_key_is_not_hidden_by_a_fallback() -> None:
    """Only timeouts, rate limits and server errors fall back (DESIGN §12)."""
    with pytest.raises(ModelError) as caught:
        await collect(gateway(), profile("Fake:fake/auth-error", ["Fake:fake/chat"]))
    assert not isinstance(caught.value, ModelUnavailable)
    assert fake.calls == ["fake/auth-error"]


async def test_a_failure_after_text_was_streamed_does_not_switch_models() -> None:
    gw = gateway(reply="Partial answer")
    with pytest.raises(ModelError):
        await collect(gw, profile("Fake:fake/fail-midway", ["Fake:fake/chat"]))
    assert fake.calls == ["fake/fail-midway"]


async def test_model_errors_never_carry_secrets_or_message_text() -> None:
    with pytest.raises(ModelError) as caught:
        await collect(gateway(), profile("Fake:fake/auth-error"))
    shown = str(caught.value) + repr(caught.value.details)
    assert "leave policy" not in shown


async def test_tool_calls_are_streamed_as_events() -> None:
    tools = [ping_tool("lookup_order")]
    question = [{"role": "user", "content": "Call lookup_order for order 7."}]
    gw = gateway()
    events = [e async for e in gw.stream_chat(profile("Fake:fake/chat"), question, tools)]
    calls = [e for e in events if isinstance(e, ToolCall)]
    assert [c.name for c in calls] == ["lookup_order"]
    assert calls[0].arguments == "{}"


async def test_a_usage_recorder_failure_does_not_break_the_answer() -> None:
    async def broken(usage: Usage) -> None:
        raise RuntimeError("database down")

    gw = Gateway(
        providers={"Fake": fake_provider()},
        box=Box({"secrets": os.urandom(32)}),
        timeout_seconds=5.0,
        on_usage=broken,
    )
    events = await collect(gw, profile("Fake:fake/chat"))
    assert isinstance(events[-1], Usage)


# --- complete_json --------------------------------------------------------------------------


class Title(BaseModel):
    title: str


async def test_complete_json_returns_the_schema_object_from_the_helper_model() -> None:
    recorded: list[Usage] = []
    gw = gateway(recorded, json='{"title": "Leave policy"}')
    result = await gw.complete_json(profile("Fake:fake/chat"), "Name this chat.", Title)
    assert result == Title(title="Leave policy")
    assert recorded and recorded[0].model == "Fake:fake/chat"


async def test_complete_json_rejects_an_answer_that_does_not_fit_the_schema() -> None:
    gw = gateway(json='{"name": 3}')
    with pytest.raises(ModelError):
        await gw.complete_json(profile("Fake:fake/chat"), "Name this chat.", Title)


async def test_complete_json_retries_once_on_a_server_error() -> None:
    gw = gateway(json='{"title": "x"}')
    chosen = profile("Fake:fake/chat", helper_model="Fake:fake/error-500")
    with pytest.raises(ModelUnavailable):
        await gw.complete_json(chosen, "Name this chat.", Title)
    assert fake.calls == ["fake/error-500", "fake/error-500"]


# --- Check: Test fills capabilities for fake models with and without tools -------------------


async def test_check_test_fills_capabilities_for_a_model_with_tools() -> None:
    capabilities = await gateway(context_window=32768).run_test(profile("Fake:fake/chat"))
    assert capabilities["chat"] is True
    assert capabilities["tools"] is True
    assert capabilities["vision"] is False  # fake/chat takes no images
    assert capabilities["context_window"] == 32768
    assert capabilities["errors"] == {"vision": "BadRequestError"}
    assert capabilities["tested_at"]


async def test_check_test_fills_capabilities_for_a_model_without_tools() -> None:
    capabilities = await gateway().run_test(profile("Fake:fake/no-tools"))
    assert capabilities["chat"] is True
    assert capabilities["tools"] is False
    assert capabilities["context_window"] is None


async def test_test_checks_images_on_the_vision_model() -> None:
    chosen = profile("Fake:fake/no-tools", vision_model="Fake:fake/vision")
    capabilities = await gateway().run_test(chosen)
    assert capabilities["vision"] is True
    assert capabilities["errors"] == {}


async def test_test_reports_a_broken_chat_model_without_raising() -> None:
    capabilities = await gateway().run_test(profile("Fake:fake/auth-error"))
    assert capabilities["chat"] is False
    assert capabilities["tools"] is False
    assert capabilities["errors"]["chat"] == "AuthenticationError"


# --- Model names, providers, credentials, cost ---------------------------------------------


def test_model_names_split_at_the_first_colon() -> None:
    ref = parse_model_ref("Local:ollama_chat/qwen3:4b")
    assert (ref.provider, ref.model) == ("Local", "ollama_chat/qwen3:4b")
    assert str(ref) == "Local:ollama_chat/qwen3:4b"


@pytest.mark.parametrize("bad", ["azure/gpt-4o", ":azure/gpt-4o", "Azure prod:", ""])
def test_model_names_without_a_provider_are_rejected(bad: str) -> None:
    with pytest.raises(ModelConfigError):
        parse_model_ref(bad)


async def test_a_model_from_an_unknown_provider_is_a_config_error() -> None:
    with pytest.raises(ModelConfigError):
        await collect(gateway(), profile("Missing:fake/chat"))


def test_credentials_are_decrypted_into_litellm_arguments() -> None:
    box = Box({"secrets": os.urandom(32)})
    sealed = box.encrypt("secrets", b'{"api_key": "sk-test"}')
    azure = Provider(
        id=uuid.uuid4(),
        kind="azure",
        name="Azure prod",
        config={"endpoint": "https://example.openai.azure.com", "api_version": "2024-10-21"},
        secrets_enc=sealed,
    )
    assert call_arguments(azure, box) == {
        "api_base": "https://example.openai.azure.com",
        "api_version": "2024-10-21",
        "api_key": "sk-test",
    }


def test_bedrock_region_and_keys_map_to_litellm_names() -> None:
    box = Box({"secrets": os.urandom(32)})
    sealed = box.encrypt(
        "secrets", b'{"aws_access_key_id": "AKIA1", "aws_secret_access_key": "s", "x": "y"}'
    )
    bedrock = Provider(
        id=uuid.uuid4(),
        kind="bedrock",
        name="AWS",
        config={"region": "eu-west-1"},
        secrets_enc=sealed,
    )
    assert call_arguments(bedrock, box) == {
        "aws_region_name": "eu-west-1",
        "aws_access_key_id": "AKIA1",
        "aws_secret_access_key": "s",
    }  # unknown secret names are never passed on


def test_cost_is_estimated_for_known_models_only() -> None:
    cost = estimate_cost("openai/gpt-4o", 1000, 100)
    assert cost is not None and cost > 0
    assert estimate_cost("azure/my-private-deployment", 1000, 100) is None


async def test_litellm_stream_chunks_become_text_and_usage_events() -> None:
    """The real LiteLLM stream format, from LiteLLM's own offline mock."""
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm  # noqa: PLC0415

    stream = await litellm.acompletion(
        model="openai/gpt-4o",
        messages=QUESTION,
        mock_response="Twenty days.",
        stream=True,
        stream_options={"include_usage": True},
    )
    events = [event async for event in events_from_litellm(stream)]
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "Twenty days."
    assert isinstance(events[-1], Tokens)
    assert events[-1].tokens_out > 0


def ping_tool(name: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": "Test tool.",
            "parameters": {"type": "object", "properties": {}},
        },
    }
