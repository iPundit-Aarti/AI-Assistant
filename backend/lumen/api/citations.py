"""Citation previews (task 6.1, DESIGN §18): `GET /api/citations/{chunk_id}` returns the
passage behind a citation chip, with access checked again (see `lumen.chat.citations`)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from lumen.access.principals import principals_for
from lumen.api.deps import SignedIn, db_connection, require_user, settings_of
from lumen.chat.citations import load_citation
from lumen.crypto.box import load_box

router = APIRouter(prefix="/api", tags=["chat"])


class CitationOut(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    heading: str | None
    page: int | None
    text: str  # the whole passage
    url: str | None
    updated_at: datetime | None
    source_type: str | None
    source_name: str | None
    origin: Literal["knowledge", "chat_file"]


@router.get("/citations/{chunk_id}")
async def preview_citation(
    chunk_id: uuid.UUID,
    request: Request,
    user: Annotated[SignedIn, Depends(require_user)],
    conn: Annotated[asyncpg.Connection, Depends(db_connection)],
) -> CitationOut:
    """A cited passage the person may read now (404 for anything else)."""
    principals = await principals_for(conn, user.id)
    box = await load_box(conn, settings_of(request))
    preview = await load_citation(conn, box, chunk_id, principals, user.id)
    return CitationOut(
        chunk_id=preview.chunk_id,
        document_id=preview.document_id,
        title=preview.title,
        heading=preview.heading,
        page=preview.page,
        text=preview.text,
        url=preview.url,
        updated_at=preview.updated_at,
        source_type=preview.source_type,
        source_name=preview.source_name,
        origin="chat_file" if preview.origin == "chat_file" else "knowledge",
    )
