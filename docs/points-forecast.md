# Points forecast: season average and opponent (`points-fixture-v1`)

Expected points of a player in the next game. Used by the lineup, and by the planner and the swaps in the
last 4 days before a matchday. Computed in the kernel (`kernel/src/points.cpp`), data shaped in
`kb/pipeline/points.py`. The old rule (`baseline-points-v1`, mean of the last 5 games) is still stored
every day so that both can be compared.

## The rule
`forecast = play share x (average + fixture)`

- **Average**: points per game played this season. Games of the season before count a quarter. The average
  is pulled towards the average of the position, as if the player had played 3 more games at that level.
- **Play share**: share of the last 5 team games the player played in (as in the old rule).
- **Fixture**: points more or less than usual because of the opponent, from the Kickbase scoring rules:
  - game won +15, lost -15: `15 x (P(win) - P(loss))`
  - team goal +5, goal conceded -5 while on the pitch: `5 x (expected goals for - against) x minutes / 90`
  - clean sheet (50 / 30 / 20 / 10 for goalkeeper / defender / midfielder / forward, by minutes played):
    value x (chance of a clean sheet in this fixture - chance in an average fixture) x minutes / 90
- Expected goals: league average x attack of the team x defence of the opponent, 10 % more at home and
  10 % less away. Attack and defence come from the results of this season and (weight 0.4) the one
  before, pulled towards the league average by 3 games. Win, loss and clean sheet chances follow from
  independent Poisson goals.
- If the player's team is not known for the coming game the fixture part is 0.
- Injured or suspended players count 0 where the forecast is used (lineup, planner), as before.

The scoring rules were read from the point events (`docs/match-events.md`). The other numbers (3 games,
0.4, 0.25, 10 %) were set before testing; changing them hardly changes the result.

## Test (prototype of 2026-12-21, season 2026/27)
Matchdays 5 to 13, each forecast only from what was known before the matchday; 947 player games,
actual = points scored, 0 if the player did not play.

| Rule | Mean absolute error | Rank correlation per matchday |
|---|---|---|
| last 5 games (old rule) | 39.6 | 0.46 |
| season average, no opponent | 38.1 | 0.48 |
| point events per player, no opponent | 38.0 | 0.49 |
| **season average + opponent (this rule)** | **36.0** | **0.53** |
| point events per player + opponent | 35.8 | 0.54 |

- Better than the old rule on all 9 matchdays.
- Lineup test (2000 random squads of 15 regular players per matchday, best eleven by each forecast): 707
  points with the old rule, 728 with this one (better on 8 of 9 matchdays), 800 with hindsight.
- The gain comes from the opponent. Splitting a player's points into own actions, team results and rare
  events added almost nothing on top, so the simpler rule was built.
- Start of a season (matchdays 1 to 4): counting last season's games a quarter ranks players better than
  the old rule (0.51 vs. 0.45).

The implementation in the kernel, run on the production data (`kb run evaluate`, 2026-12-21, matchdays 5 to
13, 1121 player games): mean absolute error 39.2 with the old rule, 35.4 with this one, better on all 9
matchdays. (More player games than in the prototype because more players are known by now.)

Limits: 9 matchdays of one season; random squads, not real ones; injuries of the past are not known and
were not part of the test.
