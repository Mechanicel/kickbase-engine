"""Minimal HTTP API. For now only a health check; dashboard endpoints follow later."""

from __future__ import annotations

from fastapi import FastAPI, Response
from sqlalchemy import text

from kb.storage.db import make_engine

app = FastAPI(title="kickbase-engine", docs_url=None, redoc_url=None, openapi_url=None)
_engine = None


def _db():
    global _engine
    if _engine is None:
        _engine = make_engine()
    return _engine


@app.get("/health")
def health(response: Response) -> dict:
    """200 if the app is up and the database answers, 503 otherwise. Exposes no data."""
    try:
        with _db().connect() as conn:
            conn.execute(text("select 1"))
    except Exception:  # noqa: BLE001 - any failure means "not healthy"
        response.status_code = 503
        return {"status": "error", "db": "down"}
    return {"status": "ok", "db": "up"}
