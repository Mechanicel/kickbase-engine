# Phase 2 baselines: what the data showed

Backtests run on the stored history (78 players, 365 days of market values, about 3,400 games). Nothing
is fitted; the rules are scored as they are. Reproduce with `kb run evaluate`.

## Market value

Backtest on one full year (78 players, 365 days of market values, Dec 2025 to Dec 2026). Days with a
value of 0 (a player who has not joined the game yet, mostly summer arrivals) are skipped.

- Market values move in long trends: the median same-direction streak is 8 days (13 in autumn).
  Only 4 to 5 % of days flip the sign in autumn, 8 to 10 % in spring, 5 to 6 % in summer.
- The size of daily changes is very different by phase: in June to August (transfer window,
  squad changes) values are about three times as unsettled as during the season.
- Consequence: "the trend continues" is right about 93 % of the time **largely by construction**. A high
  direction hit rate proves little. The useful skill is catching trend changes, which is phase 3.
- Numbers taken from the first 92 days alone (autumn) were too optimistic.

Mean absolute error of the predicted relative change, in the season (Sep to May) / off-season (Jun to Aug):

| Rule | next day | 3 days |
|---|---|---|
| no change | 1.67 % / 2.83 % | 4.99 % / 8.44 % |
| mean of last 3 days (playbook) | 0.81 % / 2.16 % | 2.95 % / 7.35 % |
| last day, constant | 0.56 % / 1.81 % | 2.42 % / 6.44 % |
| **last day, damped 0.85 per day (used, v2)** | **0.56 % / 1.81 %** | **2.33 % / 6.08 %** |

Direction right (season): 93 % for 1 day, 89 % for 3 days. The ranking of the rules is the same in both
phases. Damping factors 0.85, 0.90 and 0.95 differ only slightly; 0.85 was best on the 3-day horizon.
Limits: a single year; a trend reversal is not predicted by this rule.

## Points

Since 2026-12-21 the lineup and the planner use the forecast in `docs/points-forecast.md`. The rule below is
still computed and stored for comparison.

Forecast for the next game = mean points of the games played among the last 5, times the share of those 5
team games the player played in.

| Rule | Mean absolute error (points) |
|---|---|
| **last 5 games x play share (used)** | **41.4** |
| career mean | 45.1 |
| points of the last game | 48.1 |

## Recommendations

For each app user: buy fit players on the market whose 3-day forecast is at least +2 % (and positive for
tomorrow), that the budget can pay (asking price), ranked by expected gain in money; sell squad players
forecast to fall at least 2 %. Suggestions only. Bid sizing and automatic trading are phase 4.
