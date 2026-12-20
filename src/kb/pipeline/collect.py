"""collect_daily: fetch data, secure the raw responses, fill the core tables."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from kb.collectors.kickbase_client import KickbaseClient
from kb.collectors.models import (
    ActivityFeed,
    Budget,
    Market,
    MarketValueHistory,
    PlayerDetails,
    PlayerPerformance,
    Ranking,
    Squad,
)
from kb.storage import models, repo

log = logging.getLogger(__name__)


def collect_daily(
    client: KickbaseClient, factory: sessionmaker[Session], *, history_days: int = 92
) -> dict:
    """Market, budget, all squads of the league, then history + performance for each known player."""
    now = datetime.now(UTC)
    today = now.date()
    market = Market.model_validate(client.market())
    budget = Budget.model_validate(client.budget())
    ranking = Ranking.model_validate(client.ranking())
    my_id = client.me_user_id()
    with factory.begin() as s:
        repo.save_market(s, market, now)
        repo.save_managers(s, ranking.managers, my_id)
        repo.save_budget(s, budget, now, my_id)

    player_ids = {i.player_id for i in market.items}
    for mgr in ranking.managers:
        squad = Squad.model_validate(client.squad(mgr.manager_id))
        with factory.begin() as s:
            repo.save_squad(s, squad, today)
        player_ids |= {p.player_id for p in squad.players}

    for pid in sorted(player_ids):
        hist = MarketValueHistory.parse(client.market_value_history(pid, history_days))
        perf = PlayerPerformance.model_validate(client.performance(pid))
        details = PlayerDetails.model_validate(client.player(pid))
        with factory.begin() as s:
            repo.save_market_value_history(s, pid, hist)
            repo.save_performance(s, pid, perf)
            repo.save_player_details(s, details, today)
        log.info("Player %s stored", pid)
    activities = collect_activities(client, factory)
    return {
        "activities": activities,
        "managers": len(ranking.managers),
        "players": len(player_ids),
        "market_players": len(market.items),
        "budget": budget.budget,
    }


def collect_activities(
    client: KickbaseClient,
    factory: sessionmaker[Session],
    *,
    max_pages: int = 4,
    stop_when_known: bool = True,
) -> dict:
    """Read the league activity feed page by page (newest first) and store new entries.

    Daily use: stops at the first page without anything new. Backfill: reads until the feed is empty.
    """
    new_total, pages = 0, 0
    for page in range(max_pages):
        feed = ActivityFeed.model_validate(client.activities(start=page * 25))
        if not feed.activities:
            break
        pages += 1
        with factory.begin() as s:
            new = repo.save_activities(s, feed)
        new_total += new
        if stop_when_known and new == 0:
            break
    return {"pages": pages, "new_events": new_total}


def backfill_history(
    client: KickbaseClient, factory: sessionmaker[Session], *, days: int = 365
) -> dict:
    """One-off: load a longer market value history (the API offers 92 or 365 days) for all known players."""
    with factory.begin() as s:
        player_ids = sorted(s.scalars(select(models.Player.id)))
    for pid in player_ids:
        hist = MarketValueHistory.parse(client.market_value_history(pid, days))
        with factory.begin() as s:
            repo.save_market_value_history(s, pid, hist)
        log.info("History of player %s stored (%d days)", pid, len(hist.points))
    return {"players": len(player_ids), "days": days}


def collect_market(client: KickbaseClient, factory: sessionmaker[Session]) -> dict:
    """Light run (several times a day): market, budget and the squads of the tool's users."""
    now = datetime.now(UTC)
    market = Market.model_validate(client.market())
    budget = Budget.model_validate(client.budget())
    my_id = client.me_user_id()
    with factory.begin() as s:
        repo.ensure_manager(s, my_id, client.user_name or my_id, is_me=True)
        repo.save_market(s, market, now)
        repo.save_budget(s, budget, now, my_id)
        # squads of the tool's users: their own trades must be known before the next plan
        managers = sorted(set(s.scalars(select(models.AppUser.manager_id))) | {my_id})
    for manager_id in managers:
        squad = Squad.model_validate(client.squad(manager_id))
        with factory.begin() as s:
            repo.save_squad(s, squad, now.date())
    activities = collect_activities(client, factory, max_pages=2)
    return {"market_players": len(market.items), "budget": budget.budget, "activities": activities}


def values_updated(market: Market, *, now: datetime | None = None) -> bool:
    """True if today's market value update has already happened.

    `mv_update_at` is the time of the *next* update. If it is more than 12 h in the
    future, today's update is done (assumption from observation; meant for the evening run).
    """
    now = now or datetime.now(UTC)
    hours = (market.mv_update_at - now).total_seconds() / 3600
    return hours > 12


def recent_kickoff(kickoffs: list[datetime], *, now: datetime | None = None) -> bool:
    """True if a game kicked off between 36 h and 3 h ago (results should be in by now)."""
    now = now or datetime.now(UTC)
    return any(timedelta(hours=3) <= now - k <= timedelta(hours=36) for k in kickoffs)


def collect_matchday(client: KickbaseClient, factory: sessionmaker[Session]) -> dict:
    """After a matchday: refresh points/minutes of all known players. Skips if nothing was played."""
    with factory.begin() as s:
        kickoffs = list(
            s.scalars(
                select(models.Fixture.kickoff).where(
                    models.Fixture.kickoff >= datetime.now(UTC) - timedelta(hours=36)
                )
            )
        )
        player_ids = sorted(s.scalars(select(models.Player.id)))
    if not recent_kickoff(kickoffs):
        return {"skipped": "no recent games", "players": 0}
    for pid in player_ids:
        perf = PlayerPerformance.model_validate(client.performance(pid))
        with factory.begin() as s:
            repo.save_performance(s, pid, perf)
    return {"players": len(player_ids)}
