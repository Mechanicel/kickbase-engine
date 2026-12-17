"""HTTP API: health check, login, read-only dashboard data, and the built frontend."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.middleware.sessions import SessionMiddleware

from kb.api import auth, data, deps
from kb.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or deps.get_settings()
    app = FastAPI(title="kickbase-engine", docs_url=None, redoc_url=None, openapi_url=None)
    # Without a configured secret the login endpoint answers 503 anyway; a random key keeps
    # the app (and /health) starting, which protects the collector from a missing setting.
    secret = settings.app_session_secret.get_secret_value() or secrets.token_hex(32)
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        https_only=settings.app_cookie_secure,
        same_site="lax",
        max_age=7 * 24 * 3600,
    )
    app.dependency_overrides[deps.get_settings] = lambda: settings
    app.include_router(auth.router)
    app.include_router(data.router)

    @app.get("/health")
    def health(response: Response) -> dict:
        """200 if the app is up and the database answers, 503 otherwise. Exposes no data."""
        try:
            with deps.engine().connect() as conn:
                conn.execute(text("select 1"))
        except Exception:  # noqa: BLE001 - any failure means "not healthy"
            response.status_code = 503
            return {"status": "error", "db": "down"}
        return {"status": "ok", "db": "up"}

    frontend = Path(os.environ.get("FRONTEND_DIR", "/app/frontend"))
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return app


app = create_app()
