"""Rule-based baselines (phase 2). Pure functions, no I/O: easy to test and to port to the kernel.

A learned model (phase 3) is only adopted if it beats these on the same backtest.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass

from kb import core

MODEL_MV = "baseline-momentum-v2"  # last day's change carried forward, damped by 0.85/day
MV_WINDOW = 1  # beats the 3-day mean in season and off-season (365-day backtest)
MV_DECAY = 0.85  # v1 used 0.95; with a full year of data 0.85 is slightly better at 3 days
MODEL_POINTS = "baseline-points-v1"


def daily_returns(values: Sequence[float]) -> list[float]:
    """Day-over-day relative changes of consecutive daily values (non-positive values skipped)."""
    return [b / a - 1 for a, b in itertools.pairwise(values) if a > 0]


def momentum_forecast(
    returns: Sequence[float], *, horizon: int, window: int = 1, decay: float = 1.0
) -> float:
    """Predicted cumulative relative change over `horizon` days.

    The recent trend (mean of the last `window` daily changes) is carried forward; each further day
    is damped by `decay` (1.0 = constant rate). Returns 0.0 if there is no history.
    """
    if (k := core.kernel()) is not None:
        return k.momentum_forecast(list(returns), horizon, window, decay)
    if not returns:
        return 0.0
    recent = returns[-window:]
    rate = sum(recent) / len(recent)
    return sum(rate * decay**k for k in range(horizon))


def trend_streak(returns: Sequence[float]) -> int:
    """Signed length of the current same-direction streak (+5 = 5 rising days, -3 = 3 falling)."""
    if (k := core.kernel()) is not None:
        return k.trend_streak(list(returns))
    if not returns or returns[-1] == 0:
        return 0
    sign = returns[-1] > 0
    n = 0
    for r in reversed(returns):
        if r != 0 and (r > 0) == sign:
            n += 1
        else:
            break
    return n if sign else -n


@dataclass(frozen=True)
class Game:
    kickoff: object  # datetime; only ordering matters
    points: int | None  # None = did not play


def points_stats(past_games: Sequence[Game], *, n: int = 5) -> tuple[float, float]:
    """(mean points over the games played among the last `n`, share of the last `n` games played)."""
    if (k := core.kernel()) is not None:
        return tuple(k.points_stats([g.points for g in past_games], n))
    last = list(past_games)[-n:]
    played = [g.points for g in last if g.points is not None]
    if not last or not played:
        return 0.0, 0.0
    return sum(played) / len(played), len(played) / len(last)


def points_forecast(past_games: Sequence[Game], *, n: int = 5) -> float:
    """Expected points in the next game: mean of the games played among the last `n`, times the
    share of those `n` team games the player played in."""
    avg, share = points_stats(past_games, n=n)
    return avg * share
