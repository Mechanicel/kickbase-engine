# Lineup optimizer

For every app user the daily forecast job (`recommend`) stores one `lineup` recommendation: the formation
and the eleven players with the most expected points, next to the lineup the manager has set now.

## Rules used

- Slots 0 to 10: goalkeeper first (slot 0), then defenders, midfielders, forwards. Verified on the lineups
  of all five managers of the league.
- Allowed formations: 3-4-3, 3-5-2, 4-3-3, 4-4-2, 4-5-1, 5-3-2, 5-4-1. Kickbase does not document them. 4-4-2,
  3-5-2 and 5-4-1 were seen in this league; the other four are the classic Kickbase list (assumption,
  configurable in `FORMATIONS`).
- Expected points of a player = the points forecast (season average x share of games played, shifted by the
  opponent; `docs/points-forecast.md`).
  Injured players (status other than 0) and players without a game count as 0. Points can be negative.
- Because points add up and positions are filled independently, the best lineup per formation is the top
  players per position; the best formation is the one with the highest sum. Plain sorting is enough
  (no integer programming). The computation runs in the C++ kernel.
- A formation that the squad can fill completely always wins over one with empty slots; a player with
  negative expected points is then still fielded. Only if the squad is too small (some managers have 9 to
  10 players), slots stay empty.
- Ties are decided in favour of the players and formation already set, so the suggestion does not flip for nothing.

## Setting the lineup automatically

`kb/trading/lineup_exec.py`, checked every 5 minutes: between 30 and 3 minutes before the first kickoff of a
matchday, the squad is read fresh (injuries) and the suggested lineup is sent with
`POST .../lineup {"type": "5-4-1", "players": [ids ordered GK, DEF, MID, FWD]}` (tested on 20 Dec 2026 with an
unchanged lineup: accepted, nothing changed). Needs `DRY_RUN=false`, trading not paused, the user's lineup switch
(risk accepted), credentials and `kb verify lineup`. At most one attempt per user and matchday, logged in
`trade_action` (kind `lineup`). Only complete lineups of eleven are sent; the format for empty slots is unknown.

## Not done

- Captain, bench order and the start probability are not considered.
- Lineups of squads that cannot fill eleven slots are left untouched.
