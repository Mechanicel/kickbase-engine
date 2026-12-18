"""Daily forecast jobs: build_features -> predict -> recommend. Everything is read from and written
to the database (no Kickbase calls), so these jobs are cheap and can be re-run at any time."""

from __future__ import annotations

import logging
import math
import statistics as st
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from kb.pipeline.baselines import (
    MODEL_MV,
    MODEL_POINTS,
    MV_DECAY,
    MV_WINDOW,
    Game,
    daily_returns,
    momentum_forecast,
    points_forecast,
    points_stats,
    trend_streak,
)
from kb.storage import models as m

log = logging.getLogger(__name__)

TARGET_MV = "market_value_pct"
TARGET_POINTS = "points_next_game"
BUY_MIN_PCT = 0.02  # recommend buying if the 3-day forecast is at least +2 %
SELL_MAX_PCT = -0.02  # recommend selling if the 3-day forecast is at most -2 %
MAX_BUYS = 5
SERIES_DAYS = 30


@dataclass
class PlayerState:
    player: m.Player
    last_day: date
    values: list[float]
    rets: list[float]
    past_games: list[Game] = field(default_factory=list)
    next_kickoff: datetime | None = None


def load_states(s: Session, now: datetime) -> dict[str, PlayerState]:
    """Latest consecutive market value run and game history per player."""
    players = {p.id: p for p in s.scalars(select(m.Player))}
    since = (now - timedelta(days=SERIES_DAYS + 2)).date()
    rows = s.execute(
        select(
            m.MarketValueDaily.player_id, m.MarketValueDaily.day, m.MarketValueDaily.market_value
        )
        .where(m.MarketValueDaily.day >= since)
        .order_by(m.MarketValueDaily.player_id, m.MarketValueDaily.day)
    ).all()
    per: dict[str, list[tuple[date, float]]] = defaultdict(list)
    for pid, day, v in rows:
        if v > 0:  # 0 = player not yet in the game
            per[pid].append((day, float(v)))
    games: dict[str, list[tuple[datetime, int | None]]] = defaultdict(list)
    for pid, kickoff, pts in s.execute(
        select(m.MatchPerformance.player_id, m.Fixture.kickoff, m.MatchPerformance.points)
        .join(m.Fixture, m.Fixture.match_id == m.MatchPerformance.match_id)
        .order_by(m.MatchPerformance.player_id, m.Fixture.kickoff)
    ):
        games[pid].append((kickoff, pts))
    out: dict[str, PlayerState] = {}
    for pid, pts in per.items():
        if pid not in players:
            continue
        run = [pts[-1]]  # walk back while days are consecutive
        for prev in reversed(pts[:-1]):
            if (run[0][0] - prev[0]).days != 1:
                break
            run.insert(0, prev)
        values = [v for _, v in run]
        past = [Game(k, p) for k, p in games.get(pid, []) if k < now]
        future = [k for k, _ in games.get(pid, []) if k >= now]
        out[pid] = PlayerState(
            players[pid],
            run[-1][0],
            values,
            daily_returns(values),
            past,
            min(future) if future else None,
        )
    return out


def _upsert(s: Session, table, rows: list[dict], keys: list[str]) -> None:
    if not rows:
        return
    stmt = insert(table).values(rows)
    update = {
        c.name: stmt.excluded[c.name]
        for c in table.columns
        if c.name not in keys and c.name != "id"
    }
    s.execute(stmt.on_conflict_do_update(index_elements=keys, set_=update))


def build_features(s: Session, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    rows = []
    for pid, st_ in load_states(s, now).items():
        avg, share = points_stats(st_.past_games, n=5)
        r = st_.rets
        rows.append(
            {
                "player_id": pid,
                "day": st_.last_day,
                "features": {
                    "mv": st_.values[-1],
                    "ret_1d": r[-1] if r else None,
                    "ret_3d_mean": sum(r[-3:]) / len(r[-3:]) if r else None,
                    "ret_7d_mean": sum(r[-7:]) / len(r[-7:]) if r else None,
                    "streak": trend_streak(r),
                    "points_avg5": avg,
                    "played_share5": share,
                    "status": st_.player.status,
                    "position": st_.player.position,
                    "team_id": st_.player.team_id,
                    "days_to_next_game": (
                        (st_.next_kickoff - now).total_seconds() / 86400
                        if st_.next_kickoff
                        else None
                    ),
                },
            }
        )
    _upsert(s, m.FeaturesDaily.__table__, rows, ["player_id", "day"])
    return len(rows)


def predict(s: Session, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    rows = []
    for pid, st_ in load_states(s, now).items():
        for h in (1, 3):
            rows.append(
                {
                    "model_version": MODEL_MV,
                    "player_id": pid,
                    "made_on": st_.last_day,
                    "target": TARGET_MV,
                    "horizon_days": h,
                    "value": momentum_forecast(
                        st_.rets, horizon=h, window=MV_WINDOW, decay=MV_DECAY
                    ),
                }
            )
        if st_.next_kickoff is not None:
            days = max(0, math.ceil((st_.next_kickoff - now).total_seconds() / 86400))
            rows.append(
                {
                    "model_version": MODEL_POINTS,
                    "player_id": pid,
                    "made_on": st_.last_day,
                    "target": TARGET_POINTS,
                    "horizon_days": days,
                    "value": points_forecast(st_.past_games, n=5),
                }
            )
    _upsert(
        s,
        m.Prediction.__table__,
        rows,
        ["model_version", "player_id", "made_on", "target", "horizon_days"],
    )
    return len(rows)


def latest_mv_forecasts(s: Session) -> dict[str, dict[int, float]]:
    """Newest market value forecasts per player: {player_id: {horizon: pct}}."""
    last = (
        select(m.Prediction.player_id, func.max(m.Prediction.made_on).label("d"))
        .where(m.Prediction.model_version == MODEL_MV, m.Prediction.target == TARGET_MV)
        .group_by(m.Prediction.player_id)
        .subquery()
    )
    rows = s.execute(
        select(m.Prediction.player_id, m.Prediction.horizon_days, m.Prediction.value)
        .join(
            last, (m.Prediction.player_id == last.c.player_id) & (m.Prediction.made_on == last.c.d)
        )
        .where(m.Prediction.model_version == MODEL_MV, m.Prediction.target == TARGET_MV)
    )
    out: dict[str, dict[int, float]] = defaultdict(dict)
    for pid, h, v in rows:
        out[pid][h] = v
    return out


@dataclass(frozen=True)
class Candidate:
    player_id: str
    name: str
    price: int  # asking price (buy) or current market value (sell)
    pred1: float
    pred3: float
    status: int
    extra: dict


def rank_buys(listings: list[Candidate], *, budget: int | None, owned: set[str]) -> list[Candidate]:
    """Fit players on the market with a clearly positive 3-day forecast the manager can afford,
    ordered by expected gain in money (price x forecast)."""
    ok = [
        c
        for c in listings
        if c.player_id not in owned
        and c.status == 0
        and c.pred3 >= BUY_MIN_PCT
        and c.pred1 > 0
        and (budget is None or c.price <= budget)
    ]
    return sorted(ok, key=lambda c: c.price * c.pred3, reverse=True)[:MAX_BUYS]


def rank_sells(squad: list[Candidate]) -> list[Candidate]:
    """Squad players whose value is forecast to fall clearly, ordered by expected loss in money."""
    ok = [c for c in squad if c.pred3 <= SELL_MAX_PCT and c.pred1 < 0]
    return sorted(ok, key=lambda c: c.price * c.pred3)


def _fmt_money(v: float) -> str:
    return f"{v / 1_000_000:.2f} M"


def recommend(s: Session, today: date | None = None) -> dict[str, int]:
    """Buy/sell recommendations for every app user. Re-running replaces today's rows."""
    today = today or datetime.now(UTC).date()
    forecasts = latest_mv_forecasts(s)
    players = {p.id: p for p in s.scalars(select(m.Player))}

    def cand(pid: str, price: int, **extra) -> Candidate | None:
        f, p = forecasts.get(pid), players.get(pid)
        if not f or not p or 1 not in f or 3 not in f:
            return None
        name = f"{p.first_name} {p.last_name}".strip()
        return Candidate(pid, name, price, f[1], f[3], p.status, extra)

    at = s.scalar(select(func.max(m.MarketListing.fetched_at)))
    listings = []
    if at is not None:
        for ls in s.scalars(select(m.MarketListing).where(m.MarketListing.fetched_at == at)):
            c = cand(
                ls.player_id,
                ls.price,
                expires_at=ls.expires_at.isoformat(),
                market_value=ls.market_value,
            )
            if c:
                listings.append(c)

    counts: dict[str, int] = {}
    for user in s.scalars(select(m.AppUser)):
        mid = user.manager_id
        day = s.scalar(
            select(func.max(m.SquadSnapshot.snapshot_date)).where(m.SquadSnapshot.manager_id == mid)
        )
        squad_rows = (
            s.execute(
                select(m.SquadSnapshot.player_id, m.SquadSnapshot.market_value).where(
                    m.SquadSnapshot.manager_id == mid, m.SquadSnapshot.snapshot_date == day
                )
            ).all()
            if day
            else []
        )
        squad = [c for pid, mv in squad_rows if (c := cand(pid, mv))]
        budget = s.scalar(
            select(m.MyBudget.budget)
            .where(m.MyBudget.manager_id == mid)
            .order_by(m.MyBudget.fetched_at.desc())
            .limit(1)
        )
        buys = rank_buys(listings, budget=budget, owned={pid for pid, _ in squad_rows})
        sells = rank_sells(squad)
        s.execute(
            delete(m.Recommendation).where(
                m.Recommendation.manager_id == mid,
                m.Recommendation.day == today,
                m.Recommendation.action.in_(["buy", "sell"]),
            )
        )
        for action, items in (("buy", buys), ("sell", sells)):
            for c in items:
                gain = c.price * c.pred3
                verb = "rise" if action == "buy" else "fall"
                s.add(
                    m.Recommendation(
                        day=today,
                        action=action,
                        player_id=c.player_id,
                        manager_id=mid,
                        rationale=(
                            f"Trend forecast: {c.pred3:+.1%} over 3 days ({c.pred1:+.1%} tomorrow), expected to {verb} "
                            f"by about {_fmt_money(abs(gain))} from {_fmt_money(c.price)}."
                        ),
                        payload={
                            "model": MODEL_MV,
                            "price": c.price,
                            "pred_1d": c.pred1,
                            "pred_3d": c.pred3,
                            "expected_gain": gain,
                            **c.extra,
                        },
                    )
                )
        counts[mid] = len(buys) + len(sells)
    return counts


def run_forecasts(factory: sessionmaker[Session], now: datetime | None = None) -> dict:
    """features -> predictions -> recommendations, each in its own transaction."""
    with factory.begin() as s:
        n_feat = build_features(s, now)
    with factory.begin() as s:
        n_pred = predict(s, now)
    with factory.begin() as s:
        recs = recommend(s, now.date() if now else None)
    return {"features": n_feat, "predictions": n_pred, "recommendations": recs}


def live_quality(s: Session) -> dict:
    """Out-of-sample check of stored forecasts against the market values that actually followed."""
    preds = s.execute(
        select(
            m.Prediction.player_id,
            m.Prediction.made_on,
            m.Prediction.horizon_days,
            m.Prediction.value,
        ).where(m.Prediction.model_version == MODEL_MV, m.Prediction.target == TARGET_MV)
    ).all()
    mv = {
        (p, d): v
        for p, d, v in s.execute(
            select(
                m.MarketValueDaily.player_id,
                m.MarketValueDaily.day,
                m.MarketValueDaily.market_value,
            )
        )
    }
    out: dict[int, dict] = {}
    for h in (1, 3):
        ae, hits, nonzero = [], 0, 0
        for pid, made_on, horizon, value in preds:
            if horizon != h:
                continue
            base, later = mv.get((pid, made_on)), mv.get((pid, made_on + timedelta(days=h)))
            if not base or later is None:
                continue
            actual = later / base - 1
            ae.append(abs(value - actual))
            if actual != 0:
                nonzero += 1
                hits += (value > 0) == (actual > 0)
        out[h] = {
            "n": len(ae),
            "direction_hit": hits / nonzero if nonzero else None,
            "mae": st.mean(ae) if ae else None,
        }
    return {"model": MODEL_MV, "horizons": out}
