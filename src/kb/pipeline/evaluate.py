"""Backtests of the baselines on stored history. Nothing is fitted: rules are scored as they are."""

from __future__ import annotations

import statistics as st
from collections import defaultdict
from collections.abc import Callable
from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from kb.pipeline.baselines import Game, daily_returns, points_forecast
from kb.pipeline.points import TeamGame, TeamResult, cases_at, forecast_points
from kb.storage import models as m


def market_value_series(s: Session) -> dict[str, list[float]]:
    """Per player: market values of consecutive days. Gaps and days with value 0 (player not yet in the
    game) split the series; only the longest run is kept."""
    rows = s.execute(
        select(
            m.MarketValueDaily.player_id, m.MarketValueDaily.day, m.MarketValueDaily.market_value
        ).order_by(m.MarketValueDaily.player_id, m.MarketValueDaily.day)
    ).all()
    per: dict[str, list[tuple]] = defaultdict(list)
    for pid, day, v in rows:
        per[pid].append((day, v))
    out: dict[str, list[float]] = {}
    for pid, pts in per.items():
        best: list[float] = []
        cur: list[float] = []
        prev = None
        for day, v in pts:
            if v <= 0 or (prev is not None and (day - prev).days != 1):
                best, cur = (cur if len(cur) > len(best) else best), []
                if v <= 0:
                    prev = None
                    continue
            cur.append(float(v))
            prev = day
        out[pid] = cur if len(cur) > len(best) else best
    return out


def backtest_market_value(
    series: dict[str, list[float]], forecaster: Callable[[list[float], int], float], horizon: int
) -> dict:
    """Walk forward over each series: forecast from data up to t, compare with the real change t -> t+h."""
    ae, ae_zero, hits, nonzero = [], [], 0, 0
    for values in series.values():
        for t in range(4, len(values) - horizon):
            rets = daily_returns(values[: t + 1])
            pred = forecaster(rets, horizon)
            actual = values[t + horizon] / values[t] - 1
            ae.append(abs(pred - actual))
            ae_zero.append(abs(actual))
            if actual != 0:
                nonzero += 1
                hits += (pred > 0) == (actual > 0) and pred != 0
    if not ae:
        return {"n": 0}
    return {
        "n": len(ae),
        "direction_hit": hits / nonzero if nonzero else None,
        "mae": st.mean(ae),
        "mae_zero_change": st.mean(ae_zero),  # reference: predicting "no change"
    }


def points_games(s: Session) -> dict[str, list[Game]]:
    rows = s.execute(
        select(m.MatchPerformance.player_id, m.Fixture.kickoff, m.MatchPerformance.points)
        .join(m.Fixture, m.Fixture.match_id == m.MatchPerformance.match_id)
        .order_by(m.MatchPerformance.player_id, m.Fixture.kickoff)
    ).all()
    out: dict[str, list[Game]] = defaultdict(list)
    for pid, kickoff, pts in rows:
        out[pid].append(Game(kickoff, pts))
    return out


def backtest_points(games: dict[str, list[Game]], *, now) -> dict:
    """For each finished game: forecast from the games before it, compare with the points scored
    (0 if the player did not play). References: last game's points, and the player's mean so far."""
    ae, ae_last, ae_mean, n_games = [], [], [], 0
    for gl in games.values():
        done = [g for g in gl if g.kickoff < now]
        for i in range(5, len(done)):
            past, actual = done[:i], float(done[i].points or 0)
            pred = points_forecast(past, n=5)
            last = float(past[-1].points or 0)
            mean_all = st.mean(float(g.points or 0) for g in past)
            ae.append(abs(pred - actual))
            ae_last.append(abs(last - actual))
            ae_mean.append(abs(mean_all - actual))
            n_games += 1
    if not ae:
        return {"n": 0}
    return {
        "n": n_games,
        "mae": st.mean(ae),
        "mae_last_game": st.mean(ae_last),
        "mae_career_mean": st.mean(ae_mean),
    }


def backtest_points_fixture(
    games: dict[str, list[TeamGame]],
    results: list[TeamResult],
    positions: dict[str, int],
    current_team: dict[str, str | None],
    *,
    first_matchday: int = 5,
) -> dict:
    """The newest season, matchday by matchday: both rules forecast every player's game from what
    was known before the matchday's first kickoff. Actual = points scored, 0 if the player did not
    play. Early matchdays are left out because the season average does not exist yet."""
    finished = [g for gl in games.values() for g in gl if g.finished]
    if not finished:
        return {"n": 0}
    season = max(g.season for g in finished)
    starts: dict[int, object] = {}
    for g in finished:
        if g.season == season and (g.matchday not in starts or g.kickoff < starts[g.matchday]):
            starts[g.matchday] = g.kickoff
    err_rule, err_new, better = [], [], 0
    days = sorted(d for d in starts if d >= first_matchday)
    for day in days:
        cases = [
            c
            for c in cases_at(games, positions, current_team, starts[day])
            if c.coming.season == season and c.coming.matchday == day and c.coming.finished
            if c.past and c.team_id is not None
        ]
        new = forecast_points(cases, results)
        a, b = [], []
        for c in cases:
            actual = float(c.coming.points or 0)
            old = points_forecast([Game(g.kickoff, g.points) for g in c.past], n=5)
            a.append(abs(old - actual))
            b.append(abs(new[c.player_id].value - actual))
        if a:
            better += st.mean(b) < st.mean(a)
            err_rule += a
            err_new += b
    if not err_rule:
        return {"n": 0}
    return {
        "season": season,
        "n": len(err_rule),
        "matchdays": len(days),
        "mae_last5_rule": st.mean(err_rule),
        "mae_fixture_rule": st.mean(err_new),
        "fixture_rule_better_on_matchdays": better,
    }


BERLIN = ZoneInfo("Europe/Berlin")


def value_day_in_effect(moment) -> object:
    """Date of the daily market value point that applied at `moment` (values change at ~22:00 Berlin
    time; the point dated D is valid from D 22:00)."""
    local = moment.astimezone(BERLIN)
    return local.date() if local.hour >= 22 else local.date() - timedelta(days=1)


def bid_premiums(s: Session) -> dict:
    """How far above the market value did the other managers pay in purchases? (price / value - 1)

    Purchases of users who let the engine trade are left out: their bids contain the buffer that is
    derived from this, so it would only confirm itself. Only purchases of players whose market value
    history we have can be used."""
    engine = select(m.Manager.name).join(m.AppUser, m.AppUser.manager_id == m.Manager.id)
    engine = engine.where(m.AppUser.auto_trade_consent_at.is_not(None))
    values = {
        (pid, day): float(v)
        for pid, day, v in s.execute(
            select(
                m.MarketValueDaily.player_id,
                m.MarketValueDaily.day,
                m.MarketValueDaily.market_value,
            )
        )
        if v > 0
    }
    buys = s.execute(
        select(
            m.LeagueTransfer.occurred_at, m.LeagueTransfer.player_id, m.LeagueTransfer.price
        ).where(m.LeagueTransfer.kind == "buy", m.LeagueTransfer.manager_name.not_in(engine))
    ).all()
    prem = []
    for at, pid, price in buys:
        v = values.get((pid, value_day_in_effect(at)))
        if v:
            prem.append(price / v - 1)
    out = {"buys": len(buys), "usable": len(prem)}
    if prem:
        q = st.quantiles(prem, n=10) if len(prem) >= 10 else []
        out |= {
            "median": st.median(prem),
            "mean": st.mean(prem),
            "share_at_value": sum(abs(p) < 0.0005 for p in prem) / len(prem),
            "deciles": q,
            "max": max(prem),
        }
    return out


PRICE_CLASSES = (("cheap (< 2 M)", 0, 2_000_000), ("middle (2-10 M)", 2_000_000, 10_000_000),
                 ("expensive (>= 10 M)", 10_000_000, 10**12))  # fmt: skip


def market_study(s: Session, *, now) -> dict:
    """What happened to every offer seen on the market, per price class: how many were bought, at what
    premium, and how the value moved over the next 3 days. Uses only stored data."""
    values: dict[str, dict] = defaultdict(dict)
    for pid, day, v in s.execute(
        select(
            m.MarketValueDaily.player_id, m.MarketValueDaily.day, m.MarketValueDaily.market_value
        )
    ):
        if v > 0:
            values[pid][day] = float(v)
    buys: dict[str, list] = defaultdict(list)
    for pid, at, price in s.execute(
        select(
            m.LeagueTransfer.player_id, m.LeagueTransfer.occurred_at, m.LeagueTransfer.price
        ).where(m.LeagueTransfer.kind == "buy")
    ):
        buys[pid].append((at, price))
    offers: dict[tuple, dict] = {}
    for ls in s.execute(
        select(
            m.MarketListing.player_id,
            m.MarketListing.fetched_at,
            m.MarketListing.expires_at,
            m.MarketListing.price,
        ).order_by(m.MarketListing.fetched_at)
    ):
        # the same offer is seen several times; its end time is stable to within a minute or two
        key = (ls.player_id, ls.expires_at.replace(minute=0, second=0, microsecond=0))
        offers.setdefault(
            key,
            {"pid": ls.player_id, "first": ls.fetched_at, "end": ls.expires_at, "price": ls.price},
        )

    out = {}
    for label, lo, hi in PRICE_CLASSES:
        group = [o for o in offers.values() if lo <= o["price"] < hi and o["end"] < now]
        premiums, changes, bought = [], [], 0
        for o in group:
            sold = [
                p
                for at, p in buys.get(o["pid"], [])
                if o["first"] <= at <= o["end"] + timedelta(hours=1)
            ]
            if sold:
                bought += 1
                premiums.append(sold[0] / o["price"] - 1)
            day = value_day_in_effect(o["first"])
            series = values.get(o["pid"], {})
            if day in series and day + timedelta(days=3) in series:
                changes.append(series[day + timedelta(days=3)] / series[day] - 1)
        out[label] = {
            "offers_ended": len(group),
            "bought": bought,
            "mean_premium": st.mean(premiums) if premiums else None,
            "mean_value_change_3d": st.mean(changes) if changes else None,
        }
    return out
