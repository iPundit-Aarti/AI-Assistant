"""A widget's own chat settings (task 7.3, DESIGN §5.5, §17.3 Widget), set on the portal's
Widget page: the look (`widgets.appearance`: accent colour, window title), the greeting,
suggested questions and handover switch (`widgets.behaviour`), and the AI model profile.
Anything not set falls back to the general settings (the assistant persona, the default
profile)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg


@dataclass(frozen=True)
class WidgetChat:
    """What a widget changes about the chat. None or empty = the general setting."""

    accent_color: str | None = None  # "#rrggbb"
    title: str | None = None  # the chat window's title; None = the assistant's name
    greeting: str | None = None  # may hold {assistant_name} and {company_name}
    suggested_questions: tuple[str, ...] = ()
    handover_enabled: bool = True  # "Talk to a person" offered in this widget
    model_profile: str | None = None  # the profile's name


def _json(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def widget_chat_from(
    appearance: Any, behaviour: Any, model_profile: str | None = None
) -> WidgetChat:
    """The settings from a `widgets` row's `appearance` and `behaviour` (unknown or
    malformed values are ignored)."""
    look, rules = _json(appearance), _json(behaviour)
    questions = rules.get("suggested_questions")
    if not isinstance(questions, list):
        questions = []
    return WidgetChat(
        accent_color=_text(look.get("accent_color")),
        title=_text(look.get("title")),
        greeting=_text(rules.get("greeting")),
        suggested_questions=tuple(q for q in map(_text, questions) if q),
        handover_enabled=rules.get("handover_enabled", True) is not False,
        model_profile=model_profile,
    )


async def load_widget_chat(conn: asyncpg.Connection, widget_id: uuid.UUID) -> WidgetChat | None:
    """The widget's chat settings, or None if the widget doesn't exist. A deleted profile
    leaves `model_profile` None (the default profile is used)."""
    row = await conn.fetchrow(
        "SELECT w.appearance, w.behaviour, p.name AS profile FROM widgets w "
        "LEFT JOIN model_profiles p ON p.id = w.model_profile_id WHERE w.id = $1",
        widget_id,
    )
    if row is None:
        return None
    return widget_chat_from(row["appearance"], row["behaviour"], row["profile"])
