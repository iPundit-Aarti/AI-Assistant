"""Confirming tool calls (task 8.1, DESIGN §13 step 2, AGENTS §2 rule 10).

A tool with `needs_confirmation` runs only after the person allows the call. The turn
opens a pending confirmation, streams `confirm_tool` with its `call_id`, and waits; the
person answers with `POST /api/tools/confirm/{call_id}` (Allow or Cancel). Only the
person who asked may answer. No answer within `WAIT_SECONDS`, a stopped answer, or the
app stopping all count as Cancel: the call never runs without an Allow.

Pending confirmations live in this process, like the answers being written (`lumen serve`
runs the app in one process, DESIGN §21). `pending_for` lets a polling caller (the
portal bridge) see the question too.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from dataclasses import dataclass, field
from typing import Any

from lumen.ids import uuid7

WAIT_SECONDS = 300.0  # how long a call waits for Allow or Cancel


@dataclass
class PendingCall:
    """A tool call waiting for the person's Allow or Cancel."""

    call_id: uuid.UUID
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    name: str
    arguments: dict[str, Any]
    decision: asyncio.Future[bool] = field(repr=False)


class Confirmations:
    """The tool calls waiting for a decision in this process."""

    def __init__(self) -> None:
        self._pending: dict[uuid.UUID, PendingCall] = {}

    def open(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        name: str,
        arguments: dict[str, Any],
    ) -> PendingCall:
        """Register a call that needs the person's decision."""
        pending = PendingCall(
            call_id=uuid7(),
            user_id=user_id,
            conversation_id=conversation_id,
            name=name,
            arguments=arguments,
            decision=asyncio.get_running_loop().create_future(),
        )
        self._pending[pending.call_id] = pending
        return pending

    async def wait(
        self,
        call_id: uuid.UUID,
        *,
        stop: asyncio.Event | None = None,
        seconds: float = WAIT_SECONDS,
    ) -> bool:
        """True only if the person allowed the call; False on Cancel, on `stop`, after
        `seconds` without an answer, or if the call is unknown. The call is forgotten."""
        pending = self._pending.get(call_id)
        if pending is None:
            return False
        waiters: set[asyncio.Future[Any]] = {pending.decision}
        stopper = asyncio.ensure_future(stop.wait()) if stop is not None else None
        if stopper is not None:
            waiters.add(stopper)
        try:
            await asyncio.wait(waiters, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
            decision = pending.decision
            return decision.done() and not decision.cancelled() and decision.result() is True
        finally:
            if stopper is not None:
                stopper.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await stopper
            self._pending.pop(call_id, None)
            if not pending.decision.done():
                pending.decision.cancel()

    def decide(self, call_id: uuid.UUID, user_id: uuid.UUID, allow: bool) -> bool:
        """Record the person's Allow (`allow`) or Cancel. False if there is no such call
        waiting for this person (another person's call is never found)."""
        pending = self._pending.get(call_id)
        if pending is None or pending.user_id != user_id or pending.decision.done():
            return False
        pending.decision.set_result(allow)
        return True

    def pending_for(self, conversation_id: uuid.UUID, user_id: uuid.UUID) -> PendingCall | None:
        """The call waiting for this person's decision in the conversation, if any."""
        for pending in self._pending.values():
            if (
                pending.conversation_id == conversation_id
                and pending.user_id == user_id
                and not pending.decision.done()
            ):
                return pending
        return None
