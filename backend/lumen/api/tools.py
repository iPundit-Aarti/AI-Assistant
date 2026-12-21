"""Allowing or cancelling a tool call (task 8.1, DESIGN §13 step 2, §18):
`POST /api/tools/confirm/{call_id}`.

The answer's stream sends `confirm_tool` with a `call_id` when a live tool that needs
confirmation is about to run; the chat shows **Allow / Cancel** and sends the choice
here. Only the person whose answer it is can decide (404 for anyone else, and for a call
that is no longer waiting: answered, timed out or stopped).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from lumen.api.deps import NotFound, SignedIn, require_user
from lumen.tools.confirm import Confirmations

router = APIRouter(prefix="/api/tools", tags=["tools"])
User = Annotated[SignedIn, Depends(require_user)]


class ToolDecision(BaseModel):
    allow: bool  # true: Allow; false: Cancel


class DecisionOut(BaseModel):
    call_id: uuid.UUID
    allowed: bool


def confirmations_of(request: Request) -> Confirmations:
    """The tool calls waiting for a decision in this process."""
    confirmations: Confirmations = request.app.state.tool_confirmations
    return confirmations


@router.post("/confirm/{call_id}", response_model=DecisionOut)
async def confirm(
    call_id: uuid.UUID, body: ToolDecision, request: Request, user: User
) -> DecisionOut:
    """Allow or cancel a tool call waiting for this person's decision."""
    if not confirmations_of(request).decide(call_id, user.id, body.allow):
        raise NotFound("This tool call isn't waiting for your decision.")
    return DecisionOut(call_id=call_id, allowed=body.allow)
