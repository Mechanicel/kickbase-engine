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
    """Predicted cumulative relative change over `horizon` days: the mean of the last `window` daily
    changes carried forward, damped by `decay` per further day. 0.0 without history."""
    return core.kernel().momentum_forecast(list(returns), horizon, window, decay)


def trend_streak(returns: Sequence[float]) -> int:
    """Signed length of the current same-direction streak (+5 = 5 rising days, -3 = 3 falling)."""
    return core.kernel().trend_streak(list(returns))


@dataclass(frozen=True)
class Game:
    kickoff: object  # datetime; only ordering matters
    points: int | None  # None = did not play


def points_stats(past_games: Sequence[Game], *, n: int = 5) -> tuple[float, float]:
    """(mean points over the games played among the last `n`, share of the last `n` games played)."""
    return tuple(core.kernel().points_stats([g.points for g in past_games], n))


def points_forecast(past_games: Sequence[Game], *, n: int = 5) -> float:
    """Expected points in the next game: mean of the games played among the last `n`, times the
    share of those `n` team games the player played in."""
    avg, share = points_stats(past_games, n=n)
    return avg * share
