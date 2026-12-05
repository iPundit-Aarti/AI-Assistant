"""Small parts of task 6.2 without a database: the greeting, CSV safety, audit search
patterns, provider checks and Ollama names."""

from __future__ import annotations

import pytest

from lumen.api.admin_audit import _like, safe_cell
from lumen.api.admin_models import InvalidModelSettings, ProviderIn, _check_provider
from lumen.chat.prompt import DEFAULT_GREETING, Persona, greeting_text
from lumen.llm import ollama


def test_the_default_greeting_uses_the_names() -> None:
    assert DEFAULT_GREETING == "Hi, I'm {assistant_name}. Ask me anything about {company_name}."
    persona = Persona(assistant_name="Aria", company_name="ABC")
    assert greeting_text(persona) == "Hi, I'm Aria. Ask me anything about ABC."


def test_the_greeting_fills_only_its_two_placeholders_in_one_pass() -> None:
    persona = Persona(
        assistant_name="{company_name}",  # a name that looks like a placeholder stays as is
        company_name="ABC {0}",
        greeting="{assistant_name} at {company_name} {tone} {0} {",
    )
    assert greeting_text(persona) == "{company_name} at ABC {0} {tone} {0} {"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("=SUM(A1)", "'=SUM(A1)"),
        ("+1", "'+1"),
        ("-1", "'-1"),
        ("@cmd", "'@cmd"),
        ("\tx", "'\tx"),
        ("source.create", "source.create"),
        ("", ""),
    ],
)
def test_csv_cells_never_start_a_formula(value: str, expected: str) -> None:
    assert safe_cell(value) == expected


def test_search_text_is_matched_literally() -> None:
    assert _like(None) is None
    assert _like("  ") is None
    assert _like("50%_off\\") == "%50\\%\\_off\\\\%"


def provider(**change: object) -> ProviderIn:
    return ProviderIn.model_validate({"kind": "azure", "name": "Azure prod", **change})


def test_provider_checks() -> None:
    assert _check_provider(provider(name="  Azure prod ")) == "Azure prod"
    assert (
        _check_provider(provider(kind="fake", config={"reply": "x", "anything": 1})) == "Azure prod"
    )
    for bad in (
        provider(name="a:b"),
        provider(config={"temperature": "1"}),
        provider(config={"endpoint": 5}),
        provider(config={"endpoint": "javascript:alert(1)"}),
        provider(secrets={"token": "x"}),
    ):
        with pytest.raises(InvalidModelSettings):
            _check_provider(bad)


def test_ollama_address_and_model_names() -> None:
    assert ollama.base_url(None) == "http://localhost:11434"
    assert ollama.base_url({"endpoint": "http://gpu-box:11434/"}) == "http://gpu-box:11434"
    for good in ("qwen3:4b", "library/qwen3:8b", "hf.co/org/model:Q4_K_M"):
        assert ollama.MODEL_NAME.match(good), good
    for bad in ("", "-rm", "qwen3 4b", "a;b", "x" * 201):
        assert not ollama.MODEL_NAME.match(bad), bad
