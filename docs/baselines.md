# Phase 2 baselines: what the data showed

Backtests run on the stored history (78 players, 92 days of market values, about 3,400 games). Nothing
is fitted; the rules are scored as they are. Reproduce with `kb run evaluate`.

## Market value

- Market values move in long trends: the median same-direction streak is 13 days, only 4.3 % of days
  flip the sign. The lag-1 autocorrelation of daily changes is 0.95.
- The size of the daily change grows during a streak (about 0.4 % on day 1, about 2.4 % on day 6) and fades afterwards.
- Consequence: "the trend continues" is right about 96 % of the time **by construction**. A high direction
  hit rate therefore proves little. The useful skill is catching trend changes, which is phase 3.

| Rule | Next day: error | 3 days: error |
|---|---|---|
| no change | 1.78 % | 5.30 % |
| mean of last 3 days (playbook) | 0.66 % | 2.49 % |
| **last day, damped by 0.95 per day (used)** | **0.45 %** | **1.91 %** |

Mean absolute error of the predicted relative change. Direction right: 95.7 % (1 day), 93.3 % (3 days).
The variants were compared on the same 92 days, so a small selection effect is possible.
Limits: one season slice (autumn); a trend reversal is not predicted by this rule.

## Points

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
