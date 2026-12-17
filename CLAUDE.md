# kickbase-engine

Data pipeline + forecasting engine for Kickbase (season mode, 1 league, own account only). This repo is public.
Daily after the market value update (~22:00): fetch data → store → forecasts → recommendations.
Goal: the engine will eventually buy and sell on its own (phase 4). Until then it only recommends. Auto-trading only with dry-run as the default, limits (budget, max per day/bid) and a kill switch.

Architecture source of truth: the design playbook "Kickbase-Engine: Architektur-Entwurf" (kept outside the repo).
Progress: `CHECKLIST.md`. Decisions: `docs/decisions.md`.

## Architecture in one sentence
C++20 kernel `kbcore` (computes only, no I/O) + Python 3.12 shell (API client, Postgres 17, training, scheduler, FastAPI) connected via pybind11; runs as Docker Compose (db, worker, api) in a Proxmox VM.

## Layout
- `kernel/` C++ kernel (include/kb, src, bindings, tests, bench, CMake, vcpkg)
- `src/kb/collectors/` Kickbase client (pydantic) and future sources; the **only** place with Kickbase API knowledge
- `src/kb/storage/` SQLAlchemy models, Alembic (`migrations/`)
- `src/kb/training/` training, export for the kernel
- `src/kb/pipeline/` load data → kernel → store results
- `src/kb/api/` FastAPI · `src/kb/jobs/` scheduler + CLI `kb run <job>` · `src/kb/trading/` buy/sell (phase 4)
- `tests/` pytest · `notebooks/` analyses · `docs/` notes · `infra/` deploy notes · `dashboard/` phase 5

## Rules
1. The kernel stays pure: no network, no DB, no files. I/O belongs in the Python shell.
2. Kickbase API (unofficial, v4, docs: github.com/kevinskyba/kickbase-api-doc): poll politely, pauses between calls, cache, one main run per day. No bulk requests.
3. Real actions (bid/sell) only via `src/kb/trading/`, default `DRY_RUN=true`, every action is logged.
4. Store every API response unchanged as JSONB in `raw_response` first, parse afterwards.
5. Always persist `prediction` and `recommendation` (for later evaluation).
6. Every ML model must beat its rule-based baseline, otherwise the rule stays. Time-based splits, no random split.
7. Secrets only in `.env` (never commit, never print). Keep `.env.example` up to date.
8. Python: `uv`, ruff, pytest, pydantic v2. C++: CMake + vcpkg, GoogleTest/Catch2, ASan/UBSan in CI.
9. Fill placeholder files (marked "SCAFFOLD") only in their phase. Do not jump ahead.
10. Small commits, English messages, push only after approval.
11. Everything in this repo is written in English (docs, comments, commit messages).

## Infrastructure
Homelab details (hosts, IPs, Terraform access) live in `CLAUDE.local.md` (gitignored, **never commit**). This repo is public: no IPs, hostnames, tokens, credentials, or screenshots containing account data.
Deployment is done by an Ansible role in a separate private infra repo, which clones this repo and writes `.env` from an ansible-vault encrypted file.

## Open questions
See the "Open questions" section in `CHECKLIST.md`. Do not guess: ask the owner when needed.
