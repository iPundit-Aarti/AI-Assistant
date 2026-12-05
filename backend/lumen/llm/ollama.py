"""Ollama on the server (DESIGN §12, task 6.2): list the installed models, and download a
new one as a background job (`ollama_pull`), since a download can take many minutes.

Uses Ollama's HTTP API: `GET /api/tags` lists models, `POST /api/pull` streams the
download's progress as one JSON object per line. The job keeps its progress in its own
payload (`status`, `completed`, `total` bytes) for the portal to show.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
import structlog

from lumen.jobs.registry import JobContext, job
from lumen.llm.store import OLLAMA_DEFAULT

log = structlog.get_logger(__name__)

PULL_KIND = "ollama_pull"
LIST_TIMEOUT_SECONDS = 3.0
# A download sends progress often; it may pause between layers but not for this long.
PULL_TIMEOUT_SECONDS = 300.0
PROGRESS_EVERY_SECONDS = 1.0
# Model names like `qwen3:4b`, `library/qwen3:8b` or `hf.co/org/model:Q4_K_M`.
MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:-]{0,199}$")


class OllamaError(Exception):
    """Ollama didn't answer or refused; the message names no secrets."""


@dataclass(frozen=True)
class OllamaModel:
    """An installed model."""

    name: str
    size: int  # bytes
    modified_at: datetime | None


def base_url(config: dict[str, Any] | None) -> str:
    """The provider's endpoint, or Ollama's default address."""
    endpoint = str((config or {}).get("endpoint") or OLLAMA_DEFAULT)
    return endpoint.rstrip("/")


def _modified(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


async def list_models(url: str) -> list[OllamaModel]:
    """Installed models; OllamaError if Ollama doesn't respond at `url`."""
    try:
        async with httpx.AsyncClient(timeout=LIST_TIMEOUT_SECONDS) as client:
            response = await client.get(f"{url}/api/tags")
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise OllamaError(f"Ollama didn't respond ({type(error).__name__}).") from None
    models = data.get("models") if isinstance(data, dict) else None
    return sorted(
        (
            OllamaModel(
                name=str(item.get("name") or item.get("model")),
                size=int(item.get("size") or 0),
                modified_at=_modified(item.get("modified_at")),
            )
            for item in models or []
            if isinstance(item, dict) and (item.get("name") or item.get("model"))
        ),
        key=lambda model: model.name,
    )


async def _save_progress(ctx: JobContext, payload: dict[str, Any]) -> None:
    async with ctx.db.acquire() as conn:
        await conn.execute(
            "UPDATE jobs SET payload = $2::jsonb WHERE id = $1", ctx.job.id, json.dumps(payload)
        )


@job(PULL_KIND, concurrency=1)
async def pull_model(payload: dict[str, Any], ctx: JobContext) -> None:
    """Download `payload["model"]` into the Ollama at `payload["base_url"]`."""
    model = str(payload.get("model", ""))
    url = str(payload.get("base_url", OLLAMA_DEFAULT)).rstrip("/")
    if not MODEL_NAME.match(model):
        raise OllamaError("Not a valid Ollama model name.")
    progress = {**payload, "status": "starting", "completed": 0, "total": 0}
    await _save_progress(ctx, progress)
    last_saved = time.monotonic()
    timeout = httpx.Timeout(PULL_TIMEOUT_SECONDS, connect=10.0)
    async with (
        httpx.AsyncClient(timeout=timeout) as client,
        client.stream("POST", f"{url}/api/pull", json={"model": model, "stream": True}) as response,
    ):
        if response.status_code >= 400:
            raise OllamaError(f"Ollama refused the download (HTTP {response.status_code}).")
        async for line in response.aiter_lines():
            if not line.strip():
                continue
            event = json.loads(line)
            if error := event.get("error"):
                raise OllamaError(f"Ollama couldn't download the model: {str(error)[:200]}")
            progress["status"] = str(event.get("status", progress["status"]))[:100]
            if event.get("total"):
                progress["total"] = int(event["total"])
                progress["completed"] = int(event.get("completed") or 0)
            if time.monotonic() - last_saved >= PROGRESS_EVERY_SECONDS:
                await _save_progress(ctx, progress)
                last_saved = time.monotonic()
    if progress["status"] != "success":
        raise OllamaError("The download stopped before it finished.")
    await _save_progress(ctx, progress)
    log.info("ollama_model_pulled", model=model)
