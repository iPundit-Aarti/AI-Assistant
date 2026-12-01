"""Health endpoints: /healthz (the process answers) and /readyz (it can do its work)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, str]


@router.get("/healthz")
async def healthz() -> HealthResponse:
    """The process is up."""
    return HealthResponse(status="ok")


@router.get("/readyz", responses={503: {"model": ReadyResponse}})
async def readyz(request: Request, response: Response) -> ReadyResponse:
    """Ready to serve: the database answers and has pgvector 0.8 or later."""
    status = await request.app.state.database_status(request.app.state.settings)
    summary = status.summary
    if summary != "ok":
        response.status_code = 503
        return ReadyResponse(status="not_ready", checks={"database": summary})
    return ReadyResponse(status="ready", checks={"database": "ok"})
