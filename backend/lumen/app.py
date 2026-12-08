"""The FastAPI app factory. `lumen serve` runs it with the worker loop in one process."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from lumen.api import (
    admin_access,
    admin_audit,
    admin_connectors,
    admin_datasets,
    admin_documents,
    admin_general,
    admin_jobs,
    admin_models,
    admin_people,
    admin_review,
    admin_roles,
    admin_settings,
    admin_sources,
    admin_widgets,
    agent,
    assistant,
    auth,
    auth_oidc,
    citations,
    conversations,
    health,
    live,
    widget,
)
from lumen.api.cors import WidgetCors
from lumen.api.errors import add_error_handlers
from lumen.auth.limits import LoginLimiter
from lumen.chat.stream import RunningAnswers
from lumen.config import Settings, load_settings
from lumen.db.health import database_status, dsn_for
from lumen.handover.live import Hub
from lumen.jobs.worker import run_worker

POOL_SIZE = 10  # connections for API requests (as lumen_app)
ADMIN_POOL_SIZE = 4  # connections for admin requests (as lumen_admin)
WEB_ROOT = Path(__file__).parent / "web"
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
    "form-action 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'"
)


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
        # Live updates (§15.4): this process's sockets, fed by LISTEN/NOTIFY.
        app.state.live = Hub(settings, app.state.db, dsn_for(settings.database.url, settings))
        app.state.live.start()
        stop = asyncio.Event()
        worker = asyncio.create_task(run_worker(settings, stop)) if start_worker else None
        try:
            yield
        finally:
            stop.set()
            if worker is not None:
                await worker
            await app.state.live.stop()
            await app.state.db.close()
            await app.state.admin_db.close()

    app = FastAPI(title="Lumen", lifespan=lifespan, openapi_url="/api/openapi.json")
    app.state.settings = settings
    app.state.database_status = database_status
    app.state.login_limiter = LoginLimiter()
    app.state.running_answers = RunningAnswers()  # answers being written, for stop
    app.state.search_models = {}  # embedder and reranker for chat, loaded on first use
    app.state.search_models_lock = asyncio.Lock()
    app.state.widget_origins = None  # widgets' allowed sites, for CORS (task 7.2)
    app.add_middleware(WidgetCors)
    add_error_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(auth_oidc.router)
    app.include_router(conversations.router)
    app.include_router(assistant.router)
    app.include_router(citations.router)
    app.include_router(live.router)
    app.include_router(widget.router)
    app.include_router(agent.router)
    for router in (
        admin_sources,
        admin_connectors,
        admin_documents,
        admin_review,
        admin_jobs,
        admin_settings,
        admin_people,
        admin_roles,
        admin_access,
        admin_datasets,
        admin_models,
        admin_general,
        admin_audit,
        admin_widgets,
    ):
        app.include_router(router.router)

    @app.get("/", include_in_schema=False)
    @app.get("/{path:path}", include_in_schema=False)
    async def serve_frontend(path: str = "") -> FileResponse:
        """Serve packaged portal files and fall back to the SPA entry point."""
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)

        root = WEB_ROOT.resolve()
        requested = (root / path).resolve()
        if not requested.is_relative_to(root):
            raise HTTPException(status_code=404)

        if requested.is_file():
            file = requested
            cache_control = (
                "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            )
        elif path == "assets" or path.startswith("assets/"):
            raise HTTPException(status_code=404)
        else:
            file = root / "index.html"
            if not file.is_file():
                raise HTTPException(status_code=404, detail="Portal assets are not installed.")
            cache_control = "no-cache"

        return FileResponse(
            file,
            headers={
                "Cache-Control": cache_control,
                "Content-Security-Policy": CONTENT_SECURITY_POLICY,
            },
        )

    return app


def app_from_environment() -> FastAPI:
    """Factory for `lumen serve --reload`: settings from $LUMEN_CONFIG or the usual places."""
    return create_app(load_settings())
