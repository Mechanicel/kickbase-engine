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


def test_activity_transfer_parsing():
    from kb.collectors.models import ActivityFeed

    feed = ActivityFeed.model_validate(
        {
            "af": [
                {
                    "dt": "2026-12-17T12:16:00Z",
                    "t": 15,
                    "data": {"t": 1, "byr": "A", "pi": "7", "pn": "X", "tid": "9", "trp": 100},
                },
                {
                    "dt": "2026-12-17T12:17:00Z",
                    "t": 15,
                    "data": {"t": 2, "slr": "B", "pi": "8", "pn": "Y", "trp": 50},
                },
                {"dt": "2026-12-17T12:18:00Z", "t": 3, "data": {"pi": "9", "mv": 5}},
                {
                    "dt": "2026-12-17T12:19:00Z",
                    "t": 15,
                    "data": {"t": 9, "byr": "C", "pi": "1", "trp": 1},
                },
            ]
        }
    )
    parsed = [a.transfer() for a in feed.activities]
    assert parsed[0] == {
        "kind": "buy",
        "manager_name": "A",
        "player_id": "7",
        "player_name": "X",
        "team_id": "9",
        "price": 100,
    }
    assert (
        parsed[1]["kind"] == "sell"
        and parsed[1]["manager_name"] == "B"
        and parsed[1]["team_id"] is None
    )
    assert parsed[2] is None and parsed[3] is None  # not a transfer / unknown transfer kind


def test_value_day_in_effect_uses_22_oclock_berlin():
    from datetime import UTC, date, datetime

    from kb.pipeline.evaluate import value_day_in_effect

    assert value_day_in_effect(datetime(2026, 12, 17, 20, 59, tzinfo=UTC)) == date(
        2026, 12, 16
    )  # 21:59 local
    assert value_day_in_effect(datetime(2026, 12, 17, 21, 0, tzinfo=UTC)) == date(
        2026, 12, 17
    )  # 22:00 local


def test_bid_buffer_uses_observed_premiums_only_with_enough_samples():
    from kb.pipeline.forecast import DEFAULT_BID_BUFFER, bid_buffer

    deciles = [0, 0, 0, 0, 0, 0, 0.011, 0.026, 0.08]
    assert (
        bid_buffer({"usable": 5, "deciles": deciles}) == DEFAULT_BID_BUFFER
    )  # too few observations
    assert bid_buffer({"usable": 25, "deciles": deciles}) == pytest.approx(0.026)  # 80th percentile
    assert bid_buffer({"usable": 25, "deciles": [0.2] * 9}) == pytest.approx(0.08)  # clamped
    assert bid_buffer({"usable": 25, "deciles": [0.0] * 9}) == pytest.approx(
        0.01
    )  # never below 1 %
    assert bid_buffer({}) == DEFAULT_BID_BUFFER


def test_plan_bids_buffer_is_capped_by_half_the_gain_and_budget_is_shared():
    from kb.pipeline.forecast import plan_bids

    big = c("big", 10_000_000, 0.05, 0.10)  # buffer 3 % -> 10.3 M
    small_gain = c("small_gain", 10_000_000, 0.01, 0.02)  # buffer capped at 1 % -> 10.1 M
    plans = plan_bids([big, small_gain], budget=100_000_000, buffer=0.03)
    assert [p.bid for p in plans] == [10_300_000, 10_100_000]
    assert plans[0].buffer == pytest.approx(0.03) and plans[1].buffer == pytest.approx(0.01)
    assert plans[0].expected_net_gain == pytest.approx(10_000_000 * 1.10 - 10_300_000)

    # shared budget: the second bid no longer fits after the first one
    tight = plan_bids([big, small_gain], budget=15_000_000, buffer=0.03)
    assert [p.candidate.player_id for p in tight] == ["big"]
    # a bid is capped at the budget that is left but never below the asking price
    edge = plan_bids([big], budget=10_100_000, buffer=0.03)
    assert edge[0].bid == 10_100_000
    assert plan_bids([big], budget=9_999_999, buffer=0.03) == []


def test_plan_bids_rounds_up_and_drops_when_no_gain_is_left():
    from kb.pipeline.forecast import plan_bids

    p = plan_bids([c("a", 4_180_826, 0.03, 0.06)], budget=None, buffer=0.03)[0]
    assert p.bid % 1000 == 0 and p.bid >= 4_180_826 * 1.03
    # forecast 2 %, buffer capped at 1 %: still positive, but a rise of only 0.4 % net is kept
    assert plan_bids([c("b", 1_000_000, 0.01, 0.02)], budget=None, buffer=0.03)
