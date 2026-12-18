"""Backtests of the baselines on stored history. Nothing is fitted: rules are scored as they are."""

from __future__ import annotations

import statistics as st
from collections import defaultdict
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from kb.pipeline.baselines import Game, daily_returns, points_forecast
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
