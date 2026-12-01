"""The FastAPI app factory. `lumen serve` runs it with the worker loop in one process."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from lumen.api import health
from lumen.config import Settings, load_settings
from lumen.db.health import database_status
from lumen.jobs.worker import run_worker


def create_app(settings: Settings) -> FastAPI:
    """The web app for these settings; its lifespan runs the worker loop."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()
        worker = asyncio.create_task(run_worker(settings, stop))
        try:
            yield
        finally:
            stop.set()
            await worker

    app = FastAPI(title="Lumen", lifespan=lifespan)
    app.state.settings = settings
    app.state.database_status = database_status
    app.include_router(health.router)
    return app


def app_from_environment() -> FastAPI:
    """Factory for `lumen serve --reload`: settings from $LUMEN_CONFIG or the usual places."""
    return create_app(load_settings())
