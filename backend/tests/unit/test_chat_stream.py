"""Streaming helpers (task 5.3, DESIGN §18.1): the Server-Sent Events format, the list of
answers being generated (for stop), and stopping a model stream within 1 s."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator

import pytest

from lumen.chat.stream import AnswerRunning, RunningAnswers, sse
from lumen.chat.turn import until_stopped


def test_an_event_is_one_sse_block() -> None:
    assert sse("token", {"text": "line one\nline two"}) == (
        'event: token\ndata: {"text": "line one\\nline two"}\n\n'
    )


def test_only_one_answer_per_conversation_at_a_time() -> None:
    running = RunningAnswers()
    conversation_id = uuid.uuid4()
    stop = running.start(conversation_id)
    with pytest.raises(AnswerRunning):
        running.start(conversation_id)
    assert running.stop(conversation_id) is True
    assert stop.is_set()
    running.finish(conversation_id, stop)
    assert running.stop(conversation_id) is False
    running.start(conversation_id)  # free again


def test_finishing_an_old_answer_leaves_the_next_one_running() -> None:
    """The title is written after an answer has ended (2.9 Check): by then the next
    question may already be running, and the old answer's cleanup must not free it."""
    running = RunningAnswers()
    conversation_id = uuid.uuid4()
    first = running.start(conversation_id)
    running.finish(conversation_id, first)  # the answer is done; its title is being written
    second = running.start(conversation_id)  # the next question is not refused
    running.finish(conversation_id, first)  # the first answer's stream closes at last
    with pytest.raises(AnswerRunning):
        running.start(conversation_id)  # the second answer still counts as running
    assert running.stop(conversation_id) is True
    assert second.is_set()


async def test_check_stop_cancels_a_slow_stream_within_one_second() -> None:
    closed = asyncio.Event()

    async def slow() -> AsyncIterator[int]:
        try:
            yield 1
            await asyncio.sleep(30)  # a model taking its time
            yield 2
        finally:
            closed.set()

    stop = asyncio.Event()
    seen = []
    started = 0.0
    async for value in until_stopped(slow(), stop):
        seen.append(value)
        started = time.monotonic()
        stop.set()
    assert time.monotonic() - started < 1.0
    assert seen == [1]
    assert closed.is_set()  # the model call itself was ended, not left running


async def test_without_a_stop_everything_streams() -> None:
    async def numbers() -> AsyncIterator[int]:
        for value in range(3):
            yield value

    assert [v async for v in until_stopped(numbers(), asyncio.Event())] == [0, 1, 2]
    assert [v async for v in until_stopped(numbers(), None)] == [0, 1, 2]


# --- Pilot fix 2026-12-09: answers in the background, read by polling ------------------------


def test_a_running_answer_is_reported_until_it_finishes() -> None:
    running = RunningAnswers()
    conversation_id = uuid.uuid4()
    assert running.is_running(conversation_id) is False
    stop = running.start(conversation_id)
    assert running.is_running(conversation_id) is True
    running.finish(conversation_id, stop)
    assert running.is_running(conversation_id) is False


def test_a_failure_is_kept_until_the_next_question() -> None:
    running = RunningAnswers()
    conversation_id = uuid.uuid4()
    stop = running.start(conversation_id)
    running.fail(conversation_id, "The AI model didn't respond. Please try again.")
    running.finish(conversation_id, stop)
    assert running.last_error(conversation_id) == "The AI model didn't respond. Please try again."
    running.start(conversation_id)
    assert running.last_error(conversation_id) is None


def test_only_the_newest_failures_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    from lumen.chat import stream

    monkeypatch.setattr(stream, "MAX_ERRORS", 2)
    running = RunningAnswers()
    first, second, third = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for conversation_id in (first, second, third):
        running.fail(conversation_id, "failed")
    assert running.last_error(first) is None
    assert running.last_error(second) == running.last_error(third) == "failed"


async def test_background_answers_are_kept_and_cancelled_when_the_app_stops() -> None:
    running = RunningAnswers()
    cancelled = asyncio.Event()

    async def answer() -> None:
        try:
            await asyncio.sleep(30)  # a slow answer
        except asyncio.CancelledError:
            cancelled.set()
            raise

    task = asyncio.create_task(answer())
    running.keep(task)
    await asyncio.sleep(0)
    await running.cancel_all()
    assert cancelled.is_set()
    assert task.done()
