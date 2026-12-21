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
from kb.pipeline.evaluate import bid_premiums
from kb.pipeline.lineup import LineupPlayer, best_lineup, current_lineup
from kb.pipeline.points import (
    MODEL_POINTS_FIXTURE,
    cases_at,
    forecast_points,
    load_games,
    load_results,
)
from kb.pipeline.review import review
from kb.storage import models as m

log = logging.getLogger(__name__)

TARGET_MV = "market_value_pct"
TARGET_POINTS = "points_next_game"
# The forecast the lineup and the planner use. The old rule is still stored, for comparison.
POINTS_IN_USE = MODEL_POINTS_FIXTURE
BUY_MIN_PCT = 0.02  # recommend buying if the 3-day forecast is at least +2 %
SELL_MAX_PCT = -0.02  # recommend selling if the 3-day forecast is at most -2 %
MAX_BUYS = 5
DEFAULT_BID_BUFFER = 0.03  # used until enough purchases were observed
MIN_PREMIUM_SAMPLES = 20
BID_BUFFER_MIN, BID_BUFFER_MAX = 0.01, 0.08
BID_ROUND = 1_000  # bids are rounded up to full thousands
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


def predict(s: Session, now: datetime | None = None, *, only_missing: bool = False) -> int:
    """Write the forecasts. `only_missing`: only for players without a forecast for their newest
    market value (players loaded during the day); the others keep the one from the main run."""
    now = now or datetime.now(UTC)
    rows = []
    states = load_states(s, now)
    if only_missing:
        done = latest_value_days(s)
        states = {
            pid: st_ for pid, st_ in states.items() if pid not in done or done[pid] < st_.last_day
        }
        if not states:
            return 0
    players = list(s.scalars(select(m.Player)))
    by_fixture = forecast_points(
        cases_at(
            load_games(s),
            {p.id: p.position for p in players},
            {p.id: p.team_id for p in players},
            now,
        ),
        load_results(s),
    )
    for pid, st_ in states.items():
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
            if pid in by_fixture:
                rows.append(
                    {
                        "model_version": MODEL_POINTS_FIXTURE,
                        "player_id": pid,
                        "made_on": st_.last_day,
                        "target": TARGET_POINTS,
                        "horizon_days": days,
                        "value": by_fixture[pid].value,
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


def latest_value_days(s: Session) -> dict[str, date]:
    """The market value day each player's newest forecast is based on."""
    rows = s.execute(
        select(m.Prediction.player_id, func.max(m.Prediction.made_on))
        .where(m.Prediction.model_version == MODEL_MV)
        .group_by(m.Prediction.player_id)
    )
    return {pid: day for pid, day in rows}


def _latest_points(s: Session, model: str) -> dict[str, float]:
    last = (
        select(m.Prediction.player_id, func.max(m.Prediction.made_on).label("d"))
        .where(m.Prediction.model_version == model, m.Prediction.target == TARGET_POINTS)
        .group_by(m.Prediction.player_id)
        .subquery()
    )
    rows = s.execute(
        select(m.Prediction.player_id, m.Prediction.value)
        .join(
            last, (m.Prediction.player_id == last.c.player_id) & (m.Prediction.made_on == last.c.d)
        )
        .where(m.Prediction.model_version == model, m.Prediction.target == TARGET_POINTS)
    )
    return {pid: v for pid, v in rows}


def latest_points_forecasts(s: Session) -> dict[str, float]:
    """Newest expected points for the next game per player (only players with a coming game).

    Players the forecast in use has no value for yet fall back to the old rule."""
    return {**_latest_points(s, MODEL_POINTS), **_latest_points(s, POINTS_IN_USE)}


def lineup_payload(squad: list[LineupPlayer]) -> dict | None:
    """Suggested lineup versus the one the manager has set now. None for an empty squad."""
    if not squad:
        return None
    best, cur = best_lineup(squad), current_lineup(squad)

    def rows(lu):
        return [
            {
                "player_id": p.player_id,
                "name": p.name,
                "position": p.position,
                "expected_points": round(p.expected, 1),
                "slot": i,
            }
            for i, p in enumerate(lu.players)
        ]

    return {
        "formation": best.formation,
        "players": rows(best),
        "expected_total": round(best.total, 1),
        "current_formation": cur.formation if cur else None,
        "current_total": round(cur.total, 1) if cur else None,
        "gain": round(best.total - (cur.total if cur else 0.0), 1),
        "changed": cur is None
        or {p.player_id for p in cur.players} != {p.player_id for p in best.players},
    }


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
    return sorted(ok, key=lambda c: c.price * c.pred3, reverse=True)


def bid_buffer(stats: dict) -> float:
    """Share added to the asking price. The 80th percentile of the premiums that managers actually
    paid (from the league feed), clamped; a fixed default while there are too few observations."""
    deciles = stats.get("deciles") or []
    if stats.get("usable", 0) < MIN_PREMIUM_SAMPLES or len(deciles) < 8:
        return DEFAULT_BID_BUFFER
    return min(max(deciles[7], BID_BUFFER_MIN), BID_BUFFER_MAX)


@dataclass(frozen=True)
class BidPlan:
    candidate: Candidate
    bid: int
    buffer: float  # share above the asking price actually used
    expected_net_gain: float  # expected value after 3 days minus the bid


def plan_bids(ranked: list[Candidate], *, budget: int | None, buffer: float) -> list[BidPlan]:
    """Turn a ranked buy list into bids: asking price plus a buffer.

    The buffer never exceeds half of the expected 3-day gain (the gain must not be paid away), a
    bid never exceeds the budget that is left after the bids before it, and a player is skipped when
    nothing is left of the expected gain after paying the bid."""
    left = budget
    plans: list[BidPlan] = []
    for c in ranked:
        buf = min(buffer, 0.5 * c.pred3)
        bid = math.ceil(c.price * (1 + buf) / BID_ROUND) * BID_ROUND
        if left is not None:
            bid = min(bid, left)
            if bid < c.price:
                continue  # not affordable any more after the earlier bids
        net = c.price * (1 + c.pred3) - bid
        if net <= 0:
            continue
        plans.append(BidPlan(c, bid, bid / c.price - 1, net))
        if left is not None:
            left -= bid
        if len(plans) == MAX_BUYS:
            break
    return plans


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

    buffer = bid_buffer(bid_premiums(s))
    pts = latest_points_forecasts(s)
    value_days = latest_value_days(s)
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
        slots = (
            dict(
                s.execute(
                    select(m.SquadSnapshot.player_id, m.SquadSnapshot.lineup_slot).where(
                        m.SquadSnapshot.manager_id == mid, m.SquadSnapshot.snapshot_date == day
                    )
                ).all()
            )
            if day
            else {}
        )
        lineup_squad = [
            LineupPlayer(
                pid,
                f"{players[pid].first_name} {players[pid].last_name}".strip(),
                players[pid].position,
                pts.get(pid, 0.0)
                if players[pid].status == 0
                else 0.0,  # injured or without a game: 0
                slots.get(pid),
            )
            for pid, _ in squad_rows
            if pid in players
        ]
        budget = s.scalar(
            select(m.MyBudget.budget)
            .where(m.MyBudget.manager_id == mid)
            .order_by(m.MyBudget.fetched_at.desc())
            .limit(1)
        )
        plans = plan_bids(
            rank_buys(listings, budget=budget, owned={pid for pid, _ in squad_rows}),
            budget=budget,
            buffer=buffer,
        )
        sells = rank_sells(squad)
        s.execute(
            delete(m.Recommendation).where(
                m.Recommendation.manager_id == mid,
                m.Recommendation.day == today,
                m.Recommendation.action.in_(["buy", "sell", "lineup"]),
            )
        )
        items_all = [("buy", p.candidate, p) for p in plans] + [("sell", c, None) for c in sells]
        for action, c, plan in items_all:
            gain = c.price * c.pred3
            verb = "rise" if action == "buy" else "fall"
            bid_text = (
                f" Suggested bid {_fmt_money(plan.bid)} (asking price {plan.buffer:+.1%}), expected net gain "
                f"about {_fmt_money(plan.expected_net_gain)}."
                if plan
                else ""
            )
            s.add(
                m.Recommendation(
                    day=today,
                    action=action,
                    player_id=c.player_id,
                    manager_id=mid,
                    rationale=(
                        f"Trend forecast: {c.pred3:+.1%} over 3 days ({c.pred1:+.1%} tomorrow), expected to {verb} "
                        f"by about {_fmt_money(abs(gain))} from {_fmt_money(c.price)}.{bid_text}"
                    ),
                    payload={
                        "model": MODEL_MV,
                        "as_of": value_days[c.player_id].isoformat(),
                        "price": c.price,
                        "pred_1d": c.pred1,
                        "pred_3d": c.pred3,
                        "expected_gain": gain,
                        **(
                            {
                                "bid": plan.bid,
                                "bid_buffer": plan.buffer,
                                "expected_net_gain": plan.expected_net_gain,
                            }
                            if plan
                            else {}
                        ),
                        **c.extra,
                    },
                )
            )
        if (lp := lineup_payload(lineup_squad)) is not None:
            moved = (
                f" (now {lp['current_formation']}, {lp['current_total']} points)"
                if lp["current_total"] is not None
                else ""
            )
            s.add(
                m.Recommendation(
                    day=today,
                    action="lineup",
                    player_id=None,
                    manager_id=mid,
                    rationale=(
                        f"Best formation {lp['formation']} with about {lp['expected_total']} expected points{moved}."
                        + (
                            f" Gain: {lp['gain']:+} points."
                            if lp["changed"]
                            else " Your lineup is already the best one."
                        )
                    ),
                    payload={"model": POINTS_IN_USE, **lp},
                )
            )
        counts[mid] = len(plans) + len(sells) + (1 if lp is not None else 0)
    return counts


def run_forecasts(factory: sessionmaker[Session], now: datetime | None = None) -> dict:
    """features -> predictions -> recommendations, each in its own transaction."""
    with factory.begin() as s:
        n_feat = build_features(s, now)
    with factory.begin() as s:
        n_pred = predict(s, now)
    with factory.begin() as s:
        recs = recommend(s, now.date() if now else None)
    from kb.trading.dryrun import run_dry_run  # late import: dryrun builds on this module

    with factory.begin() as s:
        planned = run_dry_run(s, now)
    with factory.begin() as s:
        reviewed = review(s)
    return {
        "features": n_feat,
        "predictions": n_pred,
        "recommendations": recs,
        "planned": planned,
        "reviewed": reviewed,
    }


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
