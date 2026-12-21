"""Expected points in the next game: the player's season average, shifted by the opponent.

The computation is in the kernel (`kernel/src/points.cpp`); this module loads and shapes the data.
Backtest: `kb run evaluate` (see docs/points-forecast.md).
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from kb import core
from kb.storage import models as m

MODEL_POINTS_FIXTURE = "points-fixture-v1"

# Kickbase scoring rules, read from the point events (docs/match-events.md)
WIN_POINTS = 15.0  # game won +15, game lost -15
GOAL_POINTS = 5.0  # per team goal +5, per goal conceded -5, while on the pitch
CLEAN_SHEET_POINTS = (
    50.0,
    30.0,
    20.0,
    10.0,
)  # full game: goalkeeper, defender, midfielder, forward
# Settings of the rule (chosen before the backtest, the result hardly depends on them)
HOME_FACTOR = 1.1
PREVIOUS_SEASON_TEAM = 0.4
PREVIOUS_SEASON_PLAYER = 0.25
PRIOR_TEAM_GAMES = 3.0
PRIOR_PLAYER_GAMES = 3.0
RECENT_GAMES = 5


@dataclass(frozen=True)
class TeamGame:
    """One team game of a player (played or not), or one that is still to come."""

    kickoff: datetime
    season: str
    matchday: int
    home_id: str
    away_id: str
    points: int | None  # None = did not play / not played yet
    minutes: int
    team_id: str | None  # the player's team in this game, if known
    finished: bool  # the game has a result


@dataclass(frozen=True)
class TeamResult:
    kickoff: datetime
    season: str
    home_id: str
    away_id: str
    home_goals: int
    away_goals: int


@dataclass(frozen=True)
class Case:
    """Everything known about one player before the coming game."""

    player_id: str
    position: int
    past: Sequence[TeamGame]
    coming: TeamGame
    team_id: str | None  # None = not one of the two teams: the fixture is not used


@dataclass(frozen=True)
class PointsForecast:
    value: float  # play_share * (average + fixture)
    average: float
    play_share: float
    fixture: float  # points more or less than usual because of the opponent


def parse_minutes(text: str | None) -> int:
    """`"92'"` -> 92. Unknown -> a full game."""
    found = re.search(r"\d+", text or "")
    return int(found.group()) if found else 90


def load_games(s: Session) -> dict[str, list[TeamGame]]:
    rows = s.execute(
        select(
            m.MatchPerformance.player_id,
            m.Fixture.kickoff,
            m.Fixture.season,
            m.Fixture.matchday,
            m.Fixture.home_id,
            m.Fixture.away_id,
            m.MatchPerformance.points,
            m.MatchPerformance.minutes,
            m.MatchPerformance.team_id,
            m.Fixture.home_goals,
        )
        .join(m.Fixture, m.Fixture.match_id == m.MatchPerformance.match_id)
        .order_by(m.MatchPerformance.player_id, m.Fixture.kickoff)
    )
    out: dict[str, list[TeamGame]] = defaultdict(list)
    for pid, kickoff, season, matchday, home, away, points, minutes, team, home_goals in rows:
        played = parse_minutes(minutes) if points is not None else 0
        out[pid].append(
            TeamGame(
                kickoff, season, matchday, home, away, points, played, team, home_goals is not None
            )
        )
    return out


def load_results(s: Session) -> list[TeamResult]:
    rows = s.execute(
        select(
            m.Fixture.kickoff,
            m.Fixture.season,
            m.Fixture.home_id,
            m.Fixture.away_id,
            m.Fixture.home_goals,
            m.Fixture.away_goals,
        ).where(m.Fixture.home_goals.is_not(None), m.Fixture.away_goals.is_not(None))
    )
    return [TeamResult(*row) for row in rows]


def cases_at(
    games: dict[str, list[TeamGame]],
    positions: dict[str, int],
    current_team: dict[str, str | None],
    moment: datetime,
) -> list[Case]:
    """One case per player with a game at or after `moment`, built only from games before it."""
    out = []
    for pid, gl in games.items():
        if pid not in positions:
            continue
        coming = min((g for g in gl if g.kickoff >= moment), key=lambda g: g.kickoff, default=None)
        if coming is None:
            continue
        team = coming.team_id or current_team.get(pid)
        if team not in (coming.home_id, coming.away_id):
            team = None
        past = [g for g in gl if g.kickoff < moment]
        out.append(Case(pid, positions[pid], past, coming, team))
    return out


def forecast_points(
    cases: Iterable[Case], results: Iterable[TeamResult]
) -> dict[str, PointsForecast]:
    """Forecasts for all cases. Cases are grouped by the season of their coming game; only results
    and games before each group's earliest coming game count."""
    by_season: dict[str, list[Case]] = defaultdict(list)
    for c in cases:
        by_season[c.coming.season].append(c)
    results = list(results)
    out: dict[str, PointsForecast] = {}
    for season, group in by_season.items():
        moment = min(c.coming.kickoff for c in group)
        earlier = {r.season for r in results if r.season < season}
        earlier |= {g.season for c in group for g in c.past if g.season < season}
        previous = max(earlier, default=None)
        used = [r for r in results if r.kickoff < moment and r.season in (season, previous)]
        index: dict[str, int] = {}

        def team(team_id: str, index=index) -> int:
            return index.setdefault(team_id, len(index))

        past_results = [
            (team(r.home_id), team(r.away_id), r.home_goals, r.away_goals, r.season != season)
            for r in used
        ]
        players = []
        for c in group:
            history = [
                (g.points, g.minutes, 0 if g.season == season else 1 if g.season == previous else 2)
                for g in c.past
            ]
            if c.team_id is None:
                players.append((c.position, history, -1, -1, False))
            else:
                home = c.team_id == c.coming.home_id
                opponent = c.coming.away_id if home else c.coming.home_id
                players.append((c.position, history, team(c.team_id), team(opponent), home))
        values = core.kernel().points_forecasts(
            players=players,
            results=past_results,
            teams=len(index),
            win_points=WIN_POINTS,
            goal_points=GOAL_POINTS,
            clean_sheet=list(CLEAN_SHEET_POINTS),
            home_factor=HOME_FACTOR,
            previous_season_team=PREVIOUS_SEASON_TEAM,
            previous_season_player=PREVIOUS_SEASON_PLAYER,
            prior_team_games=PRIOR_TEAM_GAMES,
            prior_player_games=PRIOR_PLAYER_GAMES,
            recent_games=RECENT_GAMES,
        )
        for c, v in zip(group, values, strict=True):
            out[c.player_id] = PointsForecast(*v)
    return out
