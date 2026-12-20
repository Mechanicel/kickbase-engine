"""Set the suggested lineup shortly before the matchday starts, for users who switched it on.

Once per user and matchday. Only complete lineups of eleven are sent (the format for empty slots is
unknown). Uses the same safety rules as trading: claim before sending, one attempt, no retry.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from cryptography.fernet import InvalidToken
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from kb.collectors.kickbase_client import (
    KickbaseAuthError,
    KickbaseClient,
    KickbaseError,
    KickbaseUnknownOutcome,
)
from kb.collectors.models import Squad
from kb.pipeline.forecast import latest_points_forecasts
from kb.pipeline.lineup import LineupPlayer, best_lineup, current_lineup
from kb.settings import Settings
from kb.storage import models as m
from kb.trading import switches
from kb.trading.dryrun import next_lock
from kb.trading.executor import user_client

log = logging.getLogger(__name__)

LEAD = timedelta(minutes=100)  # start setting the lineup this long before the first kickoff
TOO_LATE = timedelta(minutes=3)


def _plan(s: Session, squad: Squad):
    points = latest_points_forecasts(s)
    players = [
        LineupPlayer(
            p.player_id,
            p.last_name,
            p.position,
            points.get(p.player_id, 0.0) if p.status == 0 else 0.0,
            p.lineup_slot,
        )
        for p in squad.players
    ]
    return best_lineup(players), current_lineup(players)


def set_lineup_for(
    factory: sessionmaker[Session],
    settings: Settings,
    manager_id: str,
    lock: datetime,
    *,
    make_client: Callable[[Settings, m.AppUser], KickbaseClient] = user_client,
) -> str:
    """Returns what happened: set | unchanged | incomplete | already | off | failed | unknown."""
    with factory() as s:
        user = s.get(m.AppUser, manager_id)
        if switches.lineup_blockers(s, settings, user):
            return "off"
        key = f"lineup-{lock.date().isoformat()}"
        done = s.scalar(
            select(m.TradeAction.id).where(
                m.TradeAction.manager_id == manager_id,
                m.TradeAction.kind == "lineup",
                m.TradeAction.player_id == key,
            )
        )
        if done:
            return "already"
    try:
        client = make_client(settings, user)
        client.login()
    except (KickbaseAuthError, InvalidToken):
        with factory.begin() as s:
            s.get(m.AppUser, manager_id).credentials_failed_at = datetime.now(UTC)
        return "failed"
    try:
        squad = Squad.model_validate(client.squad(manager_id))  # fresh injuries and lineup
        with factory() as s:
            best, current = _plan(s, squad)
        if len(best.players) != 11:
            log.warning(
                "manager %s: only %d players fit a formation, lineup left as it is",
                manager_id,
                len(best.players),
            )
            return "incomplete"
        if current and {p.player_id for p in current.players} == {
            p.player_id for p in best.players
        }:
            return "unchanged"
        with factory.begin() as s:  # claim: one attempt per matchday
            row = (
                insert(m.TradeAction)
                .values(
                    day=datetime.now(UTC).date(),
                    manager_id=manager_id,
                    kind="lineup",
                    player_id=key,
                    amount=0,
                    expected_gain=best.total - (current.total if current else 0.0),
                    mode="live",
                    status="sending",
                    details={
                        "formation": best.formation,
                        "players": [p.player_id for p in best.players],
                    },
                )
                .on_conflict_do_nothing(index_elements=["manager_id", "day", "kind", "player_id"])
                .returning(m.TradeAction.id)
            )
            action_id = s.execute(row).scalar()
        if action_id is None:
            return "already"
        try:
            client.set_lineup(best.formation, [p.player_id for p in best.players])
            status, outcome = "done", "set"
        except KickbaseUnknownOutcome as exc:
            status, outcome = "unknown", "unknown"
            log.error("manager %s: unclear result while setting the lineup: %s", manager_id, exc)
        except KickbaseError as exc:
            status, outcome = "failed", "failed"
            log.error("manager %s: lineup rejected: %s", manager_id, exc)
        with factory.begin() as s:
            s.get(m.TradeAction, action_id).status = status
        return outcome
    finally:
        client.close()


def run_lineups(
    factory: sessionmaker[Session], settings: Settings, *, now: datetime | None = None
) -> dict[str, str]:
    """Called every few minutes; does something only in the window before the next matchday."""
    now = now or datetime.now(UTC)
    with factory() as s:
        lock = next_lock(s, now)
        ids = list(s.scalars(select(m.AppUser.manager_id)))
    if lock is None or not TOO_LATE <= lock - now <= LEAD:
        return {}
    out = {}
    for manager_id in ids:
        try:
            out[manager_id] = set_lineup_for(factory, settings, manager_id, lock)
        except Exception:
            log.exception("setting the lineup failed for manager %s", manager_id)
    return out
