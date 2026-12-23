from __future__ import annotations

import pytest

from lumen.chat.source_intents import match_source_intent


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("add source", ("add", None)),
        ("ADD SOURCES", ("add", None)),
        ("add file", ("add", None)),
        ("upload source", ("add", None)),
        ("create folder HR Policies", ("create_folder", "HR Policies")),
        ("delete sources", ("delete", None)),
        ("remove folder", ("delete", None)),
        ("I want to delete some sources", ("delete", None)),
        ("update source", ("update", None)),
        ("modify source", ("update", None)),
        ("replace source", ("update", None)),
        ("add website https://example.com/docs", ("add_website", "https://example.com/docs")),
        ("Add a website example.com.", ("add_website", "example.com")),
    ],
)
def test_explicit_source_commands(text: str, expected: tuple[str, str | None]) -> None:
    assert match_source_intent(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "How do I add a source?",
        "How do I add a source?",
        "What is the leave policy?",
        "Can I upload a source later?",
        "Please explain how to delete sources",
        "add website",
        "Can you add website https://example.com for me?",
    ],
)
def test_questions_are_not_source_commands(text: str) -> None:
    assert match_source_intent(text) is None
