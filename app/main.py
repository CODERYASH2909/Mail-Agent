"""FastAPI application factory."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app import __version__
from app.api import auth, routes
from app.config import Settings, get_settings
from app.db import init_db, make_engine, make_session_factory
from app.google.auth import GoogleAuth
from app.security import Crypto
from app.services import runner
from app.services.factory import ServiceFactory
from app.services.scheduler import scheduler_loop

STATIC_DIR = Path(__file__).parent / "static"
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def create_app(settings: Optional[Settings] = None, *, service_factory: Optional[ServiceFactory] = None,
               google: Optional[GoogleAuth] = None, launch_run: Optional[Callable[[int], None]] = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # per-request INFO lines are noise
    engine = make_engine(settings.database_url)
    init_db(engine)
    session_factory = make_session_factory(engine)
    crypto = Crypto(settings.secret_key)
    factory = service_factory or ServiceFactory(settings, crypto)

    def execute(run_id: int) -> None:
        runner.execute_run(run_id, session_factory, factory, settings, crypto)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runner.mark_interrupted(session_factory)
        task = None
        if settings.enable_internal_scheduler:
            task = asyncio.create_task(scheduler_loop(session_factory, execute))
        yield
        if task:
            task.cancel()
        engine.dispose()

    app = FastAPI(title="Mail Agent", version=__version__, lifespan=lifespan, docs_url="/api/docs", redoc_url=None,
                  openapi_url="/api/openapi.json")
    app.state.settings, app.state.crypto = settings, crypto
    app.state.engine, app.state.session_factory = engine, session_factory
    app.state.google = google or GoogleAuth(settings)
    app.state.execute_run = execute
    app.state.launch_run = launch_run or (lambda run_id: runner.launch_in_thread(
        run_id, session_factory, factory, settings, crypto))

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if not request.url.path.startswith("/api/docs") and not request.url.path.startswith("/api/openapi"):
            response.headers.setdefault("Content-Security-Policy", CSP)
        return response

    app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, session_cookie="mail-agent_session",
                       same_site="lax", https_only=settings.cookie_secure, max_age=14 * 24 * 3600)
    app.include_router(auth.router)
    app.include_router(routes.router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    return app


def app_factory() -> FastAPI:
    """Entry point for ``uvicorn app.main:app_factory --factory``."""
    return create_app()
