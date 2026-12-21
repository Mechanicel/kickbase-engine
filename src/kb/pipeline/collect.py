"""collect_daily: fetch data, secure the raw responses, fill the core tables."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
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

# Players that are new on the market are loaded during the day, three requests each
MAX_NEW_PLAYERS_PER_RUN = 15


def collect_player(
    client: KickbaseClient,
    factory: sessionmaker[Session],
    player_id: str,
    day,
    *,
    history_days: int = 92,
) -> None:
    """Market value history, games and details of one player."""
    hist = MarketValueHistory.parse(client.market_value_history(player_id, history_days))
    perf = PlayerPerformance.model_validate(client.performance(player_id))
    details = PlayerDetails.model_validate(client.player(player_id))
    with factory.begin() as s:
        repo.save_market_value_history(s, player_id, hist)
        repo.save_performance(s, player_id, perf)
        repo.save_player_details(s, details, day)
    log.info("Player %s stored", player_id)


def players_without_values(s: Session, player_ids: set[str], today: date) -> list[str]:
    """Players whose market values are missing or end before the newest day we have: they are
    new since the last full run and cannot be forecast yet.

    Players already loaded today are left alone: for a few players the history of Kickbase ends a
    day early, loading them again would not change that."""
    if not player_ids:
        return []
    loaded_today = set(
        s.scalars(
            select(models.PlayerDaily.player_id).where(
                models.PlayerDaily.day == today, models.PlayerDaily.player_id.in_(player_ids)
            )
        )
    )
    player_ids = player_ids - loaded_today
    newest = s.scalar(select(func.max(models.MarketValueDaily.day)))
    latest = dict(
        s.execute(
            select(models.MarketValueDaily.player_id, func.max(models.MarketValueDaily.day))
            .where(models.MarketValueDaily.player_id.in_(player_ids))
            .group_by(models.MarketValueDaily.player_id)
        ).all()
    )
    return sorted(p for p in player_ids if newest is None or latest.get(p, date.min) < newest)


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
        collect_player(client, factory, pid, today, history_days=history_days)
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
    """Light run (several times a day): market, budget and the squads of the tool's users.

    Players that appeared since the last full run get their history loaded right away, so that
    an offer can be judged before the evening."""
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
    wanted = {i.player_id for i in market.items}
    for manager_id in managers:
        squad = Squad.model_validate(client.squad(manager_id))
        with factory.begin() as s:
            repo.save_squad(s, squad, now.date())
        wanted |= {p.player_id for p in squad.players}
    with factory() as s:
        new = players_without_values(s, wanted, now.date())
    if len(new) > MAX_NEW_PLAYERS_PER_RUN:
        log.warning("%d new players, loading %d now", len(new), MAX_NEW_PLAYERS_PER_RUN)
        on_market = [i.player_id for i in sorted(market.items, key=lambda i: i.expires_in_s)]
        new.sort(key=lambda p: on_market.index(p) if p in on_market else len(on_market))
    for pid in new[:MAX_NEW_PLAYERS_PER_RUN]:  # offers that end first come first
        collect_player(client, factory, pid, now.date())
    activities = collect_activities(client, factory, max_pages=2)
    return {
        "market_players": len(market.items),
        "budget": budget.budget,
        "new_players": min(len(new), MAX_NEW_PLAYERS_PER_RUN),
        "activities": activities,
    }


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
