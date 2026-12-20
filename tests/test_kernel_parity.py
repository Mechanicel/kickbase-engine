# ruff: noqa: B023  (the closures are called right away, inside the same loop turn)
"""The C++ kernel must give the same results as the Python reference, ties included.

Random inputs with a fixed seed; values are drawn from small sets on purpose, so that equal scores
happen often and the tie rules are exercised. Skipped without the kernel, unless KB_REQUIRE_KERNEL=1
(set in CI), in which case a missing kernel is a failure.
"""

from __future__ import annotations

import dataclasses
import os
import random

import pytest

from kb import core
from kb.pipeline import baselines, lineup
from kb.pipeline.baselines import Game
from kb.pipeline.lineup import LineupPlayer
from kb.trading import planner
from kb.trading.planner import Holding, Limits, Offer

if core._kbcore is None and os.environ.get("KB_REQUIRE_KERNEL") != "1":
    pytest.skip("kernel not built in this environment", allow_module_level=True)


def test_kernel_is_built():
    assert core._kbcore is not None


def both(monkeypatch, call):
    """Run `call` with the Python implementation and with the kernel."""
    monkeypatch.setenv("KB_KERNEL", "python")
    reference = call()
    monkeypatch.delenv("KB_KERNEL")
    assert core.kernel() is not None
    return reference, call()


def test_baselines_match(monkeypatch):
    rng = random.Random(1)
    for _ in range(3000):
        rets = [
            rng.choice([0.0, 0.01, -0.01, rng.uniform(-0.2, 0.2)])
            for _ in range(rng.randint(0, 12))
        ]
        h, w, d = rng.randint(1, 5), rng.randint(1, 8), rng.choice([0.85, 0.95, 1.0])
        games = [
            Game(i, rng.choice([None, None, -3, 0, 40, 101])) for i in range(rng.randint(0, 9))
        ]
        for call in (
            lambda: baselines.momentum_forecast(rets, horizon=h, window=w, decay=d),
            lambda: baselines.trend_streak(rets),
            lambda: baselines.points_stats(games, n=5),
        ):
            reference, got = both(monkeypatch, call)
            assert got == reference


def random_squad(rng, size):
    out = []
    slots = rng.sample(range(11), k=min(11, rng.randint(0, size)))
    for i in range(size):
        out.append(
            LineupPlayer(
                f"p{i}",
                rng.choice(["a", "b", "Zoë", f"n{i}"]),
                rng.choice([1, 2, 2, 2, 3, 3, 3, 4, 4]),
                rng.choice([0.0, -1.0, 10.0, 10.0, 25.5, rng.uniform(0, 150)]),
                slots[i] if i < len(slots) else None,
            )
        )
    return out


def test_lineup_matches(monkeypatch):
    rng = random.Random(2)
    for _ in range(4000):
        squad = random_squad(rng, rng.randint(1, 16))
        reference, got = both(monkeypatch, lambda: lineup.best_lineup(squad))
        assert got.formation == reference.formation
        assert [p.player_id for p in got.players] == [p.player_id for p in reference.players]
        assert got.total == pytest.approx(reference.total, abs=1e-9)


def random_trade_case(rng):
    def value():
        return rng.choice([500_000, 2_000_000, 10_000_000, rng.randrange(500_000, 30_000_000)])

    def pred():
        return rng.choice([-0.2, -0.05, 0.0, 0.05, 0.2, rng.uniform(-0.3, 0.3)])

    squad = [
        Holding(
            f"s{i}",
            f"s{i}",
            rng.choice([1, 2, 2, 3, 3, 4]),
            value(),
            pred(),
            rng.choice([0, 20, 60]),
        )
        for i in range(rng.randint(0, 15))
    ]
    market = []
    for i in range(rng.randint(0, 9)):
        price = value()
        market.append(
            Offer(
                f"m{i}",
                f"m{i}",
                rng.choice([1, 2, 3, 4]),
                price,
                int(price * 1.02),
                pred(),
                rng.choice([0, 40]),
            )
        )
    market = [dataclasses.replace(o, before_lock=rng.random() < 0.8) for o in market]
    budget = rng.choice(
        [0, -15_000_000, 3_000_000, 40_000_000, rng.randrange(-30_000_000, 60_000_000)]
    )
    days = rng.choice([None, 0.5, 1.5, 3.0, 3.5, 20.0])
    limits = Limits(max_squad=rng.choice([12, 16]), min_squad_at_lock=rng.choice([9, 11]))
    return squad, market, budget, days, limits


def test_trade_plan_matches(monkeypatch):
    rng = random.Random(3)
    for case in range(400):
        squad, market, budget, days, limits = random_trade_case(rng)
        reference, got = both(
            monkeypatch,
            lambda: planner.plan_trades(
                squad, market, budget=budget, days_to_lock=days, limits=limits
            ),
        )
        assert [(a.kind, a.player_id, a.amount) for a in got.actions] == [
            (a.kind, a.player_id, a.amount) for a in reference.actions
        ], case
        assert (got.budget_after, got.squad_after, got.feasible, got.note) == (
            reference.budget_after,
            reference.squad_after,
            reference.feasible,
            reference.note,
        ), case
