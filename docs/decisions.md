# Decisions

| Topic | Status |
|---|---|
| C++ kernel + Python shell | decided |
| Database | PostgreSQL 17, its own container in the project compose (not another project's instance) |
| Focus | trading and lineup equally |
| Leagues | 1 league, season mode (women's Bundesliga) |
| Users | two people, each logs in with their own Kickbase account (checked against Kickbase, then our own session cookie); allowlist of Kickbase user ids; stored credentials only with consent, encrypted |
| Market value baseline | last day's change carried forward, damped 0.85/day (v2; better than the 3-day mean in a 365-day backtest); high direction hit rate is structural, see docs/baselines.md |
| Bids | start from the asking price plus a small buffer (~3 %); based on 20 observed winning prices, see docs/transfers.md |
| Lineup | suggestion only; Python (sorting per position), not an integer program or the C++ kernel; classic 7 formations as an assumption, see docs/lineup.md |
| Buying/selling | the engine should trade itself (phase 4; for every user who opted in, individually switchable; dry run as default, limits, kill switch) |
| Output | dashboard only, no Telegram/ntfy |
| History | no notable data yet; the API provides 92/365 days of market value history |
| Repo | public on GitHub; no infra details or secrets; written in English |
| Deployment | Ansible role in a private infra repo clones this repo and writes `.env` from an ansible-vault encrypted file |
| VM | Debian 13 cloud image + cloud-init, provider bpg/proxmox, already exists |
| Backups | none, by decision of the owner |
| Trading plan | dry run only; exact search over sale and buy combinations (knapsack); number of actions is whatever pays off (each at least 100k); debt allowed until the next matchday if repairable, budget >= 0 and 11 players at the lock; rebuying costs are charged when the squad falls below 11 |
| Automatic trading | owner decided for full automation with a per-user switch although the terms forbid it; risk accepted per user in the UI; without the switch only recommendations |
| Points forecast | season average x play share, shifted by the opponent (`points-fixture-v1`); beat the last-5 rule on all 9 tested matchdays; per-player point events added nothing, see docs/points-forecast.md |
| Kernel | the computations (baselines, lineup, trade search) exist only in C++ (owner's decision); tests run in Docker and CI. Measured on a large case: trade search 33 s in the former Python version, 1.7 s in C++ |
