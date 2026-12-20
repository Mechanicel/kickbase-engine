"""Run the planner for every app user from the database and log what it would do. Nothing is sent
to Kickbase."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from kb.pipeline.evaluate import bid_premiums
from kb.pipeline.forecast import (
    BID_ROUND,
    Candidate,
    bid_buffer,
    latest_mv_forecasts,
    latest_points_forecasts,
    latest_value_days,
    plan_bids,
)
from kb.storage import models as m
from kb.trading.planner import Action, Holding, Limits, Offer, Plan, plan_trades

BUDGET_STALE_AFTER = timedelta(hours=36)
# an open bid is only given up for something that is expected to earn clearly more than this
KEEP_BONUS = 100_000


def next_lock(s: Session, now: datetime) -> datetime | None:
    """First kickoff of the next matchday that has not started yet."""
    firsts = s.execute(
        select(func.min(m.Fixture.kickoff)).group_by(m.Fixture.season, m.Fixture.matchday)
    )
    return min((k for (k,) in firsts if k > now), default=None)


def open_bids(s: Session, manager_id: str, now: datetime) -> dict[str, int]:
    """Bids that were really sent (or may have been) and are still running: player -> amount.

    Only these tie up money. Bids that are merely planned are decided again on every run, and a bid
    that was won (the player is in the squad) has already been paid."""
    day = s.scalar(
        select(func.max(m.SquadSnapshot.snapshot_date)).where(
            m.SquadSnapshot.manager_id == manager_id
        )
    )
    owned = set(
        s.scalars(
            select(m.SquadSnapshot.player_id).where(
                m.SquadSnapshot.manager_id == manager_id, m.SquadSnapshot.snapshot_date == day
            )
        )
    )
    rows = s.execute(
        select(m.TradeAction.player_id, m.TradeAction.amount, m.TradeAction.details).where(
            m.TradeAction.manager_id == manager_id,
            m.TradeAction.kind == "buy",
            m.TradeAction.status.in_(["sending", "done", "unknown"]),
        )
    )
    out = {}
    for pid, amount, details in rows:
        end = details.get("expires_at")
        if pid not in owned and end and datetime.fromisoformat(end) > now:
            out[pid] = amount
    return out


def build_plan(
    s: Session, manager_id: str, now: datetime, buffer: float, limits: Limits
) -> tuple[Plan, dict] | None:
    forecasts = latest_mv_forecasts(s)
    points = latest_points_forecasts(s)
    players = {p.id: p for p in s.scalars(select(m.Player))}
    day = s.scalar(
        select(func.max(m.SquadSnapshot.snapshot_date)).where(
            m.SquadSnapshot.manager_id == manager_id
        )
    )
    budget_row = s.execute(
        select(m.MyBudget.budget, m.MyBudget.fetched_at)
        .where(m.MyBudget.manager_id == manager_id)
        .order_by(m.MyBudget.fetched_at.desc())
        .limit(1)
    ).first()
    if day is None or budget_row is None:
        return None

    def name(p) -> str:
        return f"{p.first_name} {p.last_name}".strip()

    def pts(p) -> float:
        return points.get(p.id, 0.0) if p.status == 0 else 0.0

    squad = []
    for pid, value in s.execute(
        select(m.SquadSnapshot.player_id, m.SquadSnapshot.market_value).where(
            m.SquadSnapshot.manager_id == manager_id, m.SquadSnapshot.snapshot_date == day
        )
    ):
        p = players.get(pid)
        if p:
            f = forecasts.get(pid, {})
            squad.append(
                Holding(pid, name(p), p.position, value, f.get(3, 0.0), pts(p), fit=p.status == 0)
            )
    owned = {h.player_id for h in squad}

    pending = open_bids(s, manager_id, now)
    at = s.scalar(select(func.max(m.MarketListing.fetched_at)))
    listings = []
    if at is not None:
        for ls in s.scalars(select(m.MarketListing).where(m.MarketListing.fetched_at == at)):
            p, f = players.get(ls.player_id), forecasts.get(ls.player_id, {})
            if (
                not p
                or p.status != 0  # not fit: never bid; an open bid on this player is withdrawn
                or ls.player_id in owned
                or ls.expires_at <= now
            ):
                continue
            if 1 in f and 3 in f:  # falling ones too: they may be needed to fill a gap
                listings.append(
                    (Candidate(p.id, name(p), ls.price, f[1], f[3], p.status, {}), ls, p)
                )
    lock = next_lock(s, now)
    listed = {p.id for _, _, p in listings}
    # open bids the planner cannot judge (not on the latest market): their money stays tied up
    unlisted = {
        pid: amount
        for pid, amount in pending.items()
        if pid not in listed and not (pid in players and players[pid].status != 0)
    }
    offers = []
    for c, ls, p in listings:
        planned = plan_bids([c], budget=None, buffer=buffer)
        # without an expected gain (only of interest to fill a gap): asking price plus the buffer
        bid = (
            planned[0].bid
            if planned
            else math.ceil(ls.price * (1 + buffer) / BID_ROUND) * BID_ROUND
        )
        pred3 = c.pred3
        if p.id in pending:  # our bid is there already: keep it unless something is clearly better
            bid = pending[p.id]
            if pred3 > 0:
                pred3 += KEEP_BONUS / (limits.bid_win_probability * ls.price)
        offers.append(
            Offer(
                p.id,
                c.name,
                p.position,
                ls.price,
                bid,
                pred3,
                pts(p),
                ls.expires_at.isoformat(),
                before_lock=lock is None or ls.expires_at < lock,
            )
        )

    days = None if lock is None else (lock - now).total_seconds() / 86400
    plan = plan_trades(
        squad,
        offers,
        budget=budget_row.budget,
        reserved=sum(unlisted.values()),
        days_to_lock=days,
        limits=limits,
    )
    info = {
        "budget": budget_row.budget,
        "reserved": sum(unlisted.values()),
        "open_bids": {pid: amount for pid, amount in pending.items() if pid not in unlisted},
        "budget_stale": now - budget_row.fetched_at > BUDGET_STALE_AFTER,
        "next_lock": lock.isoformat() if lock else None,
    }
    return plan, info


def drop_unplanned(s: Session, manager_id: str, keep: set[tuple[str, str]]) -> None:
    """Earlier suggestions that the newest plan no longer contains must never be sent."""
    for row in s.scalars(
        select(m.TradeAction).where(
            m.TradeAction.manager_id == manager_id,
            m.TradeAction.status == "planned",
            m.TradeAction.kind.in_(["buy", "sell", "withdraw"]),
        )
    ):
        if (row.kind, row.player_id) not in keep:
            row.status = "dropped"


def run_dry_run(
    s: Session,
    now: datetime | None = None,
    limits: Limits = Limits(),
) -> dict[str, int]:
    """Plan for every app user and append the new decisions to the log."""
    now = now or datetime.now(UTC)
    buffer = bid_buffer(bid_premiums(s))
    value_days = latest_value_days(s)
    counts: dict[str, int] = {}
    for user in s.scalars(select(m.AppUser)).all():
        built = build_plan(s, user.manager_id, now, buffer, limits)
        if built is None:
            continue
        plan, info = built
        added = 0
        wanted = {a.player_id for a in plan.actions if a.kind == "buy"}
        # a kept bid needs no new row; an open bid that is not in the plan any more is withdrawn
        actions = [
            a for a in plan.actions if not (a.kind == "buy" and a.player_id in info["open_bids"])
        ]
        actions += [
            Action("withdraw", pid, pid, amount, 0.0)
            for pid, amount in info["open_bids"].items()
            if pid not in wanted
        ]
        for a in actions:
            details = {
                **a.details,
                "as_of": value_days[a.player_id].isoformat() if a.player_id in value_days else None,
                "budget_after_plan": plan.budget_after,
                "budget_stale": info["budget_stale"],
                "note": plan.note,
                "planned_at": now.isoformat(),
            }
            stmt = insert(m.TradeAction).values(
                day=now.date(),
                manager_id=user.manager_id,
                kind=a.kind,
                player_id=a.player_id,
                amount=a.amount,
                expected_gain=a.expected_gain,
                mode="dry_run",
                status="planned",
                details=details,
            )
            existed = s.scalar(
                select(m.TradeAction.id).where(
                    m.TradeAction.manager_id == user.manager_id,
                    m.TradeAction.day == now.date(),
                    m.TradeAction.kind == a.kind,
                    m.TradeAction.player_id == a.player_id,
                )
            )
            # Rows that were not sent (planned, dropped, skipped) are brought up to date and can be
            # sent later, e.g. once a sale has raised the money. Sent, failed or unclear rows never change.
            s.execute(
                stmt.on_conflict_do_update(
                    index_elements=["manager_id", "day", "kind", "player_id"],
                    set_={
                        c: stmt.excluded[c]
                        for c in ("amount", "expected_gain", "details", "status")
                    },
                    where=m.TradeAction.status.in_(["planned", "dropped", "skipped"]),
                )
            )
            added += existed is None
        drop_unplanned(s, user.manager_id, {(a.kind, a.player_id) for a in actions})
        counts[user.manager_id] = added
    return counts
