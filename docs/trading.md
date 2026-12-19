# Trading plan (dry run)

`kb/trading/planner.py` decides which players to sell and to bid on. Nothing is sent to Kickbase; decisions are
appended to `trade_action` (never replaced) and scored later like the recommendations.

## The optimisation

A knapsack problem with side conditions. The candidates are pre-filtered (up to 12 sales and 8 bids) and every
combination is tried, so the result is exact. Score = loss avoided by sales + expected gain of bids
(x probability that the bid wins) + lineup points (only within 4 days of the matchday) - 100k per action - cost
of buying again if the squad drops below 11.

## Rules it follows

- **Lock = first kickoff of the next matchday** (the market response field `dt` matches it). Within one day of the
  lock: budget >= 0, at least 11 players, at least one goalkeeper.
- Further away: the budget may be negative as long as it can be repaired by selling surplus players, and not more
  than a third of the squad value.
- Budget assumes all bids win, squad size assumes none does.

## Assumptions that are not confirmed

- A negative budget at kickoff means no points (only a newspaper source, no official page found).
- There is no official maximum overdraft; 33 % of the squad value is our own cap.
- Maximum squad 16 (the league field `mppu`, meaning not verified).
- 10,000 money per expected point; 80 % chance that a bid with our buffer wins.

## Live trading

Not built. It would need: `DRY_RUN=false`, the global switch not paused, the user's own switch, and stored
credentials; then a tested `POST` with no blind retries. Request bodies from the community spec (unverified):
sell to Kickbase `POST .../market/{playerId}/sell` (no body), bid `POST .../market/{playerId}/offers`
`{"price": n}`, list for sale `POST .../market` `{"pi": id, "prc": n}`.
