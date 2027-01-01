"""Place the planned bids only shortly before their offer ends.

The planning runs decide which players to bid on, but a bid is not sent then. It is sent once, at
a moment drawn at random between 5 and 2 minutes before the offer ends, after looking at the offer
again.

Why:
- A bid placed early keeps its amount. When the market value rises by more than the buffer in the
  evening update, the bid is below the new asking price and a manager who bids that price afterwards
  gets the player (the two bids lost until 22 Dec 2026 went exactly that way). Shortly before the
  end the final asking price is known.
- A bid that does not exist yet tells the other managers nothing. Whether they can see our offers
  at all is not known: the offer count of the market has so far only ever shown our own bids.
- Until then the bid is only a plan: every run may change it without withdrawing anything.

Random on the owner's wish: the other managers are believed to run engines too, and a fixed moment
would always put the same engine last.

The price for all this: there is no second chance. If the worker or Kickbase is down in those
minutes, there is no bid.

A sale that only makes room for a bid (full squad, see docs/trading.md) waits for that bid as well:
it goes out between 10 and 5 minutes before the end of the offer, and only if the bid would be
placed as things stand then and the squad really has no room.
Safety rules as in the executor: claimed in the database before anything is sent, one attempt, no
retry, an unclear answer switches the user off.
"""

from __future__ import annotations

import logging
import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from cryptography.fernet import InvalidToken
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from kb.collectors.kickbase_client import (
    KickbaseAuthError,
    KickbaseClient,
    KickbaseError,
    KickbaseUnknownOutcome,
)
from kb.collectors.models import Budget, Market, Squad
from kb.pipeline.evaluate import bid_premiums
from kb.pipeline.forecast import (
    BID_ROUND,
    Candidate,
    bid_buffer,
    latest_mv_forecasts,
    latest_value_days,
    plan_bids,
)
from kb.settings import Settings
from kb.storage import models as m
from kb.trading import switches
from kb.trading.dryrun import lock_plan, next_lock
from kb.trading.executor import MIN_VALUE_VS_PLAN, user_client
from kb.trading.planner import FREE, Limits, phase_of

log = logging.getLogger(__name__)

EVERY = timedelta(seconds=20)  # how often the worker looks for a bid that is due
LEAD_MAX = timedelta(minutes=5)
LEAD_MIN = timedelta(minutes=2)
SALE_LEAD_MAX = timedelta(minutes=10)  # a sale that makes room for a bid goes first
SALE_LEAD_MIN = timedelta(minutes=5)
TOO_LATE = timedelta(seconds=60)  # less than this left: no bid any more
MAX_PLAN_AGE = timedelta(hours=12)  # the longest gap between two planning runs is about 10 hours
MAX_BID_OVER_PRICE = 1.10  # sanity limit, the buffer is 8 % at most
LOOK_BACK = timedelta(days=7)  # offers run a few days at most


@dataclass(frozen=True)
class Decision:
    bid: int | None  # None: do not bid
    reason: str
    expected_gain: float | None = None  # only if the bid was judged again


def decide(
    *,
    planned_bid: int,
    planned_price: int,
    price: int,
    base: float | None,
    pred1: float | None,
    pred3: float | None,
    fit: bool,
    buffer: float,
    budget: int,
    committed: int,
    others_planned: int,
    budget_after_plan: int | None,
    debt_floor: int,
    for_gain: bool,
    limits: Limits = Limits(),
) -> Decision:
    """The bid to place now, or why none. No I/O.

    price: the asking price now; planned_price: the one the plan was made with.
    base: the market value the forecast starts from (it differs from the price between the value
    update and the evening run).
    committed: money in our open offers. others_planned: the other bids of the plan not sent yet.
    debt_floor: how far below zero the budget may end if every planned bid wins: the debt cap in
    the free phase, zero close to a matchday.
    for_gain: the bid was planned to earn money. Bids that fill the team shortly before a matchday
    and swaps for points are not judged by gain.
    """
    if not fit:
        return Decision(None, "player is not fit")
    gain = None
    if price == planned_price:
        target, reason = planned_bid, "as planned"
    else:  # the plan is out of date for this player: judge the bid again at the price of now
        rel = None if pred3 is None else (base or price) * (1 + pred3) / price - 1
        planned = (
            []
            if rel is None
            else plan_bids(
                [Candidate("", "", price, pred1 or 0.0, rel, 0, {})], budget=None, buffer=buffer
            )
        )
        if for_gain:
            if not planned:
                return Decision(None, "no gain left at the asking price of now")
            gain = limits.bid_win_probability * planned[0].expected_net_gain
            if gain < limits.min_gain_per_action:
                return Decision(None, "gain too small at the asking price of now")
        target = (
            planned[0].bid if planned else math.ceil(price * (1 + buffer) / BID_ROUND) * BID_ROUND
        )
        reason = "asking price changed since the plan"
    # more than planned only as far as the budget may go, even if every other planned bid wins
    if target > planned_bid and budget - committed - others_planned - target < debt_floor:
        target, reason = planned_bid, "no room for more than the planned bid"
    if not price <= target <= price * MAX_BID_OVER_PRICE:
        return Decision(None, f"{reason}; the bid does not fit the asking price of now")
    # the planned amount itself needs room too: the money for it may come from a sale that goes out
    # later, so in the free phase it may use the debt cap; close to a matchday the plan must hold
    floor = min(0, budget_after_plan or 0, debt_floor)
    if budget - committed - min(target, planned_bid) < floor:
        return Decision(None, "budget no longer fits the plan")
    return Decision(target, reason, gain)


def _squad_value(s: Session, manager_id: str) -> int:
    day = s.scalar(
        select(func.max(m.SquadSnapshot.snapshot_date)).where(
            m.SquadSnapshot.manager_id == manager_id
        )
    )
    if day is None:
        return 0
    return int(
        s.scalar(
            select(func.coalesce(func.sum(m.SquadSnapshot.market_value), 0)).where(
                m.SquadSnapshot.manager_id == manager_id, m.SquadSnapshot.snapshot_date == day
            )
        )
    )


def _plans(s: Session, now: datetime) -> dict[tuple[str, str], m.TradeAction]:
    """The planned bids that still count: per manager and player the newest one of a recent plan."""
    rows = s.scalars(
        select(m.TradeAction).where(
            m.TradeAction.kind == "buy",
            m.TradeAction.status == "planned",
            m.TradeAction.day >= (now - LOOK_BACK).date(),
        )
    )
    newest: dict[tuple[str, str], tuple[datetime, m.TradeAction]] = {}
    for row in rows:
        at, end = row.details.get("planned_at"), row.details.get("expires_at")
        if not at or not end:
            continue
        key, planned_at = (row.manager_id, row.player_id), datetime.fromisoformat(at)
        if key not in newest or planned_at > newest[key][0]:
            newest[key] = (planned_at, row)
    return {
        key: row
        for key, (planned_at, row) in newest.items()
        if now - planned_at <= MAX_PLAN_AGE
        and datetime.fromisoformat(row.details["expires_at"]) - now > TOO_LATE
    }


def due_bids(s: Session, now: datetime, rng: random.Random) -> list[int]:
    """Ids of the planned bids whose moment has come. A bid without a moment gets one first.

    A planning run rewrites the plan, so the moment is drawn again after each run.
    """
    due = []
    for row in sorted(_plans(s, now).values(), key=lambda r: r.id):
        at = row.details.get("bid_at")
        if at is None:
            lead = rng.uniform((LEAD_MIN + EVERY).total_seconds(), LEAD_MAX.total_seconds())
            end_at = datetime.fromisoformat(row.details["expires_at"])
            at = (end_at - timedelta(seconds=lead)).isoformat()
            row.details = {**row.details, "bid_at": at}
        if datetime.fromisoformat(at) <= now:
            due.append(row.id)
    return due


def due_sales(s: Session, now: datetime, rng: random.Random) -> list[int]:
    """Ids of the planned sales that make room for a bid and whose moment has come: drawn at
    random between 10 and 5 minutes before the offer of that bid ends, so always before the bid."""
    plans = _plans(s, now)
    rows = s.scalars(
        select(m.TradeAction)
        .where(
            m.TradeAction.kind == "sell",
            m.TradeAction.status == "planned",
            m.TradeAction.day >= (now - LOOK_BACK).date(),
        )
        .order_by(m.TradeAction.id)
    )
    due = []
    for row in rows:
        target, planned_at = row.details.get("for_bid"), row.details.get("planned_at")
        bid = plans.get((row.manager_id, target)) if target else None
        if bid is None or not planned_at:
            continue
        if now - datetime.fromisoformat(planned_at) > MAX_PLAN_AGE:
            continue
        at = row.details.get("sell_at")
        if at is None:
            lead = rng.uniform(
                (SALE_LEAD_MIN + EVERY).total_seconds(), SALE_LEAD_MAX.total_seconds()
            )
            end_at = datetime.fromisoformat(bid.details["expires_at"])
            at = (end_at - timedelta(seconds=lead)).isoformat()
            row.details = {**row.details, "sell_at": at}
        if datetime.fromisoformat(at) <= now:
            due.append(row.id)
    return due


def _finish(
    factory: sessionmaker[Session],
    action_id: int,
    status: str,
    *,
    amount: int | None = None,
    expected_gain: float | None = None,
    details: dict | None = None,
    **facts,
) -> str:
    """Write down what was seen and done."""
    with factory.begin() as s:
        row = s.get(m.TradeAction, action_id)
        late = {**row.details.get("late", {}), **facts}
        row.details = {**row.details, **(details or {}), "late": late}
        row.status = status
        if amount is not None:
            row.amount = amount
        if expected_gain is not None:
            row.expected_gain = expected_gain
    return status


@dataclass(frozen=True)
class _BidPlan:
    """What the database knows about one planned bid, read before Kickbase is asked."""

    player_id: str
    planned_bid: int
    plan: dict
    forecast: dict[int, float]
    base: float | None
    buffer: float
    free: bool  # far from the next lock
    for_gain: bool
    debt_floor: int
    others_planned: int


def _bid_plan(s: Session, row: m.TradeAction, now: datetime, limits: Limits) -> _BidPlan:
    pid, plan = row.player_id, row.details
    value_day = latest_value_days(s).get(pid)
    base = (
        s.scalar(
            select(m.MarketValueDaily.market_value).where(
                m.MarketValueDaily.player_id == pid, m.MarketValueDaily.day == value_day
            )
        )
        if value_day
        else None
    )
    lock = next_lock(s, now)
    days = None if lock is None else (lock - now).total_seconds() / 86400
    free = phase_of(days, limits) == FREE
    others_planned = 0
    for (other_manager, other_pid), other in _plans(s, now).items():
        if other_manager == row.manager_id and other_pid != pid:
            others_planned += other.amount
    return _BidPlan(
        player_id=pid,
        planned_bid=row.amount,
        plan=plan,
        forecast=dict(latest_mv_forecasts(s).get(pid, {})),
        base=base,
        buffer=bid_buffer(bid_premiums(s)),
        free=free,
        for_gain=free and not plan.get("replaces"),
        # far from a matchday debt is allowed up to our own cap; at the lock the budget must be >= 0
        debt_floor=-int(limits.max_debt_share * _squad_value(s, row.manager_id)) if free else 0,
        others_planned=others_planned,
    )


def _judge(bp: _BidPlan, market: Market, budget: int, limits: Limits) -> tuple[Decision, dict]:
    """The decision about one planned bid against the market of this moment, and what was seen."""
    offer = next((i for i in market.items if i.player_id == bp.player_id), None)
    if offer is None or offer.expires_in_s < TOO_LATE.total_seconds():
        return Decision(None, "offer is gone or about to end"), {}
    facts = {
        "price": offer.price,
        "offers": offer.offer_count,  # before our bid: does the market show bids of others?
        "seconds_left": offer.expires_in_s,
    }
    if offer.own_bid is not None:
        return Decision(None, "there is a bid of ours already (placed by hand), left alone"), facts
    d = decide(
        planned_bid=bp.planned_bid,
        planned_price=bp.plan.get("price") or 0,
        price=offer.price,
        base=bp.base,
        pred1=bp.forecast.get(1),
        pred3=bp.forecast.get(3),
        fit=offer.status == 0,
        buffer=bp.buffer,
        budget=budget,
        committed=sum(i.own_bid or 0 for i in market.items),
        others_planned=bp.others_planned,
        budget_after_plan=bp.plan.get("budget_after_plan"),
        debt_floor=bp.debt_floor,
        for_gain=bp.for_gain,
        limits=limits,
    )
    return d, facts


def _places_taken(squad: Squad, market: Market) -> int:
    """Players in the squad plus our open offers: each of them may become one more player."""
    return len(squad.players) + sum(1 for i in market.items if i.own_bid is not None)


def _place_claims(s: Session, bid: m.TradeAction, now: datetime) -> set[str]:
    """Players of the other planned bids that will take a place of their own: one that is free, or
    one a sale has made already. A bid whose own sale is still to come brings its place along."""
    waiting = {
        row.details.get("for_bid")
        for row in s.scalars(
            select(m.TradeAction).where(
                m.TradeAction.manager_id == bid.manager_id,
                m.TradeAction.kind == "sell",
                m.TradeAction.status == "planned",
                m.TradeAction.day >= (now - LOOK_BACK).date(),
            )
        )
    }
    return {
        pid
        for manager_id, pid in _plans(s, now)
        if manager_id == bid.manager_id and pid != bid.player_id and pid not in waiting
    }


def _places_claimed(claims: set[str], market: Market) -> int:
    """How many of those bids can still come: the offer is there, the player fit, no bid of ours yet
    (an open one is counted by `_places_taken`)."""
    return sum(
        1 for i in market.items if i.player_id in claims and i.status == 0 and i.own_bid is None
    )


def _login(
    factory: sessionmaker[Session],
    settings: Settings,
    user: m.AppUser,
    now: datetime,
    make_client: Callable[[Settings, m.AppUser], KickbaseClient],
) -> KickbaseClient | None:
    try:
        client = make_client(settings, user)
        client.login()
    except (KickbaseAuthError, InvalidToken):
        with factory.begin() as s:
            s.get(m.AppUser, user.manager_id).credentials_failed_at = now
        log.warning("manager %s: login rejected, automatic trading stops", user.manager_id)
        return None
    return client


def _switch_off(factory: sessionmaker[Session], manager_id: str, exc: Exception) -> None:
    with factory.begin() as s:
        s.get(m.AppUser, manager_id).auto_trade_enabled = False
    log.error("manager %s: unclear result, switch turned off: %s", manager_id, exc)


def _drop_older_copies(s: Session, row: m.TradeAction) -> None:
    """The same action as planned on earlier days must not be sent a second time."""
    for old in s.scalars(
        select(m.TradeAction).where(
            m.TradeAction.manager_id == row.manager_id,
            m.TradeAction.kind == row.kind,
            m.TradeAction.player_id == row.player_id,
            m.TradeAction.status == "planned",
            m.TradeAction.id != row.id,
        )
    ):
        old.status = "dropped"


def place_late_bid(
    factory: sessionmaker[Session],
    settings: Settings,
    action_id: int,
    *,
    now: datetime | None = None,
    make_client: Callable[[Settings, m.AppUser], KickbaseClient] = user_client,
    limits: Limits = Limits(),
) -> str:
    """One planned bid, at most once. Returns what became of it:
    off | already | done | passed | failed | unknown."""
    now = now or datetime.now(UTC)
    with factory.begin() as s:
        lock_plan(s)
        row = s.get(m.TradeAction, action_id, with_for_update=True)
        if row is None or row.status != "planned":
            return "already"
        user = s.get(m.AppUser, row.manager_id)
        if switches.blockers(s, settings, user) or "buy" not in switches.verified_kinds(s):
            return "off"
        manager_id = row.manager_id
        bp = _bid_plan(s, row, now, limits)
        # claim: one attempt per offer, whatever happens from here on
        row.status, row.mode = "sending", "live"
        row.details = {**bp.plan, "late": {"at": now.isoformat(), "planned_bid": bp.planned_bid}}
        _drop_older_copies(s, row)
    client = _login(factory, settings, user, now, make_client)
    if client is None:
        return _finish(factory, action_id, "failed", error="login rejected")
    try:
        market = Market.model_validate(client.market())
        budget = Budget.model_validate(client.budget()).budget
        d, facts = _judge(bp, market, budget, limits)
        facts["note"] = d.reason
        if d.bid is None:
            return _finish(factory, action_id, "passed", **facts)
        squad = Squad.model_validate(client.squad(manager_id))
        if _places_taken(squad, market) >= limits.max_squad:
            return _finish(factory, action_id, "passed", **facts | {"note": "the squad is full"})
        with factory() as s:  # the stop button must work up to the last moment
            if switches.blockers(s, settings, s.get(m.AppUser, manager_id)):
                return _finish(factory, action_id, "passed", **facts, error="trading switched off")
        try:
            response = client.place_bid(bp.player_id, d.bid)
        except KickbaseUnknownOutcome as exc:
            _switch_off(factory, manager_id, exc)
            return _finish(factory, action_id, "unknown", amount=d.bid, **facts, error=str(exc))
        except KickbaseError as exc:
            return _finish(factory, action_id, "failed", **facts, error=str(exc))
        return _finish(
            factory,
            action_id,
            "done",
            amount=d.bid,
            expected_gain=d.expected_gain,
            details={"bid": d.bid, "price": facts["price"], "result": "sent", "response": response},
            **facts,
        )
    except KickbaseError as exc:  # a read failed before anything was sent
        return _finish(factory, action_id, "failed", error=str(exc))
    finally:
        client.close()


def place_late_sale(
    factory: sessionmaker[Session],
    settings: Settings,
    action_id: int,
    *,
    now: datetime | None = None,
    make_client: Callable[[Settings, m.AppUser], KickbaseClient] = user_client,
    limits: Limits = Limits(),
) -> str:
    """One planned sale that makes room for a bid, at most once. The player is sold only if the bid
    would be placed as things stand now and the squad has no room for it. Returns what became of it:
    off | already | done | skipped | failed | unknown."""
    now = now or datetime.now(UTC)
    with factory.begin() as s:
        lock_plan(s)
        row = s.get(m.TradeAction, action_id, with_for_update=True)
        if row is None or row.status != "planned" or not row.details.get("for_bid"):
            return "already"
        user = s.get(m.AppUser, row.manager_id)
        if switches.blockers(s, settings, user) or not {"buy", "sell"} <= switches.verified_kinds(
            s
        ):
            return "off"
        bid = _plans(s, now).get((row.manager_id, row.details["for_bid"]))
        if bid is None:  # the bid left the plan: the next planning run decides about this sale
            return "already"
        manager_id, pid, planned_value = row.manager_id, row.player_id, row.amount
        bp = _bid_plan(s, bid, now, limits)
        claims = _place_claims(s, bid, now)
        late = {"at": now.isoformat(), "for_bid": bp.player_id}
        # a sale for a value trade that was planned far from the lock and is due close to it
        if not bp.free and not row.details.get("for_upgrade"):
            late["note"] = "close to a matchday the squad is not traded for value"
            row.status, row.details = "skipped", {**row.details, "late": late}
            return "skipped"
        # claim: one attempt, whatever happens from here on
        row.status, row.mode = "sending", "live"
        row.details = {**row.details, "late": late}
        _drop_older_copies(s, row)
    client = _login(factory, settings, user, now, make_client)
    if client is None:
        return _finish(factory, action_id, "failed", error="login rejected")
    try:
        market = Market.model_validate(client.market())
        budget = Budget.model_validate(client.budget()).budget
        squad = Squad.model_validate(client.squad(manager_id))
        player = next((p for p in squad.players if p.player_id == pid), None)
        if player is None:
            return _finish(factory, action_id, "skipped", note="player no longer in the squad")
        facts = {"value": player.market_value, "squad": len(squad.players)}
        if player.market_value < MIN_VALUE_VS_PLAN * planned_value:
            return _finish(
                factory, action_id, "skipped", note="value dropped since planning", **facts
            )
        d, seen = _judge(bp, market, budget + player.market_value, limits)
        facts["bid"] = d.bid
        if d.bid is None:
            note = f"the bid would not be placed: {d.reason}"
            return _finish(factory, action_id, "skipped", note=note, **facts, **seen)
        if _places_taken(squad, market) + _places_claimed(claims, market) < limits.max_squad:
            note = "the squad has room for the bid, nobody has to go"
            return _finish(factory, action_id, "skipped", note=note, **facts)
        with factory() as s:  # the stop button must work up to the last moment
            if switches.blockers(s, settings, s.get(m.AppUser, manager_id)):
                return _finish(factory, action_id, "skipped", **facts, error="trading switched off")
        try:
            response = client.sell_to_kickbase(pid)
        except KickbaseUnknownOutcome as exc:
            _switch_off(factory, manager_id, exc)
            return _finish(factory, action_id, "unknown", **facts, error=str(exc))
        except KickbaseError as exc:
            return _finish(factory, action_id, "failed", **facts, error=str(exc))
        return _finish(
            factory, action_id, "done", details={"result": "sent", "response": response}, **facts
        )
    except KickbaseError as exc:  # a read failed before anything was sent
        return _finish(factory, action_id, "failed", error=str(exc))
    finally:
        client.close()


def run_late_bids(
    factory: sessionmaker[Session],
    settings: Settings,
    *,
    now: datetime | None = None,
    rng: random.Random | None = None,
    make_client: Callable[[Settings, m.AppUser], KickbaseClient] = user_client,
    limits: Limits = Limits(),
) -> dict[int, str]:
    """Called every few seconds; talks to Kickbase only when something is due. Sales that make room
    come before the bids. {action id: result}."""
    with factory.begin() as s:
        lock_plan(s)
        at, draw = now or datetime.now(UTC), rng or random.Random()
        steps = [(place_late_sale, i) for i in due_sales(s, at, draw)]
        steps += [(place_late_bid, i) for i in due_bids(s, at, draw)]
    out = {}
    for step, action_id in steps:
        try:
            result = step(
                factory, settings, action_id, now=now, make_client=make_client, limits=limits
            )
        except Exception:
            log.exception("%s failed for action %s", step.__name__, action_id)
            continue
        if result not in ("off", "already"):  # nothing happened: nothing to report
            out[action_id] = result
    return out
