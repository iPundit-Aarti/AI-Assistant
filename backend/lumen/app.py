"""The FastAPI app factory. `lumen serve` runs it with the worker loop in one process."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI

from lumen.api import (
    admin_connectors,
    admin_documents,
    admin_jobs,
    admin_review,
    admin_settings,
    admin_sources,
    auth,
    health,
)
from lumen.api.errors import add_error_handlers
from lumen.auth.limits import LoginLimiter
from lumen.config import Settings, load_settings
from lumen.db.health import database_status, dsn_for
from lumen.jobs.worker import run_worker

POOL_SIZE = 10  # connections for API requests (as lumen_app)
ADMIN_POOL_SIZE = 4  # connections for admin requests (as lumen_admin)


def create_app(settings: Settings, *, start_worker: bool = True) -> FastAPI:
    """The web app for these settings; its lifespan opens the database pool and, unless
    `start_worker` is False (tests), runs the worker loop."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # min_size=0: no connection is opened until a request needs one, so the app
        # starts (and /healthz answers) even while the database is down.
        app.state.db = await asyncpg.create_pool(
            dsn_for(settings.database.url, settings), min_size=0, max_size=POOL_SIZE
        )
        # Admin screens (DESIGN §6.4): only routes behind `require_admin` use this pool.
        app.state.admin_db = await asyncpg.create_pool(
            dsn_for(settings.database.admin_url, settings), min_size=0, max_size=ADMIN_POOL_SIZE
        )
        stop = asyncio.Event()
        worker = asyncio.create_task(run_worker(settings, stop)) if start_worker else None
        try:
            yield
        finally:
            stop.set()
            if worker is not None:
                await worker
            await app.state.db.close()
            await app.state.admin_db.close()

    app = FastAPI(title="Lumen", lifespan=lifespan, openapi_url="/api/openapi.json")
    app.state.settings = settings
    app.state.database_status = database_status
    app.state.login_limiter = LoginLimiter()
    add_error_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.router)
    for router in (
        admin_sources,
        admin_connectors,
        admin_documents,
        admin_review,
        admin_jobs,
        admin_settings,
    ):
        app.include_router(router.router)
    return app


def app_from_environment() -> FastAPI:
    """Factory for `lumen serve --reload`: settings from $LUMEN_CONFIG or the usual places."""
    return create_app(load_settings())
