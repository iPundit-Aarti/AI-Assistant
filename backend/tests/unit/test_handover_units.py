"""Handover states and triggers (task 10.2 Check, DESIGN §15.1, §15.2): one test per
trigger (a fake clock for the time limit) and invalid transitions raise errors."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from lumen.chat.stream import event_for
from lumen.chat.turn import HandoverOffered, HandoverStarted
from lumen.config import HandoverSettings
from lumen.handover.states import (
    BOT,
    CLOSED,
    LOW_CONFIDENCE,
    THUMBS_DOWN,
    TIME_LIMIT,
    TRANSITIONS,
    USER_REQUEST,
    WAITING,
    WITH_AGENT,
    InvalidTransition,
    change_state,
    check_transition,
)
from lumen.handover.triggers import Facts, decide

START = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
DEFAULTS = HandoverSettings()  # time limit 10 min, 2 low-confidence answers, 2 thumbs-down


def facts(**changes: Any) -> Facts:
    """A fresh conversation with the assistant: nothing has happened yet."""
    values: dict[str, Any] = {
        "state": BOT,
        "stretch_started_at": START,
        "thumbs_up": False,
        "thumbs_down": 0,
        "confidences": (),
        "offered": frozenset(),
    }
    values.update(changes)
    return Facts(**values)


def at(minutes: float) -> datetime:
    """The fake clock: `minutes` after the conversation started."""
    return START + timedelta(minutes=minutes)


# --- Check: one test per trigger -------------------------------------------------------------


def test_trigger_user_request_offers_a_person_whenever_they_ask() -> None:
    assert decide(facts(), DEFAULTS, at(0), wants_human=True) == USER_REQUEST
    assert decide(facts(), DEFAULTS, at(0)) is None


def test_trigger_time_limit_fires_after_n_minutes_unresolved_on_a_fake_clock() -> None:
    assert decide(facts(), DEFAULTS, at(9.99)) is None
    assert decide(facts(), DEFAULTS, at(10)) == TIME_LIMIT
    assert decide(facts(), DEFAULTS, at(45)) == TIME_LIMIT
    # A thumbs-up means the person was helped: not unresolved.
    assert decide(facts(thumbs_up=True), DEFAULTS, at(45)) is None
    # N is a setting; 0 switches the trigger off.
    assert decide(facts(), HandoverSettings(time_limit_minutes=3), at(3)) == TIME_LIMIT
    assert decide(facts(), HandoverSettings(time_limit_minutes=0), at(600)) is None
    # The clock starts again when a person hands the conversation back.
    assert decide(facts(stretch_started_at=at(30)), DEFAULTS, at(35)) is None


def test_trigger_low_confidence_fires_on_two_low_answers_in_a_row() -> None:
    assert decide(facts(confidences=(0.2,)), DEFAULTS, at(1)) is None
    assert decide(facts(confidences=(0.2, 0.1)), DEFAULTS, at(1)) == LOW_CONFIDENCE
    # Newest first: a good answer in between breaks the run.
    assert decide(facts(confidences=(0.2, 0.9, 0.1)), DEFAULTS, at(1)) is None
    assert decide(facts(confidences=(0.9, 0.2, 0.1)), DEFAULTS, at(1)) is None
    # An answer without a confidence (stopped) isn't counted as low.
    assert decide(facts(confidences=(0.2, None)), DEFAULTS, at(1)) is None
    three = HandoverSettings(low_confidence_count=3)
    assert decide(facts(confidences=(0.2, 0.1)), three, at(1)) is None
    assert decide(facts(confidences=(0.2, 0.1, 0.3)), three, at(1)) == LOW_CONFIDENCE
    off = HandoverSettings(low_confidence_count=0)
    assert decide(facts(confidences=(0.1, 0.1, 0.1)), off, at(1)) is None


def test_trigger_thumbs_down_fires_on_the_second_thumbs_down() -> None:
    assert decide(facts(thumbs_down=1), DEFAULTS, at(1)) is None
    assert decide(facts(thumbs_down=2), DEFAULTS, at(1)) == THUMBS_DOWN
    assert decide(facts(thumbs_down=1), HandoverSettings(thumbs_down_count=1), at(1)) == (
        THUMBS_DOWN
    )
    assert decide(facts(thumbs_down=5), HandoverSettings(thumbs_down_count=0), at(1)) is None


# --- How triggers combine ---------------------------------------------------------------------


def test_each_reason_is_offered_once_per_stretch_with_the_assistant() -> None:
    offered = facts(thumbs_down=2, offered=frozenset({THUMBS_DOWN}))
    assert decide(offered, DEFAULTS, at(1)) is None
    # Another trigger can still offer.
    assert decide(offered, DEFAULTS, at(11)) == TIME_LIMIT


def test_when_several_fire_the_person_asking_comes_first_then_thumbs_down() -> None:
    everything = facts(thumbs_down=2, confidences=(0.1, 0.1))
    assert decide(everything, DEFAULTS, at(11), wants_human=True) == USER_REQUEST
    assert decide(everything, DEFAULTS, at(11)) == THUMBS_DOWN
    assert decide(facts(confidences=(0.1, 0.1)), DEFAULTS, at(11)) == LOW_CONFIDENCE


def test_no_offer_unless_the_conversation_is_with_the_assistant() -> None:
    for state in (WAITING, WITH_AGENT, CLOSED):
        assert decide(facts(state=state, thumbs_down=9), DEFAULTS, at(60), wants_human=True) is None


def test_only_limits_which_triggers_count_after_a_thumbs_down() -> None:
    only = frozenset({THUMBS_DOWN})
    assert decide(facts(confidences=(0.1, 0.1)), DEFAULTS, at(60), only=only) is None
    assert decide(facts(thumbs_down=2), DEFAULTS, at(60), only=only) == THUMBS_DOWN


# --- Check: invalid transitions raise errors --------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "event"),
    [
        (BOT, WAITING, "requested"),
        (WAITING, WITH_AGENT, "accepted"),
        (WAITING, BOT, "returned_to_bot"),
        (WAITING, BOT, "no_agent"),
        (WITH_AGENT, BOT, "returned_to_bot"),
        (BOT, CLOSED, "closed"),
        (WAITING, CLOSED, "closed"),
        (WITH_AGENT, CLOSED, "closed"),
    ],
)
def test_the_transitions_of_the_diagram_are_allowed(old: str, new: str, event: str) -> None:
    check_transition(old, new, event)


@pytest.mark.parametrize(
    ("old", "new", "event"),
    [
        (BOT, WITH_AGENT, "accepted"),  # an agent can only take a waiting conversation
        (WITH_AGENT, WAITING, "requested"),
        (CLOSED, BOT, "returned_to_bot"),  # closed is final
        (CLOSED, WAITING, "requested"),
        (CLOSED, CLOSED, "closed"),
        (BOT, BOT, "returned_to_bot"),
        (WAITING, WAITING, "requested"),  # asking twice
        (BOT, WAITING, "accepted"),  # the wrong event for a valid change
        (WITH_AGENT, BOT, "no_agent"),
        ("bot", "lost", "closed"),  # unknown state
    ],
)
def test_invalid_transitions_raise(old: str, new: str, event: str) -> None:
    with pytest.raises(InvalidTransition):
        check_transition(old, new, event)


def test_every_pair_outside_the_diagram_raises() -> None:
    states = (BOT, WAITING, WITH_AGENT, CLOSED)
    for old in states:
        for new in states:
            if (old, new) not in TRANSITIONS:
                with pytest.raises(InvalidTransition):
                    check_transition(old, new, "requested")


def test_an_unknown_reason_raises() -> None:
    with pytest.raises(InvalidTransition):
        check_transition(BOT, WAITING, "requested", "bored")


def test_taking_over_without_an_agent_raises_before_touching_the_database() -> None:
    no_database: Any = None
    with pytest.raises(InvalidTransition):
        asyncio.run(change_state(no_database, uuid.uuid4(), WITH_AGENT, event="accepted"))


def test_invalid_transition_is_a_409_conflict() -> None:
    assert InvalidTransition.status == 409


# --- Stream events (§18.1) --------------------------------------------------------------------


def _parsed(chunks: list[str]) -> tuple[str, Any]:
    (chunk,) = chunks
    lines = dict(line.split(": ", 1) for line in chunk.strip().splitlines())
    return lines["event"], json.loads(lines["data"])


def test_an_offer_is_the_offer_human_event() -> None:
    assert _parsed(event_for(HandoverOffered(LOW_CONFIDENCE))) == (
        "offer_human",
        {"reason": "low_confidence"},
    )


def test_a_started_handover_is_the_handover_event() -> None:
    assert _parsed(event_for(HandoverStarted(USER_REQUEST))) == (
        "handover",
        {"state": "waiting_for_agent", "reason": "user_request"},
    )
