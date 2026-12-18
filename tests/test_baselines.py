import pytest

from kb.pipeline.baselines import (
    Game,
    daily_returns,
    momentum_forecast,
    points_forecast,
    trend_streak,
)
from kb.pipeline.forecast import Candidate, rank_buys, rank_sells


def test_daily_returns():
    assert daily_returns([100, 110, 99]) == pytest.approx([0.10, -0.10])
    assert daily_returns([100]) == []


def test_momentum_carries_last_day_forward_with_decay():
    rets = [0.01, 0.02]
    assert momentum_forecast(rets, horizon=1, window=1) == pytest.approx(0.02)
    assert momentum_forecast(rets, horizon=3, window=1, decay=1.0) == pytest.approx(0.06)
    assert momentum_forecast(rets, horizon=2, window=1, decay=0.5) == pytest.approx(0.02 + 0.01)
    assert momentum_forecast(rets, horizon=1, window=2) == pytest.approx(0.015)
    assert momentum_forecast([], horizon=3) == 0.0


def test_trend_streak_is_signed():
    assert trend_streak([-0.1, 0.1, 0.2, 0.3]) == 3
    assert trend_streak([0.1, -0.1, -0.2]) == -2
    assert trend_streak([]) == 0


def test_points_forecast_uses_played_games_and_play_share():
    games = [Game(i, p) for i, p in enumerate([100, None, 60, None, 80])]
    # played 3 of 5, mean 80 -> 80 * 0.6
    assert points_forecast(games, n=5) == pytest.approx(48.0)
    assert points_forecast([Game(0, None)], n=5) == 0.0
    assert points_forecast([], n=5) == 0.0


def c(pid, price, p1, p3, status=0):
    return Candidate(pid, pid, price, p1, p3, status, {})


def test_rank_buys_filters_and_orders_by_expected_money_gain():
    market = [
        c("cheap_small", 1_000_000, 0.02, 0.06),  # gain 60k
        c("big", 8_000_000, 0.01, 0.03),  # gain 240k
        c("hurt", 5_000_000, 0.03, 0.09, status=2),  # not fit
        c("weak", 5_000_000, 0.00, 0.03),  # no rise tomorrow
        c("too_dear", 20_000_000, 0.03, 0.09),  # over budget
        c("owned", 3_000_000, 0.03, 0.09),
        c("flat", 3_000_000, 0.004, 0.01),  # below threshold
    ]
    got = rank_buys(market, budget=10_000_000, owned={"owned"})
    assert [x.player_id for x in got] == ["big", "cheap_small"]
    assert rank_buys(market, budget=None, owned=set())[0].player_id == "too_dear"


def test_rank_sells_orders_by_expected_money_loss():
    squad = [
        c("a", 10_000_000, -0.01, -0.03),
        c("b", 2_000_000, -0.02, -0.10),
        c("c", 5_000_000, 0.01, -0.05),
    ]
    assert [x.player_id for x in rank_sells(squad)] == ["a", "b"]  # c still rising tomorrow


def test_player_details_model_parses_api_fields():
    from kb.collectors.models import PlayerDetails

    d = PlayerDetails.model_validate(
        {
            "i": 7,
            "tid": "89",
            "tn": "Frankfurt",
            "st": 0,
            "stl": [2],
            "prob": 5,
            "mc": 1,
            "cv": 6300000,
            "x": 1,
        }
    )
    assert (d.player_id, d.team_name, d.status_list, d.start_prob, d.cv) == (
        "7",
        "Frankfurt",
        [2],
        5,
        6300000,
    )


def test_series_split_on_zero_values_and_gaps():
    from datetime import date, timedelta

    from kb.pipeline import evaluate as ev

    d0 = date(2026, 1, 1)

    class FakeSession:
        def execute(self, *_):
            class R:
                def all(self_inner):
                    vals = [0, 0, 100, 110, 120, 0, 50, 60]  # zeros = not in the game yet
                    return [("p", d0 + timedelta(days=i), v) for i, v in enumerate(vals)]

            return R()

    assert ev.market_value_series(FakeSession()) == {"p": [100.0, 110.0, 120.0]}
