# Point events (how points came about)

`GET /v4/competitions/{competitionId}/playercenter/{playerId}?dayNumber=<matchday>&leagueId=<league>` returns every
action of a player in a match (`events[]`: `eti` type, `p` points, `mt` minute); the sum equals the total `p`.
Names of the ~600 types: `GET /v4/live/eventtypes`. Older matchdays of the running season are available.

Loaded into `match_event` (one row per player and matchday) by the job `load_events` at 2:30, at most 200
requests per night, two seconds apart, newest matchdays first, only games the player played. Manual run:
`kb run load-events --limit 200`.

Result (2026-12-21): the events showed the scoring rules (game won +15, lost -15, team goal +5, goal conceded
-5, clean sheet by position). A forecast that splits each player's points into own actions, team results
and rare events was not better than the season average; knowing the opponent was. See
`docs/points-forecast.md`. The events are still loaded so that the test can be repeated with more data.
