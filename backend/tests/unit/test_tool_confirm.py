"""Confirming tool calls (task 8.1): only Allow from the person asking runs a call."""

from __future__ import annotations

import asyncio

from lumen.ids import uuid7
from lumen.tools.confirm import Confirmations


def test_allow_from_the_person_asking() -> None:
    async def scenario() -> bool:
        confirmations = Confirmations()
        user, conversation = uuid7(), uuid7()
        pending = confirmations.open(user, conversation, "get_assembly", {"id": "A-1"})
        assert confirmations.pending_for(conversation, user) is pending
        asyncio.get_running_loop().call_later(
            0.05, confirmations.decide, pending.call_id, user, True
        )
        allowed = await confirmations.wait(pending.call_id, seconds=5)
        assert confirmations.pending_for(conversation, user) is None  # forgotten
        return allowed

    assert asyncio.run(scenario()) is True


def test_cancel_another_person_timeout_and_stop_never_allow() -> None:
    async def scenario() -> None:
        confirmations = Confirmations()
        user, other, conversation = uuid7(), uuid7(), uuid7()

        cancelled = confirmations.open(user, conversation, "t", {})
        assert confirmations.decide(cancelled.call_id, user, False)
        assert await confirmations.wait(cancelled.call_id) is False

        foreign = confirmations.open(user, conversation, "t", {})
        assert not confirmations.decide(foreign.call_id, other, True)  # not theirs
        assert await confirmations.wait(foreign.call_id, seconds=0.05) is False  # timed out
        assert not confirmations.decide(foreign.call_id, user, True)  # too late

        stopped = confirmations.open(user, conversation, "t", {})
        stop = asyncio.Event()
        asyncio.get_running_loop().call_later(0.05, stop.set)
        assert await confirmations.wait(stopped.call_id, stop=stop, seconds=5) is False

        assert await confirmations.wait(uuid7()) is False  # unknown call

    asyncio.run(scenario())
