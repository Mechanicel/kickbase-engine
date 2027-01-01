"""Swap a weak player for a clearly better one shortly before a matchday, without risking a gap.

Step 1: bid for the better player. Step 2, only once that player is in the squad: sell the one that
dropped out of the best lineup. The bid may push the budget below zero if the sale of the replaced
player covers it and there is time left for that sale before the lock.

A full squad has no place for the new player. Then a bench player makes room: one that is in the
best eleven neither before nor after the swap and is not needed for a complete team. It is sold
shortly before the bid (late_bids.py), so the eleven stays as it is if the bid loses.
Uses the lineup optimizer of the kernel.
"""

from __future__ import annotations

from datetime import datetime

from kb.pipeline.lineup import LineupPlayer, best_lineup
from kb.trading.planner import Action, Holding, Limits, Offer, fieldable

MIN_UPGRADE_POINTS = 20.0  # expected points the eleven must gain (our own threshold)
MAX_OPEN_UPGRADES = 2
COVER_SHARE = 0.95  # share of the replaced player's value a bid may count on (values move)


def _lineup(holdings: list[Holding]):
    return best_lineup(
        [
            LineupPlayer(h.player_id, h.name, h.position, h.points if h.fit else 0.0)
            for h in holdings
        ]
    )


def _with(squad: list[Holding], o: Offer) -> list[Holding]:
    return [*squad, Holding(o.player_id, o.name, o.position, o.price, o.pred3, o.points)]


def cover(h: Holding) -> int:
    return int(COVER_SHARE * h.value)


def _room_maker(
    current: list[Holding], before: set[str], after: set[str], may_go: set[str], limits: Limits
) -> Holding | None:
    """Who leaves a full squad so that a bid has room: a player of ours who is in the best eleven
    neither now nor after the swap and is not needed for a complete team; of those the one
    expected to gain the least. The eleven stays as it is if the bid loses."""
    best = None
    for h in current:
        if h.player_id not in may_go or h.player_id in before or h.player_id in after:
            continue
        rest = [x for x in current if x.player_id != h.player_id]
        if fieldable(rest) < min(limits.min_squad_at_lock, fieldable(current)):
            continue
        if best is None or h.value * h.pred3 < best.value * best.pred3:
            best = h
    return best


def upgrade_bids(
    squad: list[Holding],
    offers: list[Offer],
    *,
    cash: int,
    covered: int = 0,
    open_upgrades: int,
    taken: set[str],
    limits: Limits,
    debt_deadline: datetime | None = None,
    owned: set[str] | None = None,
    heads: int | None = None,
) -> list[Action]:
    """Bids for players that clearly improve the eleven, and the sales that make room for them.

    `cash` is the money left if every open bid wins, without any sale. `covered` is what the sales
    promised by earlier upgrade bids will bring. A bid that needs such a sale must end before
    `debt_deadline`, so that the sale still happens before the lock.

    `owned`: the players of `squad` that are really ours (it may also hold players of open bids).
    `heads`: players plus bids that may fill the squad. In a full squad a bench player is sold
    shortly before the bid (`for_bid`, see late_bids.py); its proceeds count as money for the bid.
    """
    out: list[Action] = []
    current = list(squad)
    may_go = {h.player_id for h in squad} if owned is None else set(owned)
    heads = len(squad) if heads is None else heads
    bids = 0
    while open_upgrades + bids < MAX_OPEN_UPGRADES:
        full = heads >= limits.max_squad
        base = _lineup(current)
        before = {p.player_id for p in base.players}
        best: tuple[float, Offer, Holding, Holding | None] | None = None
        for o in offers:
            if o.player_id in taken or not o.before_lock:
                continue
            new = _lineup(_with(current, o))
            after = {p.player_id for p in new.players}
            gain = new.total - base.total
            if gain < MIN_UPGRADE_POINTS or o.player_id not in after:
                continue
            dropped = before - after
            if len(dropped) != 1:  # fills an empty place: that is the planner's job
                continue
            replaced = next(h for h in current if h.player_id in dropped)
            maker = _room_maker(current, before, after, may_go, limits) if full else None
            if full and maker is None:
                continue
            money = cash + (cover(maker) if maker else 0)
            if o.bid > money + covered + cover(replaced):
                continue
            if o.bid > money:  # needs the sale of the replaced player: only with time left for it
                end = datetime.fromisoformat(o.expires_at) if o.expires_at else None
                if debt_deadline is None or end is None or end >= debt_deadline:
                    continue
            if best is None or gain > best[0]:
                best = (gain, o, replaced, maker)
        if best is None:
            break
        gain, o, replaced, maker = best
        cash += (cover(maker) if maker else 0) - o.bid
        covered += cover(replaced)
        details = {
            "replaces": replaced.player_id,
            "points_gain": round(gain, 1),
            "price": o.price,
            "bid": o.bid,
            "expires_at": o.expires_at,
            "position": o.position,
            "points": o.points,
            "budget_after_plan": cash,  # below zero until the replaced player is sold
        }
        gone = {replaced.player_id}
        if maker is not None:
            details["needs_sale"] = maker.player_id
            gone.add(maker.player_id)
            out.append(
                Action(
                    "sell",
                    maker.player_id,
                    maker.name,
                    maker.value,
                    0.0,
                    {"for_bid": o.player_id, "for_upgrade": True, "price": maker.value},
                )
            )
        out.append(Action("buy", o.player_id, o.name, o.bid, 0.0, details))
        bids += 1
        heads += 0 if maker is not None else 1
        taken = taken | {o.player_id}
        may_go -= gone
        current = [h for h in _with(current, o) if h.player_id not in gone]
    return out


def replaced_sales(
    squad: list[Holding], swaps: list[tuple[str, str]], *, limits: Limits
) -> list[Action]:
    """(new player, replaced player) pairs of won upgrade bids: sell the replaced one if it is safe."""
    out: list[Action] = []
    current = list(squad)
    for new_id, old_id in swaps:
        ids = {h.player_id for h in current}
        if new_id not in ids or old_id not in ids:
            continue  # the new player has not arrived (or the old one is gone already)
        rest = [h for h in current if h.player_id != old_id]
        if fieldable(rest) < min(limits.min_squad_at_lock, fieldable(current)):
            continue
        if old_id in {p.player_id for p in _lineup(current).players}:
            continue  # still needed in the best eleven
        old = next(h for h in current if h.player_id == old_id)
        out.append(
            Action(
                "sell",
                old_id,
                old.name,
                old.value,
                0.0,
                {"replaced_by": new_id, "price": old.value},
            )
        )
        current = rest
    return out
