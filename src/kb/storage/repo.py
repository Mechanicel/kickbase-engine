"""Idempotent write functions (upserts) for the core layer."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from kb.collectors.models import (
    ActivityFeed,
    Budget,
    Market,
    MarketValueHistory,
    PlayerDetails,
    PlayerPerformance,
)
from kb.storage import models as m


def _upsert(s: Session, table, rows: list[dict], keys: list[str]) -> None:
    if not rows:
        return
    stmt = insert(table).values(rows)
    update = {c.name: stmt.excluded[c.name] for c in table.columns if c.name not in keys}
    stmt = (
        stmt.on_conflict_do_update(index_elements=keys, set_=update)
        if update
        else (stmt.on_conflict_do_nothing(index_elements=keys))
    )
    s.execute(stmt)


def save_market(s: Session, market: Market, fetched_at: datetime) -> None:
    players = [
        {
            "id": i.player_id,
            "first_name": i.first_name,
            "last_name": i.last_name,
            "team_id": i.team_id,
            "position": i.position,
            "status": i.status,
        }
        for i in market.items
    ]
    _upsert(s, m.Player.__table__, players, ["id"])
    listings = [
        {
            "fetched_at": fetched_at,
            "player_id": i.player_id,
            "price": i.price,
            "market_value": i.market_value,
            "expires_at": fetched_at + timedelta(seconds=i.expires_in_s),
            "offer_count": i.offer_count,
            "start_prob": i.start_prob,
        }
        for i in market.items
    ]
    _upsert(s, m.MarketListing.__table__, listings, ["fetched_at", "player_id"])


def ensure_manager(s: Session, manager_id: str, name: str, is_me: bool = False) -> None:
    """Insert the manager if unknown; never overwrites an existing row."""
    stmt = insert(m.Manager.__table__).values(id=manager_id, name=name, is_me=is_me)
    s.execute(stmt.on_conflict_do_nothing(index_elements=["id"]))


def save_budget(s: Session, budget: Budget, fetched_at: datetime, manager_id: str) -> None:
    row = {"manager_id": manager_id, "fetched_at": fetched_at, "budget": budget.budget}
    _upsert(s, m.MyBudget.__table__, [row], ["manager_id", "fetched_at"])


def save_market_value_history(s: Session, player_id: str, hist: MarketValueHistory) -> None:
    rows, prev = [], None
    for p in hist.points:
        mv = int(p.market_value)
        rows.append(
            {
                "player_id": player_id,
                "day": p.day,
                "market_value": mv,
                "change_day": None if prev is None else mv - prev,
            }
        )
        prev = mv
    _upsert(s, m.MarketValueDaily.__table__, rows, ["player_id", "day"])


def save_performance(s: Session, player_id: str, perf: PlayerPerformance) -> None:
    fixtures, perfs = {}, []
    for comp in perf.competitions:
        for x in comp.matches:
            fixtures[x.match_id] = {
                "match_id": x.match_id,
                "season": comp.season,
                "matchday": x.matchday,
                "home_id": x.home_id,
                "away_id": x.away_id,
                "kickoff": x.kickoff,
                "home_goals": x.home_goals,
                "away_goals": x.away_goals,
            }
            perfs.append(
                {
                    "player_id": player_id,
                    "match_id": x.match_id,
                    "points": x.points,
                    "minutes": x.minutes,
                    "team_id": x.team_id,
                }
            )
    _upsert(s, m.Fixture.__table__, list(fixtures.values()), ["match_id"])
    _upsert(s, m.MatchPerformance.__table__, perfs, ["player_id", "match_id"])


def save_managers(s: Session, managers: list, my_id: str | None) -> None:
    rows = [{"id": x.manager_id, "name": x.name, "is_me": x.manager_id == my_id} for x in managers]
    _upsert(s, m.Manager.__table__, rows, ["id"])


def save_squad(s: Session, squad, day) -> None:
    """The newest response is the squad of that day: players sold since the last run are removed."""
    s.execute(
        delete(m.SquadSnapshot).where(
            m.SquadSnapshot.manager_id == squad.manager_id, m.SquadSnapshot.snapshot_date == day
        )
    )
    players = [
        {
            "id": p.player_id,
            "first_name": "",
            "last_name": p.last_name,
            "team_id": p.team_id,
            "position": p.position,
            "status": p.status,
        }
        for p in squad.players
    ]
    # do not overwrite first names if already known from the market
    if players:
        stmt = insert(m.Player.__table__).values(players)
        stmt = stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={c: stmt.excluded[c] for c in ("last_name", "team_id", "position", "status")},
        )
        s.execute(stmt)
    rows = [
        {
            "snapshot_date": day,
            "manager_id": squad.manager_id,
            "player_id": p.player_id,
            "market_value": p.market_value,
            "points": p.points,
            "avg_points": p.avg_points,
            "mv_gain_loss": p.mv_gain_loss,
            "lineup_slot": p.lineup_slot,
        }
        for p in squad.players
    ]
    _upsert(s, m.SquadSnapshot.__table__, rows, ["snapshot_date", "manager_id", "player_id"])


def save_player_details(s: Session, d: PlayerDetails, day) -> None:
    """Daily snapshot plus the current status on the player and the team name."""
    if d.team_name:
        _upsert(s, m.Team.__table__, [{"id": d.team_id, "name": d.team_name}], ["id"])
    s.execute(m.Player.__table__.update().where(m.Player.id == d.player_id).values(status=d.status))
    row = {
        "player_id": d.player_id,
        "day": day,
        "status": d.status,
        "status_list": d.status_list,
        "start_prob": d.start_prob,
        "extra": {"mc": d.mc, "cv": d.cv},
    }
    _upsert(s, m.PlayerDaily.__table__, [row], ["player_id", "day"])


# Fields of a feed entry that change while the entry stays the same: Kickbase renames image files
# (player, team, user), and `mv` of "player put on the market" is the market value of today.
VOLATILE_EVENT_KEYS = frozenset({"pim", "tim", "uim", "mv"})


def event_hash(occurred_at: datetime, type_: int, data: dict) -> str:
    """Identity of a feed entry: time, type and the fields that do not change.

    Migration 0012 computes the same key for the rows stored before; keep the two in step.
    """
    stable = {k: v for k, v in data.items() if k not in VOLATILE_EVENT_KEYS}
    at = occurred_at.astimezone(UTC).isoformat()
    raw = json.dumps([at, type_, stable], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode()).hexdigest()


def save_activities(s: Session, feed: ActivityFeed) -> int:
    """Store feed entries (idempotent). Returns how many were new."""
    new = 0
    for a in feed.activities:
        h = event_hash(a.occurred_at, a.type, a.data)
        stmt = (
            insert(m.LeagueEvent)
            .values(event_hash=h, occurred_at=a.occurred_at, type=a.type, data=a.data)
            .on_conflict_do_nothing(index_elements=["event_hash"])
            .returning(m.LeagueEvent.id)
        )
        if s.execute(stmt).first() is None:
            continue
        new += 1
        if (t := a.transfer()) is not None:
            s.execute(
                insert(m.LeagueTransfer)
                .values(event_hash=h, occurred_at=a.occurred_at, **t)
                .on_conflict_do_nothing(index_elements=["event_hash"])
            )
    return new
