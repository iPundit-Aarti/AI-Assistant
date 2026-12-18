"""Memory and data rights (task 9.1, DESIGN §14.1, §18, §20): `/api/me/…`.

- `GET/PUT /api/me/consent`: the memory policy text, the person's two switches
  (preferences, work context) and whether the consent card must be shown. An answer is
  saved for the policy version the person saw; an outdated one is refused (409) so the
  card shows the new text.
- `GET /api/me/memories`, `DELETE /api/me/memories/{id}`, `DELETE /api/me/memories`: the
  person's own memories (row-level security, §6.4).
- `GET /api/me/export`: everything Lumen keeps about the person, as one JSON file.

Works for web and widget sessions. Anonymous widget visitors have no memory: the card is
never shown and consent is refused. Audits never hold memory or message text.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

import asyncpg
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from lumen import audit
from lumen.api.deps import Conflict, NotFound, SignedIn, db_connection, require_user, settings_of
from lumen.chat.store import list_conversations, list_messages
from lumen.crypto.box import load_box
from lumen.errors import LumenError
from lumen.memory.consent import CATEGORIES, load_consent, save_consent
from lumen.memory.store import delete_all_memories, delete_memory, list_memories
from lumen.runtime_settings import load_runtime_settings

router = APIRouter(prefix="/api/me", tags=["me"])

User = Annotated[SignedIn, Depends(require_user)]
Conn = Annotated[asyncpg.Connection, Depends(db_connection)]
EXPORT_CONVERSATIONS = 10_000


class MemoryUnavailable(LumenError):
    code = "memory_unavailable"
    status = 403


class ConsentOut(BaseModel):
    available: bool  # memory is on and the person isn't an anonymous visitor
    policy_text: str
    policy_version: str
    preferences: bool
    work_context: bool
    needs_answer: bool  # show the consent card


class ConsentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferences: bool
    work_context: bool
    policy_version: str = Field(min_length=1, max_length=20)  # the version the person saw


class MemoryOut(BaseModel):
    id: uuid.UUID
    category: str
    text: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime


class DeletedOut(BaseModel):
    deleted: int


async def _available(conn: asyncpg.Connection, request: Request, user: SignedIn) -> bool:
    settings = await load_runtime_settings(conn, settings_of(request))
    return settings.memory.enabled and not user.anonymous


async def _consent_out(conn: asyncpg.Connection, request: Request, user: SignedIn) -> ConsentOut:
    available = await _available(conn, request, user)
    state = await load_consent(conn, user.id)
    return ConsentOut(
        available=available,
        policy_text=state.policy.text,
        policy_version=state.policy.version,
        preferences="preferences" in state.granted,
        work_context="work_context" in state.granted,
        needs_answer=available and state.needs_answer,
    )


@router.get("/consent")
async def get_consent(request: Request, user: User, conn: Conn) -> ConsentOut:
    """The policy text and the person's choices for its current version."""
    return await _consent_out(conn, request, user)


@router.put("/consent")
async def put_consent(body: ConsentIn, request: Request, user: User, conn: Conn) -> ConsentOut:
    """Save the person's choices (both off is an answer too). 409 if the policy text
    changed since it was shown."""
    if not await _available(conn, request, user):
        raise MemoryUnavailable("Memory isn't available here.")
    state = await load_consent(conn, user.id)
    if body.policy_version != state.policy.version:
        raise Conflict("The memory policy changed. Read the new text and choose again.")
    choices = {"preferences": body.preferences, "work_context": body.work_context}
    async with conn.transaction():
        await save_consent(conn, user.id, choices, state.policy.version)
        await audit.write(
            conn,
            user.id,
            "consent.update",
            target=f"user:{user.id}",
            details={**choices, "policy_version": state.policy.version},
        )
    return await _consent_out(conn, request, user)


@router.get("/memories")
async def get_memories(request: Request, user: User, conn: Conn) -> list[MemoryOut]:
    """The person's memories, newest first."""
    box = await load_box(conn, settings_of(request))
    return [MemoryOut(**vars(m)) for m in await list_memories(conn, box, user.id)]


@router.delete("/memories/{memory_id}", status_code=204)
async def delete_one(memory_id: uuid.UUID, user: User, conn: Conn) -> Response:
    """Delete one memory (404 if the person has none with this id)."""
    async with conn.transaction():
        if not await delete_memory(conn, user.id, memory_id):
            raise NotFound("This memory doesn't exist.")
        await audit.write(conn, user.id, "memory.delete", target=f"memory:{memory_id}")
    return Response(status_code=204)


@router.delete("/memories")
async def delete_all(user: User, conn: Conn) -> DeletedOut:
    """Delete all the person's memories."""
    async with conn.transaction():
        deleted = await delete_all_memories(conn, user.id)
        await audit.write(
            conn, user.id, "memory.delete_all", target=f"user:{user.id}", details={"count": deleted}
        )
    return DeletedOut(deleted=deleted)


@router.get("/export")
async def export(request: Request, user: User, conn: Conn) -> JSONResponse:
    """Everything Lumen keeps about the person (profile, memory choices, memories,
    conversations with their messages) as a JSON file to download."""
    box = await load_box(conn, settings_of(request))
    state = await load_consent(conn, user.id)
    conversations: list[dict[str, Any]] = []
    for row in await list_conversations(conn, user.id, limit=EXPORT_CONVERSATIONS):
        messages = await list_messages(conn, box, row.id)
        conversations.append(
            {
                "id": str(row.id),
                "title": row.title,
                "channel": row.channel,
                "remember": row.remember,
                "started_at": row.started_at.isoformat(),
                "messages": [
                    {"role": m.role, "text": m.text, "created_at": m.created_at.isoformat()}
                    for m in messages
                ],
            }
        )
    data = {
        "exported_at": datetime.now(UTC).isoformat(),
        "user": {"email": user.email, "display_name": user.display_name},
        "memory_consent": {
            "policy_version": state.policy.version,
            **{category: category in state.granted for category in CATEGORIES},
        },
        "memories": [
            {
                "category": m.category,
                "text": m.text,
                "created_at": m.created_at.isoformat(),
                "expires_at": m.expires_at.isoformat(),
            }
            for m in await list_memories(conn, box, user.id)
        ],
        "conversations": conversations,
    }
    await audit.write(conn, user.id, "me.export", target=f"user:{user.id}")
    return JSONResponse(
        data, headers={"Content-Disposition": 'attachment; filename="lumen-my-data.json"'}
    )
