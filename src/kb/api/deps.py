"""Shared FastAPI dependencies: settings, database, Kickbase login client."""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache

from fastapi import HTTPException, Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from kb.collectors.kickbase_client import KickbaseClient
from kb.settings import Settings, load_settings
from kb.storage.db import make_engine

_engine: Engine | None = None


def engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = make_engine()
    return _engine


@lru_cache
def get_settings() -> Settings:
    return load_settings()


def get_factory() -> sessionmaker[Session]:
    return sessionmaker(engine(), expire_on_commit=False)


# (email, password) -> a logged-in client. Overridden in tests. No raw-response hook on purpose:
# login responses and tokens must never end up in raw_response.
KickbaseLogin = Callable[[str, str], KickbaseClient]


def get_kickbase_login() -> KickbaseLogin:
    s = get_settings()

    def login(email: str, password: str) -> KickbaseClient:
        client = KickbaseClient(
            email, password, s.kickbase_league_id, base_url=s.kickbase_base_url, min_interval=0
        )
        client.login()
        return client

    return login


def require_user(request: Request) -> dict:
    user = request.session.get("user")
    if not user:
        raise HTTPException(status_code=401, detail="not logged in")
    return user
