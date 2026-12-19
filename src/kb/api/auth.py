"""Login with the Kickbase account. One Kickbase call per login, then our own session cookie."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from datetime import UTC, datetime

import httpx
from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, SecretStr
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from kb.api.deps import KickbaseLogin, get_factory, get_kickbase_login, get_settings, require_user
from kb.collectors.kickbase_client import KickbaseAuthError
from kb.collectors.models import Budget
from kb.settings import Settings
from kb.storage import models, repo

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


class LoginThrottle:
    """Limits failed logins. Kickbase locks accounts after repeated failures, so we stop early."""

    def __init__(self, max_fail_email: int = 5, max_fail_ip: int = 20, window_s: int = 900) -> None:
        self.max_email, self.max_ip, self.window = max_fail_email, max_fail_ip, window_s
        self._fails: dict[str, list[float]] = defaultdict(list)

    def _recent(self, key: str) -> list[float]:
        cutoff = time.monotonic() - self.window
        self._fails[key] = [t for t in self._fails[key] if t > cutoff]
        return self._fails[key]

    def blocked(self, email: str, ip: str) -> bool:
        return (
            len(self._recent(f"e:{email.lower()}")) >= self.max_email
            or len(self._recent(f"i:{ip}")) >= self.max_ip
        )

    def fail(self, email: str, ip: str) -> None:
        now = time.monotonic()
        self._fails[f"e:{email.lower()}"].append(now)
        self._fails[f"i:{ip}"].append(now)

    def reset(self, email: str) -> None:
        self._fails.pop(f"e:{email.lower()}", None)


throttle = LoginThrottle()


class LoginIn(BaseModel):
    email: str
    password: SecretStr
    remember: bool = False  # consent: store the Kickbase login encrypted for scheduled runs


def _login_enabled(s: Settings) -> bool:
    return bool(s.app_session_secret.get_secret_value() and s.allowed_manager_ids)


@router.post("/auth/login")
def login(
    body: LoginIn,
    request: Request,
    settings: Settings = Depends(get_settings),
    factory: sessionmaker[Session] = Depends(get_factory),
    kb_login: KickbaseLogin = Depends(get_kickbase_login),
) -> dict:
    if not _login_enabled(settings):
        raise HTTPException(503, "login is not configured")
    key = settings.app_encryption_key.get_secret_value()
    if body.remember and not key:
        raise HTTPException(503, "storing credentials is not configured")
    ip = request.client.host if request.client else "?"
    if throttle.blocked(body.email, ip):
        raise HTTPException(429, "too many failed attempts, try again later")

    password = body.password.get_secret_value()
    try:
        client = kb_login(body.email.strip(), password)
    except KickbaseAuthError:
        throttle.fail(body.email, ip)
        raise HTTPException(401, "invalid Kickbase login") from None
    except httpx.HTTPError:
        raise HTTPException(502, "Kickbase is not reachable") from None
    throttle.reset(body.email)

    uid = client.user_id
    if uid is None or uid not in settings.allowed_manager_ids:
        raise HTTPException(403, "this account is not allowed to use the tool")

    now = datetime.now(UTC)
    with factory.begin() as s:
        manager = s.get(models.Manager, uid)
        if manager is None:
            raise HTTPException(403, "this account is not a manager of the tracked league")
        enc = Fernet(key.encode()).encrypt(password.encode()).decode() if body.remember else None
        stmt = insert(models.AppUser).values(
            manager_id=uid,
            kickbase_email=body.email.strip(),
            credentials_enc=enc,
            consent_store_credentials=body.remember,
            last_login_at=now,
        )
        s.execute(
            stmt.on_conflict_do_update(
                index_elements=["manager_id"],
                set_={
                    "kickbase_email": stmt.excluded.kickbase_email,
                    "credentials_enc": stmt.excluded.credentials_enc,  # unchecked box deletes it
                    "consent_store_credentials": stmt.excluded.consent_store_credentials,
                    "credentials_failed_at": None,
                    "last_login_at": now,
                },
            )
        )
        name = manager.name

    try:  # budget needs the user's own token; a failure must not block the login
        budget = Budget.model_validate(client.budget())
        with factory.begin() as s:
            repo.save_budget(s, budget, now, uid)
    except Exception:  # noqa: BLE001
        log.warning("could not fetch budget for manager %s at login", uid)
    finally:
        client.close()

    request.session["user"] = {"manager_id": uid, "name": name}
    return {"manager_id": uid, "name": name, "credentials_stored": body.remember}


@router.post("/auth/logout")
def logout(request: Request) -> dict:
    request.session.clear()
    return {"ok": True}


@router.get("/me")
def me(
    user: dict = Depends(require_user),
    factory: sessionmaker[Session] = Depends(get_factory),
) -> dict:
    with factory() as s:
        app_user = s.get(models.AppUser, user["manager_id"])
        budget = s.scalar(
            select(models.MyBudget.budget)
            .where(models.MyBudget.manager_id == user["manager_id"])
            .order_by(models.MyBudget.fetched_at.desc())
            .limit(1)
        )
        return {
            **user,
            "budget": budget,
            "credentials_stored": bool(app_user and app_user.credentials_enc),
            "auto_trade_enabled": bool(app_user and app_user.auto_trade_enabled),
        }
