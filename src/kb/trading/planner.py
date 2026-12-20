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

import itertools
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


def _as_holding(o: Offer) -> Holding:
    return Holding(o.player_id, o.name, o.position, o.price, o.pred3, o.points)


def fieldable(holdings: list[Holding]) -> int:
    """How many of these players can be on the pitch at once (e.g. only one of two goalkeepers)."""
    if not holdings:
        return 0
    return len(
        best_lineup([LineupPlayer(h.player_id, h.name, h.position, 1.0) for h in holdings]).players
    )


FREE, FILL, STRICT = 0, 1, 2
PHASE_TEXT = {
    FREE: "free trading, debt allowed if repairable",
    FILL: "filling the team for the matchday",
    STRICT: "last days: budget and team must be ready",
}


def phase_of(days_to_lock: float | None, limits: Limits) -> int:
    if days_to_lock is None or days_to_lock > limits.fill_window_days:
        return FREE
    return FILL if days_to_lock > limits.strict_window_days else STRICT


def _fill_candidates(squad: list[Holding], market: list[Offer], limits: Limits) -> list[Offer]:
    """Offers that could fill a gap in time, best points per money first, a few per position."""
    if fieldable(squad) >= limits.min_squad_at_lock and any(h.position == 1 for h in squad):
        return []
    out: list[Offer] = []
    for position in (1, 2, 3, 4):
        ranked = sorted(
            (o for o in market if o.before_lock and o.position == position),
            key=lambda o: (o.points + 1) / o.bid,
            reverse=True,
        )
        out += ranked[:MAX_FILL_PER_POSITION]
    return sorted(out, key=lambda o: (o.points + 1) / o.bid, reverse=True)


def _lineup_total(holdings: list[Holding], extra: list[Offer], weight: float) -> float:
    squad = [LineupPlayer(h.player_id, h.name, h.position, h.points) for h in holdings]
    squad += [LineupPlayer(o.player_id, o.name, o.position, o.points * weight) for o in extra]
    return best_lineup(squad).total if squad else 0.0


def _search_kernel(
    squad: list[Holding],
    market: list[Offer],
    cash: int,
    phase: int,
    points_count: bool,
    limits: Limits,
) -> tuple[list[int], list[int], bool]:
    """The same search in C++ (kernel/src/planner.cpp)."""
    return core.kernel().search_trades(
        squad=[(h.position, h.value, h.pred3, h.points, h.name) for h in squad],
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


def _search_python(
    squad: list[Holding],
    market: list[Offer],
    cash: int,
    phase: int,
    points_count: bool,
    limits: Limits,
) -> tuple[list[int], list[int], bool]:
    """Reference implementation: indices of the players to sell and to bid on, and feasibility."""
    squad_value = sum(h.value for h in squad)
    replacement = limits.replacement_cost_share * squad_value / len(squad) if squad else 0.0

    # candidates: players forecast to fall; if money is missing, also the others (least harmful first)
    sells = sorted(squad, key=lambda h: h.pred3)
    if cash >= 0:
        sells = [h for h in sells if _sell_gain(h) > 0]
    sells = sells[:MAX_SELL_CANDIDATES]
    buys = sorted(
        (
            o
            for o in market
            if _buy_gain(o, limits.bid_win_probability) > limits.min_gain_per_action
        ),
        key=lambda o: _buy_gain(o, limits.bid_win_probability),
        reverse=True,
    )[:MAX_BUY_CANDIDATES]
    if phase != FREE:  # gaps come first: add offers that fill them, even without a gain
        fill = _fill_candidates(squad, market, limits)
        buys = fill + [o for o in buys if o not in fill]
        buys = buys[:MAX_ALL_BUY_CANDIDATES]

    on_pitch_now = fieldable(squad)
    now_points = _lineup_total(squad, [], 0) if points_count else 0.0
    best_key: tuple | None = None
    best: tuple = ((), ())
    subsets_b = [c for n in range(len(buys) + 1) for c in itertools.combinations(buys, n)]
    for n_s in range(len(sells) + 1):
        for sold in itertools.combinations(sells, n_s):
            sold_ids = {h.player_id for h in sold}
            proceeds = sum(h.value for h in sold)
            kept = len(squad) - n_s
            keep_list = [h for h in squad if h.player_id not in sold_ids]
            on_pitch = fieldable(keep_list)  # the minimum is about players who can play, not heads
            surplus = sorted((h.value for h in keep_list), reverse=True)
            recoverable = sum(surplus[: max(0, kept - limits.min_squad_at_lock)])
            sell_score = sum(_sell_gain(h) for h in sold)
            for bought in subsets_b:
                if kept + len(bought) > limits.max_squad:
                    continue
                after = cash + proceeds - sum(o.bid for o in bought)
                debt = max(0, -after)
                if phase == FREE:
                    allowed = min(recoverable, limits.max_debt_share * squad_value)
                    violation = max(0, debt - allowed)
                else:
                    arriving = [_as_holding(o) for o in bought if o.before_lock]
                    filled = fieldable(keep_list + arriving)
                    missing = max(0, limits.min_squad_at_lock - filled)
                    missing += not any(h.position == 1 for h in keep_list + arriving)
                    violation = debt + missing * 10**9
                    if phase == STRICT:  # a negative budget costs the whole matchday
                        violation += (debt > 0) * 10**15
                    else:  # never sell below what can play now while there is a gap to fill
                        floor = min(limits.min_squad_at_lock, on_pitch_now)
                        violation += (on_pitch < floor) * 10**12
                score = sell_score + sum(_buy_gain(o, limits.bid_win_probability) for o in bought)
                score -= limits.min_gain_per_action * (n_s + len(bought))
                score -= replacement * max(0, limits.min_squad_at_lock - on_pitch - len(bought))
                if points_count:
                    gain_pts = (
                        _lineup_total(keep_list, list(bought), limits.bid_win_probability)
                        - now_points
                    )
                    score += limits.value_per_point * gain_pts
                # whole euros: a real tie is decided by "fewer actions", never by rounding noise
                key = (-violation, round(score), -(n_s + len(bought)))
                if best_key is None or key > best_key:
                    best_key, best = key, (sold, bought)

    sold, bought = best
    index_s = {id(h): i for i, h in enumerate(squad)}
    index_b = {id(o): i for i, o in enumerate(market)}
    feasible = best_key is not None and best_key[0] == 0
    return [index_s[id(h)] for h in sold], [index_b[id(o)] for o in bought], feasible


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
    search = _search_python if core.kernel() is None else _search_kernel
    sold_idx, bought_idx, feasible = search(squad, market, cash, phase, points_count, limits)
    sold = [squad[i] for i in sold_idx]
    bought = [market[i] for i in bought_idx]
    actions = [
        Action(
            "sell",
            h.player_id,
            h.name,
            h.value,
            _sell_gain(h),
            {"pred_3d": h.pred3, "price": h.value},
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
            {"pred_3d": o.pred3, "price": o.price, "bid": o.bid, "expires_at": o.expires_at},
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
