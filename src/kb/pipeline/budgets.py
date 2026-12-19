"""Daily budget refresh for app users who stored their login. One login per user per day; a
rejected password is flagged and not retried until the user signs in again (lockout risk)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from kb.collectors.kickbase_client import KickbaseAuthError, KickbaseClient
from kb.collectors.models import Budget
from kb.settings import Settings
from kb.storage import models as m
from kb.storage import repo

log = logging.getLogger(__name__)


def refresh_user_budgets(
    factory: sessionmaker[Session],
    settings: Settings,
    *,
    make_client: Callable[[str, str], KickbaseClient] | None = None,
) -> dict[str, str]:
    key = settings.app_encryption_key.get_secret_value()
    if not key:
        return {}
    make = make_client or (
        lambda email, pw: KickbaseClient(
            email,
            pw,
            settings.kickbase_league_id,
            base_url=settings.kickbase_base_url,
            min_interval=1.5,
        )
    )
    with factory() as s:
        users = s.execute(
            select(m.AppUser.manager_id, m.AppUser.kickbase_email, m.AppUser.credentials_enc).where(
                m.AppUser.credentials_enc.is_not(None),
                m.AppUser.credentials_failed_at.is_(None),
                m.AppUser.kickbase_email
                != settings.kickbase_email,  # collector budget is fetched anyway
            )
        ).all()
    result: dict[str, str] = {}
    for manager_id, email, enc in users:
        try:
            password = Fernet(key.encode()).decrypt(enc.encode()).decode()
            client = make(email, password)
            try:
                client.login()
                budget = Budget.model_validate(client.budget())
            finally:
                client.close()
            with factory.begin() as s:
                repo.save_budget(s, budget, datetime.now(UTC), manager_id)
            result[manager_id] = "ok"
        except (KickbaseAuthError, InvalidToken):
            with factory.begin() as s:
                s.get(m.AppUser, manager_id).credentials_failed_at = datetime.now(UTC)
            log.warning("stored login of manager %s was rejected; no further attempts", manager_id)
            result[manager_id] = "rejected"
        except Exception:
            log.exception("budget refresh failed for manager %s", manager_id)
            result[manager_id] = "error"
    return result
