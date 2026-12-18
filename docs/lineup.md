# Lineup optimizer

For every app user the daily forecast job (`recommend`) stores one `lineup` recommendation: the formation
and the eleven players with the most expected points, next to the lineup the manager has set now.

## Rules used

- Slots 0 to 10: goalkeeper first (slot 0), then defenders, midfielders, forwards. Verified on the lineups
  of all five managers of the league.
- Allowed formations: 3-4-3, 3-5-2, 4-3-3, 4-4-2, 4-5-1, 5-3-2, 5-4-1. Kickbase does not document them. 4-4-2,
  3-5-2 and 5-4-1 were seen in this league; the other four are the classic Kickbase list (assumption,
  configurable in `FORMATIONS`).
- Expected points of a player = the points baseline (mean of the last 5 games played x share of games played).
  Injured players (status other than 0) and players without a game count as 0. Points can be negative.
- Because points add up and positions are filled independently, the best lineup per formation is the top
  players per position; the best formation is the one with the highest sum. Plain sorting is enough
  (no integer programming, no C++ kernel needed for squads of 14 players).
- A formation that the squad can fill completely always wins over one with empty slots; a player with
  negative expected points is then still fielded. Only if the squad is too small (some managers have 9 to
  10 players), slots stay empty.
- Ties are decided in favour of the players and formation already set, so the suggestion does not flip for nothing.

## Not done

- The lineup is only suggested. Setting it (`POST .../lineup`) is not implemented and is part of the
  later, opt-in automatic trading/lineup phase.
- The lock time of the lineup is not used yet (it is in the `lineup/overview` response of the user's own token).
- Captain, bench order and the start probability are not considered.
