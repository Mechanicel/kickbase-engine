"""Who may trade. Real trading is not implemented: the effective mode is always the dry run.

Live trading will need all of these: DRY_RUN=false, the global switch not paused, the user's own
switch on and usable stored credentials.
"""

from __future__ import annotations

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from kb.storage import models as m

KILL_KEY = "trading_paused"
LIVE_IMPLEMENTED = False


def is_paused(s: Session) -> bool:
    row = s.get(m.AppSetting, KILL_KEY)
    return bool(row and row.value.get("paused"))


def set_paused(s: Session, paused: bool, by: str) -> None:
    stmt = insert(m.AppSetting).values(key=KILL_KEY, value={"paused": paused, "by": by})
    s.execute(
        stmt.on_conflict_do_update(index_elements=["key"], set_={"value": stmt.excluded.value})
    )


def blockers(
    *, dry_run_setting: bool, paused: bool, user_enabled: bool, has_credentials: bool
) -> list[str]:
    """Why no real trade would be made. Never empty while live trading is not implemented."""
    out = [] if LIVE_IMPLEMENTED else ["live trading is not built yet"]
    if dry_run_setting:
        out.append("server is in dry-run mode (DRY_RUN)")
    if paused:
        out.append("trading is paused for everyone")
    if not user_enabled:
        out.append("your own switch is off")
    if not has_credentials:
        out.append("no stored Kickbase login (tick the box when signing in)")
    return out
