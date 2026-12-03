"""**View as** (DESIGN §6.5, task 4.4): `POST /api/admin/access/view-as {user_id,
question}` runs the search exactly as that person would (their principals, the
`lumen_app` login, row-level security, every lock) and returns what they would see, with
the principals that granted each result. Admins use it to answer "why can (or can't)
Priya see this?". Every use is audited (the question only as a hash, never its text).
Security critical; behind `require_admin`."""

from __future__ import annotations

import hashlib
import uuid
from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator

from lumen import audit
from lumen.access.principals import load_principals
from lumen.api.admin_people import PersonRef
from lumen.api.deps import NotFound, SignedIn, admin_connection, require_admin, settings_of
from lumen.search.query import search as run_search

router = APIRouter(prefix="/api/admin/access", tags=["admin: access"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]


class ViewAsIn(BaseModel):
    user_id: uuid.UUID
    question: str = Field(min_length=1, max_length=500)

    @field_validator("question")
    @classmethod
    def nonempty_question(cls, value: str) -> str:
        question = value.strip()
        if not question:
            raise ValueError("Enter a question.")
        return question


class ViewAsResult(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    external_id: str
    heading: str | None
    page: int | None
    text: str
    access: list[str]
    granted_by: list[str]  # the person's principals that match the passage's access
    access_from: str  # where the document's access comes from (DESIGN §6.3)
    score: float
    rerank_score: float | None


class ViewAsOut(BaseModel):
    user: PersonRef
    principals: list[str]  # empty: the person can't see anything (suspended or deleted)
    results: list[ViewAsResult]


@router.post("/view-as")
async def view_as(body: ViewAsIn, request: Request, admin: Admin, conn: Conn) -> ViewAsOut:
    """What `user_id` would find for `question`, and which of their principals let them
    see each result. Their principals are read now (not from the 60 s cache)."""
    person = await conn.fetchrow(
        "SELECT id, email, display_name, status FROM users WHERE id = $1", body.user_id
    )
    if person is None:
        raise NotFound("Person not found.")
    principals = sorted(await load_principals(conn, body.user_id))
    # The same search a person's own request runs: as `lumen_app`, in their user session,
    # filtered in SQL, checked by row-level security and again in Python (DESIGN §6.4).
    results = await run_search(settings_of(request), body.question, principals)
    await audit.write(
        conn,
        admin.id,
        "access.view_as",
        target=f"user:{body.user_id}",
        details={
            "query_hash": hashlib.sha256(body.question.encode()).hexdigest(),
            "results": len(results),
        },
    )
    return ViewAsOut(
        user=PersonRef(**dict(person)),
        principals=principals,
        results=[
            ViewAsResult(
                chunk_id=item.ranked.hit.chunk_id,
                document_id=item.ranked.hit.document_id,
                title=item.ranked.hit.title,
                external_id=item.ranked.hit.external_id,
                heading=item.ranked.hit.heading,
                page=item.ranked.hit.page,
                text=item.ranked.hit.text,
                access=item.ranked.hit.access,
                granted_by=item.visible_because,
                access_from=item.access_from,
                score=item.ranked.hit.score,
                rerank_score=item.ranked.rerank_score,
            )
            for item in results
        ],
    )
