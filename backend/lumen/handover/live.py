"""Live updates (task 10.1, DESIGN §15.4): the WebSocket hub of one API process.

Events: `message.new`, `conversation.state` (with the agent's name once a person handles
it, task 10.3), `queue.changed`; `agent.typing` isn't sent yet. Whoever changes something
calls `events.publish(conn, ...)`, which sends a Postgres `NOTIFY lumen_live` with IDs
only. Every API process `LISTEN`s (the sending one too), reads the details from the
database and sends them to its own sockets, so one or several API processes work the same
way.

Security critical: who may follow a conversation is checked when a socket subscribes and
again for every event (§5.4: a person follows only their own conversations; an agent only
those waiting in the queue or assigned to them; only agents follow the queue).
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import asyncpg
import structlog

from lumen.chat.store import get_message
from lumen.config import Settings
from lumen.crypto.box import load_box
from lumen.handover.console import handling_agent_name
from lumen.handover.events import CHANNEL, CONVERSATION_STATE, MESSAGE_NEW, QUEUE_CHANGED, parse

log = structlog.get_logger(__name__)

RETRY_SECONDS = 2.0  # wait before listening again after the database connection was lost
SEND_SECONDS = 5.0  # a socket that takes longer to take an event is dropped
MAX_SUBSCRIPTIONS = 50  # conversations one socket may follow


# --- Who may follow what -----------------------------------------------------------------------


@dataclass(frozen=True)
class ConversationAccess:
    """The parts of a conversation that decide who may follow it."""

    user_id: uuid.UUID
    agent_id: uuid.UUID | None
    state: str


async def conversation_access(
    conn: asyncpg.Connection, conversation_id: uuid.UUID
) -> ConversationAccess | None:
    """Who owns the conversation and who handles it, or None if it doesn't exist."""
    row = await conn.fetchrow(
        "SELECT user_id, agent_id, state FROM conversations WHERE id = $1", conversation_id
    )
    if row is None:
        return None
    return ConversationAccess(row["user_id"], row["agent_id"], row["state"])


def may_follow(access: ConversationAccess, user_id: uuid.UUID, is_agent: bool) -> bool:
    """The owner always; an agent while it waits in the queue or is assigned to them."""
    if access.user_id == user_id:
        return True
    return is_agent and (access.agent_id == user_id or access.state == "waiting_for_agent")


# --- One process's sockets ---------------------------------------------------------------------


@dataclass(eq=False)
class Subscriber:
    """One open socket: who it belongs to and what it follows."""

    user_id: uuid.UUID
    is_agent: bool
    send_json: Callable[[dict[str, Any]], Awaitable[None]]
    conversations: set[uuid.UUID] = field(default_factory=set)
    queue: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def send(self, event: dict[str, Any]) -> None:
        """Send one event (one at a time, so events keep their order)."""
        async with self.lock:
            await self.send_json(event)


class Hub:
    """This process's sockets and its `LISTEN` connection."""

    def __init__(self, settings: Settings, pool: asyncpg.Pool, dsn: str) -> None:
        self.settings = settings
        self.pool = pool
        self.dsn = dsn
        self.subscribers: set[Subscriber] = set()
        self.ready = asyncio.Event()  # set while listening
        self._events: asyncio.Queue[dict[str, str]] = asyncio.Queue()
        self._tasks: list[asyncio.Task[None]] = []

    def start(self) -> None:
        """Start listening and delivering (in the background; the database may be down)."""
        self._tasks = [
            asyncio.create_task(self._listen()),
            asyncio.create_task(self._deliver_all()),
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    def add(self, subscriber: Subscriber) -> None:
        self.subscribers.add(subscriber)

    def remove(self, subscriber: Subscriber) -> None:
        self.subscribers.discard(subscriber)

    def sockets_of(self, user_id: uuid.UUID) -> int:
        """How many sockets this person has open in this process (task 11.2)."""
        return sum(1 for subscriber in self.subscribers if subscriber.user_id == user_id)

    async def _listen(self) -> None:
        """Keep a `LISTEN` connection open, reconnecting while the database is away (a
        failure is logged once, not at every retry)."""
        failing = False
        while True:
            conn: asyncpg.Connection | None = None
            try:
                conn = await asyncpg.connect(self.dsn)
                lost = asyncio.Event()
                conn.add_termination_listener(lambda _conn, event=lost: event.set())
                await conn.add_listener(CHANNEL, self._on_notify)
                self.ready.set()
                failing = False
                await lost.wait()
                log.warning("live_listener_lost")
            except (OSError, asyncpg.PostgresError) as error:
                if not failing:
                    log.warning("live_listener_failed", error=type(error).__name__)
                failing = True
            finally:
                self.ready.clear()
                if conn is not None and not conn.is_closed():
                    await conn.close()
            await asyncio.sleep(RETRY_SECONDS)

    def _on_notify(self, conn: Any, pid: int, channel: str, payload: str) -> None:
        event = parse(payload)
        if event is not None:
            self._events.put_nowait(event)

    async def _deliver_all(self) -> None:
        """One event at a time, in the order the database sent them."""
        while True:
            event = await self._events.get()
            try:
                await self.deliver(event)
            except Exception as error:  # noqa: BLE001 (one bad event must not stop the hub)
                log.warning("live_delivery_failed", error=type(error).__name__)

    async def deliver(self, event: dict[str, str]) -> None:
        """Send one event to this process's sockets that may see it."""
        if event["kind"] == QUEUE_CHANGED:
            for subscriber in [s for s in self.subscribers if s.queue and s.is_agent]:
                await self._send(subscriber, {"type": QUEUE_CHANGED})
            return
        conversation_id = uuid.UUID(event["conversation_id"])
        followers = [s for s in self.subscribers if conversation_id in s.conversations]
        if not followers:
            return
        async with self.pool.acquire() as conn:
            access = await conversation_access(conn, conversation_id)
            if access is None:
                return
            followers = [s for s in followers if may_follow(access, s.user_id, s.is_agent)]
            if not followers:
                return
            data = await self._details(conn, event, conversation_id, access)
        if data is None:
            return
        for subscriber in followers:
            await self._send(subscriber, data)

    async def _details(
        self,
        conn: asyncpg.Connection,
        event: dict[str, str],
        conversation_id: uuid.UUID,
        access: ConversationAccess,
    ) -> dict[str, Any] | None:
        if event["kind"] == CONVERSATION_STATE:
            data: dict[str, Any] = {
                "type": CONVERSATION_STATE,
                "conversation_id": str(conversation_id),
                "state": access.state,
            }
            if access.state == "with_agent":  # who the person is talking to (task 10.3)
                data["agent_name"] = await handling_agent_name(conn, conversation_id)
            return data
        if "message_id" not in event:
            return None
        box = await load_box(conn, self.settings)
        message = await get_message(conn, box, conversation_id, uuid.UUID(event["message_id"]))
        if message is None:
            return None
        return {
            "type": MESSAGE_NEW,
            "conversation_id": str(conversation_id),
            "message": {
                "id": str(message.id),
                "role": message.role,
                "text": message.text,
                "citations": message.citations,
                "confidence": message.confidence,
                "attachments": message.attachments,
                "author_name": message.author_name,  # an agent's reply (task 10.3)
                "created_at": message.created_at.isoformat(),
            },
        }

    async def _send(self, subscriber: Subscriber, event: dict[str, Any]) -> None:
        try:
            await asyncio.wait_for(subscriber.send(event), SEND_SECONDS)
        except Exception:  # noqa: BLE001 (a closed or stuck socket is dropped)
            self.remove(subscriber)
