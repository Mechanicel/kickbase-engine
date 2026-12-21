from datetime import UTC, datetime, timedelta

import pytest

from kb.pipeline.evaluate import backtest_points_fixture
from kb.pipeline.points import (
    Case,
    TeamGame,
    TeamResult,
    cases_at,
    forecast_points,
    parse_minutes,
)

T0 = datetime(2026, 8, 1, 15, 30, tzinfo=UTC)
S = "2026/2027"


def day(n):
    return T0 + timedelta(days=7 * n)


def game(n, home, away, points=None, minutes=90, team=None, finished=True, season=S):
    played = minutes if points is not None else 0
    return TeamGame(day(n), season, n + 1, home, away, points, played, team, finished)


def strong_beats_weak():
    return [TeamResult(day(0), S, "A", "B", 3, 0), TeamResult(day(1), S, "B", "A", 0, 3)]


def test_parse_minutes():
    assert parse_minutes("92'") == 92
    assert parse_minutes(None) == 90


def test_the_same_player_is_worth_more_against_a_weak_opponent():
    past = [game(0, "A", "B", 80, team="A"), game(1, "B", "A", 80, team="A")]
    cases = [
        Case("easy", 2, past, game(2, "A", "B", finished=False), "A"),
        Case("hard", 2, past, game(2, "B", "A", finished=False), "B"),
        Case("unknown", 2, past, game(2, "C", "D", finished=False), None),
    ]
    f = forecast_points(cases, strong_beats_weak())
    assert f["unknown"].value == pytest.approx(80.0)
    assert f["unknown"].fixture == 0.0
    assert f["easy"].value > 90
    assert f["hard"].value < 70
    assert f["easy"].value == pytest.approx(f["easy"].play_share * (80.0 + f["easy"].fixture))


def test_results_after_the_coming_game_are_not_used():
    past = [game(0, "A", "B", 80, team="A")]
    case = Case("p", 3, past, game(1, "A", "B", finished=False), "A")
    later = TeamResult(day(5), S, "A", "B", 0, 9)
    assert forecast_points([case], strong_beats_weak()[:1]) == forecast_points(
        [case], [*strong_beats_weak()[:1], later]
    )


def test_cases_use_only_games_before_the_moment_and_the_current_team_as_fallback():
    games = {
        "p": [
            game(0, "A", "B", 50, team="A"),
            game(1, "B", "A"),
            game(2, "A", "C", finished=False),
        ],
        "moved": [game(2, "C", "D", finished=False)],
        "done": [game(0, "A", "B", 10, team="A")],
    }
    cases = {
        c.player_id: c
        for c in cases_at(games, {"p": 2, "moved": 3, "done": 4}, {"p": "A", "moved": "X"}, day(2))
    }
    assert set(cases) == {"p", "moved"}
    assert [g.points for g in cases["p"].past] == [50, None]
    assert cases["p"].team_id == "A"  # no team stored for the coming game: the current one
    assert cases["moved"].team_id is None  # current team does not play in that game


def test_backtest_compares_both_rules_on_the_newest_season():
    games = {
        "a": [game(n, "A", "B", 60 + 10 * (n % 2), team="A") for n in range(6)],
        "b": [game(n, "A", "B", 40 if n % 2 else None, team="B") for n in range(6)],
    }
    results = [TeamResult(day(n), S, "A", "B", 2, 1) for n in range(6)]
    got = backtest_points_fixture(games, results, {"a": 3, "b": 2}, {}, first_matchday=5)
    assert got["season"] == S and got["matchdays"] == 2 and got["n"] == 4
    assert got["mae_last5_rule"] > 0 and got["mae_fixture_rule"] > 0
    assert backtest_points_fixture({}, [], {}, {}) == {"n": 0}
