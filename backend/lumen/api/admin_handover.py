"""The portal's Handover page (task 10.4, DESIGN §17.3 Handover, §15): handover on or
off, when a person is offered (§15.2), business hours, the wait alert, the support email
for the "leave a message" form, and who the agents are.

Settings are saved in the `settings` table under `portal.handover` and used straight
away (`load_runtime_settings`); environment variables still win. The audit log records
which fields changed, never their values.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from lumen import audit
from lumen.api.deps import NotFound, SignedIn, admin_connection, require_admin, settings_of
from lumen.config import HandoverSettings
from lumen.handover.desk import agents_available, in_hours
from lumen.mail import smtp_ready
from lumen.runtime_settings import PORTAL_HANDOVER_KEY, load_runtime_settings

router = APIRouter(prefix="/api/admin/handover", tags=["admin: handover"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]
Address = Annotated[str, Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]


class HandoverPage(BaseModel):
    settings: HandoverSettings
    email_ready: bool  # email (SMTP) is set up on the Settings page
    open_now: bool  # inside business hours right now
    agents_available: bool  # at least one agent is set to Available


class AgentOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str | None
    agent_status: str  # available | away (set by the agent in the console)


class AgentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Address


async def _page(conn: asyncpg.Connection, request: Request) -> HandoverPage:
    settings = (await load_runtime_settings(conn, settings_of(request))).handover
    return HandoverPage(
        settings=settings,
        email_ready=await smtp_ready(conn),
        open_now=in_hours(settings.hours, datetime.now(UTC)),
        agents_available=await agents_available(conn),
    )


@router.get("")
async def get_handover(_: Admin, conn: Conn, request: Request) -> HandoverPage:
    """The handover settings in effect, and whether email, hours and agents are ready."""
    return await _page(conn, request)


@router.put("")
async def update_handover(
    body: HandoverSettings, admin: Admin, conn: Conn, request: Request
) -> HandoverPage:
    """Save the handover settings (all of them)."""
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", PORTAL_HANDOVER_KEY)
        current = (await load_runtime_settings(conn, settings_of(request))).handover
        values = body.model_dump(mode="json")
        old = current.model_dump(mode="json")
        changed = sorted(key for key, value in values.items() if old.get(key) != value)
        await conn.execute(
            """
            INSERT INTO settings (key, value, updated_by) VALUES ($1, $2::jsonb, $3)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
                updated_by = EXCLUDED.updated_by, updated_at = now()
            """,
            PORTAL_HANDOVER_KEY,
            json.dumps(values),
            admin.id,
        )
        await audit.write(
            conn,
            admin.id,
            "settings.handover",
            target="settings:handover",
            details={"fields": changed},
        )
    return await _page(conn, request)


def _agent(row: asyncpg.Record) -> AgentOut:
    return AgentOut(
        id=row["id"],
        email=str(row["email"]),
        display_name=row["display_name"],
        agent_status=row["agent_status"],
    )


@router.get("/agents")
async def list_agents(_: Admin, conn: Conn) -> list[AgentOut]:
    """The people who answer in the agent console, by name."""
    rows = await conn.fetch(
        "SELECT id, email, display_name, agent_status FROM users "
        "WHERE is_agent AND status <> 'deleted' "
        "ORDER BY lower(coalesce(display_name, email::text))"
    )
    return [_agent(row) for row in rows]


@router.post("/agents", status_code=201)
async def add_agent(body: AgentIn, admin: Admin, conn: Conn) -> AgentOut:
    """Make an existing, active person an agent (they start as Away)."""
    row = await conn.fetchrow(
        "UPDATE users SET is_agent = true WHERE email = $1 AND status = 'active' "
        "AND kind <> 'anonymous' RETURNING id, email, display_name, agent_status",
        body.email,
    )
    if row is None:
        raise NotFound("No active person with that email. They need to sign in once first.")
    await audit.write(conn, admin.id, "agent.add", target=f"user:{row['id']}")
    return _agent(row)


@router.delete("/agents/{user_id}", status_code=204)
async def remove_agent(user_id: uuid.UUID, admin: Admin, conn: Conn) -> Response:
    """Stop someone being an agent. Conversations they are answering stay with them
    until they return or close them."""
    removed = await conn.fetchval(
        "UPDATE users SET is_agent = false, agent_status = 'away' "
        "WHERE id = $1 AND is_agent RETURNING id",
        user_id,
    )
    if removed is None:
        raise NotFound("That person isn't an agent.")
    await audit.write(conn, admin.id, "agent.remove", target=f"user:{user_id}")
    return Response(status_code=204)
