# Checklist (from the playbook)

Legend: `[x]` done · `[~]` partly done · `[ ]` open. Order = priority. Phase 1 first: every day without collecting is missing as training data later.

## Phase 0: Preparation
- [x] Kickbase terms read: software playing in place of the player is forbidden; the owner accepts the risk for their account
- [x] Read the playbook, created folder structure and scaffold
- [x] Inspected the Terraform repo: provider `bpg/proxmox`, VM `kickbase` exists (details in `CLAUDE.local.md`)
- [x] Answer the open questions below
- [x] Public GitHub repo created; checked that nothing private is inside
- [x] Fetch the OpenAPI file from kevinskyba/kickbase-api-doc, confirm the endpoints needed

## Phase 1: Collect data (1 to 2 weekends)
**Client**
- [x] `collectors/kickbase_client`: login (`POST /v4/user/login`, token `tkn`), httpx, retries, timeouts, pauses
- [~] pydantic v2 models (market, budget, history, performance, ranking, squad done; league table, player details open)
- [x] Load the market value history per player once (the API provides 92/365 days)

**Storage**
- [x] Postgres 17, SQLAlchemy + Alembic (migrations 0001, 0002)
- [x] `raw_response` (JSONB, timestamp)
- [x] core: `player`, `market_value_daily`, `match_performance`, `fixture`, `market_listing`, `my_budget`, `manager`, `squad_snapshot` (squads of all managers)
- [x] derived (tables created, empty): `features_daily`, `prediction`, `recommendation`

**Jobs**
- [x] CLI `kb run collect`, `kb worker` (APScheduler)
- [x] `collect_daily` 22:30 Europe/Berlin (checks whether values were updated, otherwise retries)
- [x] `collect_market` 3 times a day; players new on the market are loaded and forecast right away
- [x] `collect_matchday` daily 07:00, runs only if a game kicked off 3 to 36 h ago

**Kernel scaffold**
- [x] CMake, pybind11 module, `scikit-build-core` (vcpkg for Eigen/LightGBM/OR-Tools follows when those are needed)
- [x] A dummy call Python → C++ works (`kb.core.kernel_version()`), built into the Docker image
- [x] Catch2 (instead of GoogleTest) + `kbcore-bench` skeleton, tests run with ASan/UBSan

**Deployment**
- [x] `Dockerfile`: multi-stage (builds the kernel, runtime image without compiler)
- [x] `docker-compose.yml`: Postgres 17 service `db`
- [x] `docker-compose.yml`: worker and api (`/health` only)
- [x] Ansible role `kickbase_app` (private infra repo): clone, `.env` from vault file, `docker compose up -d --build`; applied, db + worker run on the VM
- [x] Reverse proxy entry `kickbase.<home domain>` (home network only, wildcard certificate) -> api port 8000
- [x] Ansible re-run: db, worker and api run on the VM; `/health` answers through the reverse proxy
- [x] VM checked (19 Dec): 2 vCPU, 3.1 GB of 3.8 GB available, 24 GB of 30 GB disk free; Docker build cache grows (about 1 GB, can be pruned)
- [x] Backups: intentionally none (owner's decision; the data can be re-fetched, only the daily history since the start is lost)
- [x] CI on GitHub Actions (ruff, pytest, kernel with ASan/UBSan): green
- [x] First full collection ran on the VM (5 managers, 78 players)
- [x] **First scheduled daily run in production** (18 Dec 22:30: waited for the value update, finished 22:36)

## Web UI and login (decided: two users, Kickbase login)
- [x] Login with the Kickbase account (one Kickbase call per login, signed session cookie, throttling, allowlist)
- [x] Per-user budget, `app_user` table (consent flag, encrypted credentials, per-user auto-trade switch), migration 0003
- [x] Read-only API: my squad, market, league, market value history; all behind the session
- [x] React dashboard served by the API (login, squad, market, league, player chart)
- [x] Login settings added to the vault `.env`, Ansible re-run
- [x] Second user configured and logged in
- [x] First real login of both users
- [x] Team names instead of team ids in the UI (from the player details endpoint)

## Phase 2: Baselines
- [x] Market value: momentum; the backtest preferred the last day (damped) over the 3-day mean, see `docs/baselines.md`
- [x] Points: mean of the last 5 played games × share of games played (beats last game and career mean)
- [x] `build_features`, `predict`, `recommend` (run after `collect_daily`; `recommend` also after every market collection; `kb run forecast`)
- [x] First buy/sell list per user (API + "Recommendations" tab; forecast column in squad and market)
- [x] Evaluation: `kb run evaluate` (backtest) and live check of stored forecasts (`/api/model-quality`)
- [x] Longer history: 365 days of market values loaded (`kb run backfill`), baseline re-checked on a full year (v2)
- [x] Daily player details collected: status list, start probability, team names (`player_daily`, `team`)
- [x] History backfill run on the VM
- [ ] Re-check the baselines after a few weeks of live forecasts (the live quality numbers fill up day by day)

## Phase 3: Models
- [ ] LightGBM market value (features: 1/3/7-day change, points, start rate, status, days to next game, level, position, club)
- [~] Point events per match: loaded nightly (`docs/match-events.md`)
- [x] Test a split-based points forecast against the current rule: no gain from the split, clear gain from the opponent
- [x] Points forecast from season average and opponent, in the kernel (`docs/points-forecast.md`)
- [ ] LightGBM points (opponent strength, home/away)
- [ ] Time-based validation
- [ ] Adopt a model only if it beats the baseline (`retrain` weekly on Monday)
- [ ] Inference in the kernel (LightGBM C API)

## Phase 4: Decisions
- [x] League transfer history collected (`league_event`, `league_transfer`, `kb run backfill-events`), premiums analysed, see `docs/transfers.md`
- [x] Feed backfill run on the VM
- [x] Transfer valuation: expected gain, bid suggestion (asking price + buffer, capped by gain and shared budget), ranking
- [x] Sell logic: budget and squad rules at the matchday lock, debt allowed before if repairable (`docs/trading.md`)
- [x] Dry run: exact trade planner, append-only action log, switches (own switch, stop-all, DRY_RUN), daily budget refresh for stored logins
- [ ] Read the dry-run results after 2 to 4 weeks, decide about live trading (terms of service, both users)
- [x] Live execution built, off by default (switch with risk consent, DRY_RUN, stop-all, verified kinds)
- [x] Test bid and withdrawal (19 Dec), buying verified: automatic bidding is live for the owner
- [x] Owner set `DRY_RUN=false` in the vault `.env`
- [x] Test sale (20 Dec) works
- [ ] `kb verify sell` after the fieldable-players fix is deployed
- [x] Late bidding built: planned bids are sent 2 to 5 minutes before the offer ends, not in the planning run (`trading/late_bids.py`, reasons in `docs/trading.md`)
- [ ] After two weeks of late bidding: share of bids won, and whether offers of others are ever seen before our bid (`details.late.offers`)
- [x] Full squad in the free phase: the weakest riser makes room for a clearly stronger one, the best eleven must not get weaker, the sale goes out 10 to 5 minutes before the end of the offer (`docs/trading.md`)
- [x] Late bids: offers that end close together keep their places, a later sale may pay for an earlier bid in the free phase, planning and claiming lock each other out; the bid buffer ignores purchases of the engine's own users
- [x] Swaps for points in a full squad: a bench player that is not in the best eleven makes room and is sold shortly before the bid (`trading/upgrades.py`)
- [x] Feed entries keep one key although images and the value of the day change; duplicates removed (migration 0012)
- [ ] Use the own open offers shown by the market (`uop`, `ofs`) instead of relying on our log only
- [ ] Check the apparent caps of the daily value change (-300k / -500k steps) as a model feature
- [x] Lineup optimizer (formation + eleven, suggestion only; plain sorting is enough, see `docs/lineup.md`), shown in the Recommendations tab
- [ ] Use the lineup lock time and the start probability in the lineup suggestion
- [ ] Monte Carlo simulation of matchdays
- [x] Automatic lineup about 30 min before a matchday (own switch, one attempt, format tested with an unchanged lineup)
- [x] `kb verify lineup` on the VM
- [ ] First real automatic lineup on 15 Jan (check in the app)
- [x] Review: outcome of every buy/sell suggestion after 1 and 3 days, bid compared with the next purchase, "Track record" in the UI (`/api/performance`)

## Phase 5: Dashboard and extra sources
- [x] React + TypeScript dashboard (done early, see "Web UI and login"); recommendations will appear there
- [x] Wealth per day (budget + squad value) with chart and table, to judge whether trading pays off
- [ ] Extra sources: line-ups/injuries (Ligainsider, kicker), fixtures, betting odds, each with its own collector

## Open questions (from the playbook)
- [x] 1. Trading and lineup equally
- [x] 2. 1 league, season mode
- [x] 3. The engine should buy and sell itself (phase 4, dry run/limits/kill switch)
- [x] 4. PostgreSQL 17 as its own container in the project compose
- [x] 5. `bpg/proxmox`; VM 111 uses a Debian 13 cloud image with cloud-init, Docker via Ansible
- [x] 6. Dashboard only (so the dashboard moves forward)
- [x] 7. No notable data yet
- [x] 8. Public GitHub repo (do not commit secrets/IPs)

## Assumptions to confirm
- [x] Season mode, 1 league
- [x] Two users, each with their own Kickbase account
- [ ] One main run per day; the player count (women's Bundesliga, far fewer than 500) fits easily in one process
