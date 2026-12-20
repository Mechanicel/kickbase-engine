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


def formation_of(players: list[LineupPlayer]) -> str:
    """Formation string of a (possibly incomplete) set of players, e.g. '4-4-2'."""
    c = Counter(p.position for p in players)
    return f"{c[DEF]}-{c[MID]}-{c[FWD]}"


def best_lineup(squad: list[LineupPlayer], formations: list[str] | None = None) -> Lineup:
    """Best lineup for the squad (C++: kernel/src/lineup.cpp).

    Formations the squad can fill completely win over formations with empty slots; ties are decided
    in favour of the players and formation already set."""
    rows = [(p.position, p.expected, p.current_slot is not None, p.name) for p in squad]
    formation, chosen, total = core.kernel().best_lineup(rows, formations or FORMATIONS)
    return Lineup(formation, [squad[i] for i in chosen], total)


def current_lineup(squad: list[LineupPlayer]) -> Lineup | None:
    """The lineup the manager has set now (players that have a slot), None if there is none."""
    inl = sorted(
        (p for p in squad if p.current_slot is not None), key=lambda p: p.current_slot or 0
    )
    if not inl:
        return None
    return Lineup(formation_of(inl), inl, sum(p.expected for p in inl))
