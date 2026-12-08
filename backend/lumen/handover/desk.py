"""Can a person join now? (task 10.4, DESIGN §15.3, §17.2)

- `in_hours`: inside the business hours (`handover.hours`; None = always open). Pure: the
  clock is a parameter.
- `nobody_available`: why nobody can join now: `outside_hours`, or `no_agent` when no
  agent is set to Available; None when someone can.
- `usual_wait_minutes`: the median wait for an agent over the last 30 days, for "Usual
  wait about 2 minutes" (None until some handover was accepted).
- `waiting_since`: when the person asked, while they wait.
- `can_leave_message`: a support address is set and email (SMTP) is set up, so the
  "leave a message" form can work.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

import asyncpg

from lumen.config import BusinessHours, HandoverSettings, Weekday
from lumen.mail import smtp_ready

Unavailable = Literal["outside_hours", "no_agent"]
OUTSIDE_HOURS: Unavailable = "outside_hours"
NO_AGENT: Unavailable = "no_agent"
WEEKDAYS: tuple[Weekday, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
USUAL_WAIT_DAYS = 30


def in_hours(hours: BusinessHours | None, now: datetime) -> bool:
    """True inside the business hours (start included, end excluded) in their time zone."""
    if hours is None:
        return True
    local = now.astimezone(ZoneInfo(hours.timezone))
    span = hours.days.get(WEEKDAYS[local.weekday()])
    if not span:
        return False
    start, end = span.split("-")
    return start <= local.strftime("%H:%M") < end


async def agents_available(conn: asyncpg.Connection) -> bool:
    """True if at least one active agent is set to Available in the agent console."""
    return bool(
        await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM users WHERE is_agent AND status = 'active' "
            "AND agent_status = 'available')"
        )
    )


async def nobody_available(
    conn: asyncpg.Connection, settings: HandoverSettings, now: datetime
) -> Unavailable | None:
    """Why nobody can join now, or None if a person can be asked for."""
    if not in_hours(settings.hours, now):
        return OUTSIDE_HOURS
    if not await agents_available(conn):
        return NO_AGENT
    return None


async def usual_wait_minutes(conn: asyncpg.Connection) -> int | None:
    """The median time from asking to an agent accepting, over the last 30 days, in whole
    minutes rounded up (at least 1); None if no handover was accepted in that time."""
    seconds = await conn.fetchval(
        """
        SELECT percentile_cont(0.5) WITHIN GROUP (
                 ORDER BY extract(epoch FROM a.created_at - r.asked_at))
        FROM handover_events a
        CROSS JOIN LATERAL (
          SELECT max(created_at) AS asked_at FROM handover_events r
          WHERE r.conversation_id = a.conversation_id AND r.event = 'requested'
            AND r.created_at <= a.created_at) r
        WHERE a.event = 'accepted' AND r.asked_at IS NOT NULL
          AND a.created_at > now() - make_interval(days => $1)
        """,
        USUAL_WAIT_DAYS,
    )
    if seconds is None:
        return None
    return max(1, math.ceil(float(seconds) / 60))


async def waiting_since(conn: asyncpg.Connection, conversation_id: uuid.UUID) -> datetime | None:
    """When the person asked for a person, while the conversation waits; else None."""
    value: datetime | None = await conn.fetchval(
        """
        SELECT max(e.created_at) FROM handover_events e
        JOIN conversations c ON c.id = e.conversation_id
        WHERE e.conversation_id = $1 AND e.event = 'requested'
          AND c.state = 'waiting_for_agent'
        """,
        conversation_id,
    )
    return value


async def can_leave_message(conn: asyncpg.Connection, settings: HandoverSettings) -> bool:
    """True if the "leave a message" form can send its email."""
    return bool(settings.support_email) and await smtp_ready(conn)
