# Point events (how points came about)

`GET /v4/competitions/{competitionId}/playercenter/{playerId}?dayNumber=<matchday>&leagueId=<league>` returns every
action of a player in a match (`events[]`: `eti` type, `p` points, `mt` minute); the sum equals the total `p`.
Names of the ~600 types: `GET /v4/live/eventtypes`. Older matchdays of the running season are available.

Loaded into `match_event` (one row per player and matchday) by the job `load_events` at 2:30, at most 200
requests per night, two seconds apart, newest matchdays first, only games the player played. Manual run:
`kb run load-events --limit 200`.

Purpose: test a points forecast that separates what a player does regularly (minutes, passes, duels) from team
results (win, clean sheet) and rare events (goals). It replaces the current rule (mean of the last 5 games,
mean absolute error 41 points) only if it is better on games it has not seen.
