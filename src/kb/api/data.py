"""Read-only data endpoints for the dashboard. Every route requires a logged-in user."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from kb.api.deps import get_factory, get_settings, require_user
from kb.pipeline.forecast import latest_mv_forecasts, live_quality
from kb.pipeline.review import HORIZONS, summarize
from kb.settings import Settings
from kb.storage import models as m
from kb.trading import switches

router = APIRouter(prefix="/api", dependencies=[Depends(require_user)])


def _latest_change(s: Session) -> dict[str, int | None]:
    """Latest day-over-day market value change per player."""
    last = (
        select(m.MarketValueDaily.player_id, func.max(m.MarketValueDaily.day).label("day"))
        .group_by(m.MarketValueDaily.player_id)
        .subquery()
    )
    rows = s.execute(
        select(m.MarketValueDaily.player_id, m.MarketValueDaily.change_day).join(
            last,
            (m.MarketValueDaily.player_id == last.c.player_id)
            & (m.MarketValueDaily.day == last.c.day),
        )
    )
    return {pid: ch for pid, ch in rows}


def _fc(forecasts: dict[str, dict[int, float]], pid: str) -> dict:
    f = forecasts.get(pid, {})
    return {"pred_1d": f.get(1), "pred_3d": f.get(3)}


def _teams(s: Session) -> dict[str, str]:
    return {t.id: t.name for t in s.scalars(select(m.Team))}


def _player_dict(p: m.Player, teams: dict[str, str]) -> dict:
    return {
        "player_id": p.id,
        "name": f"{p.first_name} {p.last_name}".strip(),
        "team_id": p.team_id,
        "team_name": teams.get(p.team_id),
        "position": p.position,
        "status": p.status,
    }


@router.get("/squad")
def squad(
    manager_id: str | None = None,
    user: dict = Depends(require_user),
    factory: sessionmaker[Session] = Depends(get_factory),
) -> dict:
    """Latest squad snapshot of a manager (default: the logged-in user)."""
    mid = manager_id or user["manager_id"]
    with factory() as s:
        day = s.scalar(
            select(func.max(m.SquadSnapshot.snapshot_date)).where(m.SquadSnapshot.manager_id == mid)
        )
        if day is None:
            raise HTTPException(404, "no squad data for this manager")
        change = _latest_change(s)
        forecasts = latest_mv_forecasts(s)
        teams = _teams(s)
        rows = s.execute(
            select(m.SquadSnapshot, m.Player)
            .join(m.Player, m.Player.id == m.SquadSnapshot.player_id)
            .where(m.SquadSnapshot.manager_id == mid, m.SquadSnapshot.snapshot_date == day)
            .order_by(m.SquadSnapshot.market_value.desc())
        ).all()
        return {
            "manager_id": mid,
            "snapshot_date": day.isoformat(),
            "players": [
                {
                    **_player_dict(p, teams),
                    "market_value": sq.market_value,
                    "mv_change_day": change.get(p.id),
                    **_fc(forecasts, p.id),
                    "points": sq.points,
                    "avg_points": sq.avg_points,
                    "mv_gain_loss": sq.mv_gain_loss,
                }
                for sq, p in rows
            ],
        }


@router.get("/market")
def market(factory: sessionmaker[Session] = Depends(get_factory)) -> dict:
    """Players on the transfer market at the latest observation."""
    with factory() as s:
        at = s.scalar(select(func.max(m.MarketListing.fetched_at)))
        if at is None:
            return {"fetched_at": None, "listings": []}
        change = _latest_change(s)
        forecasts = latest_mv_forecasts(s)
        teams = _teams(s)
        rows = s.execute(
            select(m.MarketListing, m.Player)
            .join(m.Player, m.Player.id == m.MarketListing.player_id)
            .where(m.MarketListing.fetched_at == at)
            .order_by(m.MarketListing.expires_at)
        ).all()
        return {
            "fetched_at": at.isoformat(),
            "listings": [
                {
                    **_player_dict(p, teams),
                    "price": ls.price,
                    "market_value": ls.market_value,
                    "mv_change_day": change.get(p.id),
                    **_fc(forecasts, p.id),
                    "expires_at": ls.expires_at.isoformat(),
                    "offer_count": ls.offer_count,
                }
                for ls, p in rows
            ],
        }


@router.get("/league")
def league(factory: sessionmaker[Session] = Depends(get_factory)) -> dict:
    """All managers with squad size and total squad value (latest snapshot)."""
    with factory() as s:
        day = s.scalar(select(func.max(m.SquadSnapshot.snapshot_date)))
        if day is None:
            return {"snapshot_date": None, "managers": []}
        rows = s.execute(
            select(
                m.Manager.id,
                m.Manager.name,
                func.count(m.SquadSnapshot.player_id),
                func.coalesce(func.sum(m.SquadSnapshot.market_value), 0),
            )
            .join(m.SquadSnapshot, m.SquadSnapshot.manager_id == m.Manager.id)
            .where(m.SquadSnapshot.snapshot_date == day)
            .group_by(m.Manager.id, m.Manager.name)
            .order_by(func.sum(m.SquadSnapshot.market_value).desc())
        ).all()
        return {
            "snapshot_date": day.isoformat(),
            "managers": [
                {"manager_id": i, "name": n, "players": c, "squad_value": int(v)}
                for i, n, c, v in rows
            ],
        }


def wealth_series(s: Session, manager_id: str) -> list[dict]:
    """Budget plus the market value of the squad, per day.

    Both are read at the same moment by the last run of a day, so they belong together. A day
    without a budget reading uses the last one before it; days before the first reading are left
    out. Money tied up in open bids is still part of the budget."""
    squads = s.execute(
        select(
            m.SquadSnapshot.snapshot_date,
            func.sum(m.SquadSnapshot.market_value),
            func.count(m.SquadSnapshot.player_id),
        )
        .where(m.SquadSnapshot.manager_id == manager_id)
        .group_by(m.SquadSnapshot.snapshot_date)
        .order_by(m.SquadSnapshot.snapshot_date)
    ).all()
    last_of_day: dict = {}
    for at, budget in s.execute(
        select(m.MyBudget.fetched_at, m.MyBudget.budget)
        .where(m.MyBudget.manager_id == manager_id)
        .order_by(m.MyBudget.fetched_at)
    ):
        last_of_day[at.astimezone(UTC).date()] = budget
    days, i, out = sorted(last_of_day), -1, []
    for day, value, players in squads:
        while i + 1 < len(days) and days[i + 1] <= day:
            i += 1
        if i < 0:
            continue
        budget = last_of_day[days[i]]
        out.append(
            {
                "day": day.isoformat(),
                "budget": budget,
                "squad_value": int(value),
                "players": players,
                "wealth": budget + int(value),
            }
        )
    return out


@router.get("/wealth")
def wealth(
    user: dict = Depends(require_user), factory: sessionmaker[Session] = Depends(get_factory)
) -> dict:
    """The logged-in user's wealth over time."""
    with factory() as s:
        return {"series": wealth_series(s, user["manager_id"])}


@router.get("/players/{player_id}/history")
def history(
    player_id: str, days: int = 92, factory: sessionmaker[Session] = Depends(get_factory)
) -> dict:
    with factory() as s:
        p = s.get(m.Player, player_id)
        if p is None:
            raise HTTPException(404, "unknown player")
        teams = _teams(s)
        rows = s.execute(
            select(m.MarketValueDaily.day, m.MarketValueDaily.market_value)
            .where(m.MarketValueDaily.player_id == player_id)
            .order_by(m.MarketValueDaily.day.desc())
            .limit(max(1, min(days, 365)))
        ).all()
        return {
            **_player_dict(p, teams),
            "series": [{"day": d.isoformat(), "market_value": v} for d, v in reversed(rows)],
        }


@router.get("/recommendations")
def recommendations(
    user: dict = Depends(require_user), factory: sessionmaker[Session] = Depends(get_factory)
) -> dict:
    """The newest buy/sell recommendations for the logged-in user."""
    with factory() as s:
        day = s.scalar(
            select(func.max(m.Recommendation.day)).where(
                m.Recommendation.manager_id == user["manager_id"]
            )
        )
        if day is None:
            return {"day": None, "buy": [], "sell": [], "lineup": None}
        rows = s.execute(
            select(m.Recommendation, m.Player)
            .outerjoin(
                m.Player, m.Player.id == m.Recommendation.player_id
            )  # lineup rows have no player
            .where(m.Recommendation.manager_id == user["manager_id"], m.Recommendation.day == day)
            .order_by(m.Recommendation.id)
        ).all()
        teams = _teams(s)
        out: dict = {"day": day.isoformat(), "buy": [], "sell": [], "lineup": None}
        for rec, p in rows:
            if rec.action == "lineup":
                out["lineup"] = {**rec.payload, "rationale": rec.rationale}
            elif rec.action in out:
                out[rec.action].append(
                    {**_player_dict(p, teams), "rationale": rec.rationale, **rec.payload}
                )
        return out


@router.get("/model-quality")
def model_quality(factory: sessionmaker[Session] = Depends(get_factory)) -> dict:
    """Live check of stored forecasts against what happened (empty until some days have passed)."""
    with factory() as s:
        return live_quality(s)


@router.get("/performance")
def performance(
    user: dict = Depends(require_user), factory: sessionmaker[Session] = Depends(get_factory)
) -> dict:
    """How this user's past recommendations turned out."""
    with factory() as s:
        rows = s.execute(
            select(m.Recommendation.action, m.Recommendation.outcome).where(
                m.Recommendation.manager_id == user["manager_id"]
            )
        ).all()
    return {str(h): summarize([(a, o) for a, o in rows], h) for h in HORIZONS}


class Toggle(BaseModel):
    enabled: bool
    accept_risk: bool = False


class LineupToggle(BaseModel):
    enabled: bool
    accept_risk: bool = False


class Pause(BaseModel):
    paused: bool


def _trading_state(s: Session, settings: Settings, manager_id: str) -> dict:
    user = s.get(m.AppUser, manager_id)
    reasons = switches.blockers(s, settings, user)
    return {
        "auto_trade_enabled": bool(user and user.auto_trade_enabled and user.auto_trade_consent_at),
        "paused": switches.is_paused(s),
        "mode": "dry_run" if reasons else "live",
        "blockers": reasons,
        "auto_lineup_enabled": bool(
            user and user.auto_lineup_enabled and user.auto_trade_consent_at
        ),
        "lineup_blockers": switches.lineup_blockers(s, settings, user),
    }


@router.get("/trading")
def trading(
    user: dict = Depends(require_user),
    factory: sessionmaker[Session] = Depends(get_factory),
    settings: Settings = Depends(get_settings),
) -> dict:
    """The planned trades of the newest planning day, the switches and why nothing is executed."""
    with factory() as s:
        day = s.scalar(
            select(func.max(m.TradeAction.day)).where(
                m.TradeAction.manager_id == user["manager_id"]
            )
        )
        teams = _teams(s)
        rows = (
            s.execute(
                select(m.TradeAction, m.Player)
                .join(m.Player, m.Player.id == m.TradeAction.player_id)
                .where(
                    m.TradeAction.manager_id == user["manager_id"],
                    m.TradeAction.day == day,
                    m.TradeAction.status != "dropped",
                )
                .order_by(m.TradeAction.kind.desc(), m.TradeAction.id)
            ).all()
            if day
            else []
        )
        return {
            **_trading_state(s, settings, user["manager_id"]),
            "day": day.isoformat() if day else None,
            "actions": [
                {
                    **_player_dict(p, teams),
                    "kind": a.kind,
                    "amount": a.amount,
                    "expected_gain": a.expected_gain,
                    "budget_after_plan": a.details.get("budget_after_plan"),
                    "budget_stale": a.details.get("budget_stale"),
                    "note": a.details.get("note"),
                }
                for a, p in rows
            ],
        }


@router.post("/trading/enabled")
def set_enabled(
    body: Toggle,
    user: dict = Depends(require_user),
    factory: sessionmaker[Session] = Depends(get_factory),
    settings: Settings = Depends(get_settings),
) -> dict:
    """A user's own switch. Only ever changes the signed-in user."""
    with factory.begin() as s:
        row = s.get(m.AppUser, user["manager_id"])
        if row is None:
            raise HTTPException(404, "sign in again")
        if body.enabled and not body.accept_risk:
            raise HTTPException(400, "switching on needs the risk to be accepted")
        row.auto_trade_enabled = body.enabled
        if body.enabled:
            row.auto_trade_consent_at = datetime.now(UTC)
        s.flush()
        return _trading_state(s, settings, user["manager_id"])


@router.post("/trading/lineup")
def set_lineup_switch(
    body: LineupToggle,
    user: dict = Depends(require_user),
    factory: sessionmaker[Session] = Depends(get_factory),
    settings: Settings = Depends(get_settings),
) -> dict:
    """A user's own lineup switch."""
    with factory.begin() as s:
        row = s.get(m.AppUser, user["manager_id"])
        if row is None:
            raise HTTPException(404, "sign in again")
        if body.enabled and not body.accept_risk:
            raise HTTPException(400, "switching on needs the risk to be accepted")
        row.auto_lineup_enabled = body.enabled
        if body.enabled:
            row.auto_trade_consent_at = datetime.now(UTC)
        s.flush()
        return _trading_state(s, settings, user["manager_id"])


@router.post("/trading/pause")
def set_pause(
    body: Pause,
    user: dict = Depends(require_user),
    factory: sessionmaker[Session] = Depends(get_factory),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Stop (or resume) trading for everyone. Any signed-in user may do it."""
    with factory.begin() as s:
        switches.set_paused(s, body.paused, user["manager_id"])
        s.expire_all()
        return _trading_state(s, settings, user["manager_id"])
