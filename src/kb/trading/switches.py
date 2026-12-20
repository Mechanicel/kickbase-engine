"""Who may trade. A real trade needs all of these: DRY_RUN=false, the global switch not paused,
the user's own switch on (with the risk accepted), usable credentials, and a kind of action (buy or
sell) that was verified once with a real test."""

from __future__ import annotations

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from kb.settings import Settings
from kb.storage import models as m

KILL_KEY = "trading_paused"
VERIFIED_KEY = "verified_{}"  # .format("buy" | "sell")


def _set(s: Session, key: str, value: dict) -> None:
    stmt = insert(m.AppSetting).values(key=key, value=value)
    s.execute(
        stmt.on_conflict_do_update(index_elements=["key"], set_={"value": stmt.excluded.value})
    )


def is_paused(s: Session) -> bool:
    row = s.get(m.AppSetting, KILL_KEY)
    return bool(row and row.value.get("paused"))


def set_paused(s: Session, paused: bool, by: str) -> None:
    _set(s, KILL_KEY, {"paused": paused, "by": by})


def verified_kinds(s: Session) -> set[str]:
    return {
        k
        for k in ("buy", "sell", "lineup")
        if (row := s.get(m.AppSetting, VERIFIED_KEY.format(k))) and row.value.get("ok")
    }


def set_verified(s: Session, kind: str, ok: bool) -> None:
    _set(s, VERIFIED_KEY.format(kind), {"ok": ok})


def is_collector(settings: Settings, user: m.AppUser) -> bool:
    return user.kickbase_email.strip().lower() == settings.kickbase_email.strip().lower()


def has_credentials(settings: Settings, user: m.AppUser) -> bool:
    if is_collector(settings, user):
        return bool(settings.kickbase_password.get_secret_value())
    return bool(
        user.credentials_enc
        and not user.credentials_failed_at
        and settings.app_encryption_key.get_secret_value()
    )


def blockers(s: Session, settings: Settings, user: m.AppUser | None) -> list[str]:
    """Why no real trade would be made for this user. Empty means live."""
    out = []
    if settings.dry_run:
        out.append("server is in dry-run mode (DRY_RUN)")
    if is_paused(s):
        out.append("trading is paused for everyone")
    if user is None or not (user.auto_trade_enabled and user.auto_trade_consent_at):
        out.append("your own switch is off")
    if user is None or not has_credentials(settings, user):
        out.append("no stored Kickbase login (tick the box when signing in)")
    if not verified_kinds(s) & {"buy", "sell"}:
        out.append("neither buying nor selling has been verified with a test yet")
    return out


def lineup_blockers(s: Session, settings: Settings, user: m.AppUser | None) -> list[str]:
    """Why the lineup would not be set automatically. Empty means it will be."""
    out = []
    if settings.dry_run:
        out.append("server is in dry-run mode (DRY_RUN)")
    if is_paused(s):
        out.append("trading is paused for everyone")
    if user is None or not (user.auto_lineup_enabled and user.auto_trade_consent_at):
        out.append("your own lineup switch is off")
    if user is None or not has_credentials(settings, user):
        out.append("no stored Kickbase login (tick the box when signing in)")
    if "lineup" not in verified_kinds(s):
        out.append("setting a lineup has not been verified yet")
    return out
