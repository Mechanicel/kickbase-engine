"""Lineup optimizer: the formation and eleven players with the most expected points.

Points add up and each position is filled independently, so for a given formation the best choice
is simply the top players per position; the best formation is then the one with the highest sum.
No integer programming needed (squads have at most about 14 players).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from kb import core

# Allowed formations (defenders-midfielders-forwards, plus one goalkeeper). Not documented by Kickbase;
# 4-4-2, 3-5-2 and 5-4-1 were seen in this league, the rest is the classic Kickbase list (assumption).
FORMATIONS = ["3-4-3", "3-5-2", "4-3-3", "4-4-2", "4-5-1", "5-3-2", "5-4-1"]
GK, DEF, MID, FWD = 1, 2, 3, 4


@dataclass(frozen=True)
class LineupPlayer:
    player_id: str
    name: str
    position: int  # 1 GK, 2 DEF, 3 MID, 4 FWD
    expected: float  # expected points in the next matchday (0 if injured or without a game)
    current_slot: int | None = None  # slot in the current lineup, None = not in it


@dataclass(frozen=True)
class Lineup:
    formation: str
    players: list[LineupPlayer]  # ordered by slot: GK, DEF..., MID..., FWD...
    total: float


def _counts(formation: str) -> tuple[int, int, int]:
    d, m, f = (int(x) for x in formation.split("-"))
    return d, m, f


def formation_of(players: list[LineupPlayer]) -> str:
    """Formation string of a (possibly incomplete) set of players, e.g. '4-4-2'."""
    c = Counter(p.position for p in players)
    return f"{c[DEF]}-{c[MID]}-{c[FWD]}"


def best_lineup(squad: list[LineupPlayer], formations: list[str] | None = None) -> Lineup:
    """Best lineup for the squad.

    Formations that the squad can fill completely always win over formations with empty slots (a
    player with negative expected points is still fielded rather than leaving a slot open). Only if
    the squad is too small for every formation, free slots stay empty.

    Ties are decided in favour of players who are already in the lineup and of the current formation,
    so the suggestion does not change for no reason."""
    if (k := core.kernel()) is not None:
        rows = [(p.position, p.expected, p.current_slot is not None, p.name) for p in squad]
        formation, chosen, total = k.best_lineup(rows, formations or FORMATIONS)
        return Lineup(formation, [squad[i] for i in chosen], total)
    cur = formation_of([p for p in squad if p.current_slot is not None])

    def ranked(pos: int) -> list[LineupPlayer]:
        return sorted(
            (p for p in squad if p.position == pos),
            key=lambda p: (-p.expected, p.current_slot is None, p.name),
        )

    by_pos = {pos: ranked(pos) for pos in (GK, DEF, MID, FWD)}
    options = formations or FORMATIONS
    fillable = [
        f
        for f in options
        if len(by_pos[GK]) >= 1
        and len(by_pos[DEF]) >= _counts(f)[0]
        and len(by_pos[MID]) >= _counts(f)[1]
        and len(by_pos[FWD]) >= _counts(f)[2]
    ]
    best: Lineup | None = None
    for f in fillable or options:
        d, m, fw = _counts(f)
        chosen = by_pos[GK][:1] + by_pos[DEF][:d] + by_pos[MID][:m] + by_pos[FWD][:fw]
        total = sum(p.expected for p in chosen)
        better = best is None or total > best.total + 1e-9
        tie_cur = (
            best is not None
            and abs(total - best.total) <= 1e-9
            and f == cur
            and best.formation != cur
        )
        if better or tie_cur:
            best = Lineup(f, chosen, total)
    assert best is not None
    return best


def current_lineup(squad: list[LineupPlayer]) -> Lineup | None:
    """The lineup the manager has set now (players that have a slot), None if there is none."""
    inl = sorted(
        (p for p in squad if p.current_slot is not None), key=lambda p: p.current_slot or 0
    )
    if not inl:
        return None
    return Lineup(formation_of(inl), inl, sum(p.expected for p in inl))
