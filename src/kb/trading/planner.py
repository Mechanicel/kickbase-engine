"""Trading plan: which players to sell and to bid on. Pure functions, no I/O, no real actions.

It is a knapsack problem with side conditions. All combinations of the pre-filtered sell and buy
candidates are tried, so the result is exact and the number of actions is whatever pays off.

Rules (Kickbase checks them at the kickoff of a matchday, the "lock"):
- At the lock the budget must not be negative and the squad must be able to field enough players.
  Far from the lock the budget may be negative, as long as it can be repaired by selling
  surplus players without falling below the minimum squad.
- Worst cases point in opposite directions: for the budget every bid is assumed to win, for the
  squad size no bid is assumed to win.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kb import core
from kb.pipeline.lineup import FORMATIONS, LineupPlayer, best_lineup

MAX_SELL_CANDIDATES = 12
MAX_BUY_CANDIDATES = 8
MAX_FILL_PER_POSITION = 3
MAX_ALL_BUY_CANDIDATES = 9  # every extra candidate doubles the search


@dataclass(frozen=True)
class Limits:
    min_squad_at_lock: int = 11
    max_squad: int = 16  # confirmed by the owner (matches the league field `mppu`)
    max_debt_share: float = (
        0.33  # assumption: overdraft cap as share of squad value, not documented
    )
    min_gain_per_action: int = 100_000  # an action must be worth it, this avoids churn
    # Phases before the next lock (a normal week: Fri-Mon free, Tue-Wed filling, Thu-Fri strict)
    fill_window_days: float = 4.0  # from here on filling the team comes first
    strict_window_days: float = 2.0  # from here on the budget rule beats everything
    points_window_days: float = 4.0  # lineup points count only when the lock is this close
    value_per_point: int = 10_000  # assumption: money equivalent of one expected point
    bid_win_probability: float = 0.8  # share of past winning prices covered by the buffer
    # selling below the minimum squad means buying again before the lock: premium on an average player
    replacement_cost_share: float = 0.03


@dataclass(frozen=True)
class Holding:
    player_id: str
    name: str
    position: int
    value: int  # market value = what selling to Kickbase pays
    pred3: float
    points: float  # expected points next game
    fit: bool = True  # injured or suspended players do not count towards the eleven


@dataclass(frozen=True)
class Offer:
    player_id: str
    name: str
    position: int
    price: int
    bid: int
    pred3: float
    points: float
    expires_at: str | None = None
    before_lock: bool = True  # the offer ends before the next lock, so a win counts for it


@dataclass(frozen=True)
class Action:
    kind: str  # "buy" | "sell"
    player_id: str
    name: str
    amount: int  # bid, or sale proceeds
    expected_gain: float
    details: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Plan:
    actions: list[Action]
    budget_after: int  # if all bids win
    squad_after: int  # if no bid wins
    feasible: bool
    note: str


def _sell_gain(h: Holding) -> float:
    return -h.value * h.pred3  # loss avoided (negative if the value is forecast to rise)


def _buy_gain(o: Offer, p_win: float) -> float:
    return p_win * (o.price * (1 + o.pred3) - o.bid)


def fieldable(holdings: list[Holding]) -> int:
    """How many of these players can actually play at once: fit ones only, one goalkeeper."""
    fit = [h for h in holdings if h.fit]
    if not fit:
        return 0
    return len(
        best_lineup([LineupPlayer(h.player_id, h.name, h.position, 1.0) for h in fit]).players
    )


FREE, FILL, STRICT = 0, 1, 2
PHASE_TEXT = {
    FREE: "free trading, debt up to a third of the squad value",
    FILL: "filling the team for the matchday",
    STRICT: "last days: budget and team must be ready",
}


def phase_of(days_to_lock: float | None, limits: Limits) -> int:
    if days_to_lock is None or days_to_lock > limits.fill_window_days:
        return FREE
    return FILL if days_to_lock > limits.strict_window_days else STRICT


def _search(
    squad: list[Holding],
    market: list[Offer],
    cash: int,
    phase: int,
    points_count: bool,
    limits: Limits,
) -> tuple[list[int], list[int], bool]:
    """The search over all sale and bid combinations (C++: kernel/src/planner.cpp)."""
    return core.kernel().search_trades(
        squad=[(h.position, h.value, h.pred3, h.points, h.name, h.fit) for h in squad],
        market=[
            (o.position, o.price, o.bid, o.pred3, o.points, o.name, o.before_lock) for o in market
        ],
        cash=cash,
        phase=phase,
        points_count=points_count,
        min_squad_at_lock=limits.min_squad_at_lock,
        max_squad=limits.max_squad,
        max_debt_share=limits.max_debt_share,
        min_gain_per_action=limits.min_gain_per_action,
        value_per_point=limits.value_per_point,
        bid_win_probability=limits.bid_win_probability,
        replacement_cost_share=limits.replacement_cost_share,
        max_sell_candidates=MAX_SELL_CANDIDATES,
        max_buy_candidates=MAX_BUY_CANDIDATES,
        max_fill_per_position=MAX_FILL_PER_POSITION,
        max_all_buy_candidates=MAX_ALL_BUY_CANDIDATES,
        formations=FORMATIONS,
    )


def _room_sales(
    squad: list[Holding],
    sold: list[Holding],
    bought: list[Offer],
    cash: int,
    phase: int,
    limits: Limits,
) -> dict[str, Offer]:
    """Which sale only makes room for which bid: {sold player: the bid that takes the place}.

    Far from the lock and with money at hand, the search sells a rising player only because the
    squad is full. Such a sale waits for its bid and is sent shortly before it (late_bids.py); a
    falling player is sold at once. The bids that end first use the places that are free.
    """
    if phase != FREE or cash < 0:
        return {}
    free = limits.max_squad - len(squad) + sum(_sell_gain(h) > 0 for h in sold)
    by_end = sorted(bought, key=lambda o: (o.expires_at is None, o.expires_at or ""))
    waiting = by_end[max(0, free) :]
    makers = sorted((h for h in sold if not _sell_gain(h) > 0), key=_sell_gain, reverse=True)
    return {h.player_id: o for h, o in zip(makers, waiting, strict=False)}


def plan_trades(
    squad: list[Holding],
    market: list[Offer],
    *,
    budget: int,
    reserved: int = 0,
    days_to_lock: float | None,
    limits: Limits = Limits(),
) -> Plan:
    """Best combination of sales and bids. `reserved` is money tied up in bids already open."""
    phase = phase_of(days_to_lock, limits)
    points_count = days_to_lock is not None and days_to_lock <= limits.points_window_days
    cash = budget - reserved
    sold_idx, bought_idx, feasible = _search(squad, market, cash, phase, points_count, limits)
    sold = [squad[i] for i in sold_idx]
    bought = [market[i] for i in bought_idx]
    room_for = _room_sales(squad, sold, bought, cash, phase, limits)
    needs = {o.player_id: pid for pid, o in room_for.items()}
    actions = [
        Action(
            "sell",
            h.player_id,
            h.name,
            h.value,
            _sell_gain(h),
            {"pred_3d": h.pred3, "price": h.value}
            | ({"for_bid": room_for[h.player_id].player_id} if h.player_id in room_for else {}),
        )
        for h in sold
    ]
    actions += [
        Action(
            "buy",
            o.player_id,
            o.name,
            o.bid,
            _buy_gain(o, limits.bid_win_probability),
            {"pred_3d": o.pred3, "price": o.price, "bid": o.bid, "expires_at": o.expires_at}
            | ({"needs_sale": needs[o.player_id]} if o.player_id in needs else {}),
        )
        for o in bought
    ]
    budget_after = cash + sum(h.value for h in sold) - sum(o.bid for o in bought)
    when = (
        "no matchday in sight"
        if days_to_lock is None
        else f"next kickoff in {days_to_lock:.1f} days"
    )
    mode = PHASE_TEXT[phase]
    note = f"{when}, {mode}" + (
        "" if feasible else "; the lock rules cannot be met with this squad"
    )
    return Plan(actions, budget_after, len(squad) - len(sold), feasible, note)
