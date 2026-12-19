"""CLI: `kb run collect` (weitere Jobs folgen)."""

from __future__ import annotations

import logging

import typer

from kb.collectors.kickbase_client import KickbaseClient
from kb.pipeline.collect import collect_daily
from kb.settings import load_settings
from kb.storage.db import make_session_factory
from kb.storage.raw import raw_hook

app = typer.Typer(no_args_is_help=True)
run = typer.Typer(no_args_is_help=True)
app.add_typer(run, name="run")


@run.command("collect")
def run_collect() -> None:
    """Daily collection: market, budget, history."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    s = load_settings()
    s.require_collector_credentials()
    factory = make_session_factory()
    with KickbaseClient(
        s.kickbase_email,
        s.kickbase_password.get_secret_value(),
        s.kickbase_league_id,
        min_interval=1.5,
        on_response=raw_hook(factory),
    ) as client:
        typer.echo(collect_daily(client, factory))


@run.command("backfill")
def run_backfill(days: int = 365) -> None:
    """One-off: load a longer market value history (92 or 365 days) for all known players."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from kb.pipeline.collect import backfill_history

    s = load_settings()
    s.require_collector_credentials()
    factory = make_session_factory()
    with KickbaseClient(
        s.kickbase_email,
        s.kickbase_password.get_secret_value(),
        s.kickbase_league_id,
        min_interval=1.5,
        on_response=raw_hook(factory),
    ) as client:
        typer.echo(backfill_history(client, factory, days=days))


@run.command("backfill-events")
def run_backfill_events(max_pages: int = 200) -> None:
    """One-off: read the whole league activity feed (25 entries per page) back in time."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from kb.pipeline.collect import collect_activities

    s = load_settings()
    s.require_collector_credentials()
    factory = make_session_factory()
    with KickbaseClient(
        s.kickbase_email,
        s.kickbase_password.get_secret_value(),
        s.kickbase_league_id,
        min_interval=1.5,
        on_response=raw_hook(factory),
    ) as client:
        typer.echo(collect_activities(client, factory, max_pages=max_pages, stop_when_known=False))


@run.command("forecast")
def run_forecast() -> None:
    """Build features, write forecasts and recommendations from the data already stored."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from kb.pipeline.forecast import run_forecasts

    typer.echo(run_forecasts(make_session_factory()))


@run.command("evaluate")
def run_evaluate() -> None:
    """Backtest the baselines on the stored history and check the live forecasts."""
    from datetime import UTC, datetime

    from sqlalchemy.orm import Session

    from kb.pipeline import evaluate as ev
    from kb.pipeline.baselines import MV_DECAY, MV_WINDOW, momentum_forecast
    from kb.pipeline.forecast import live_quality
    from kb.storage.db import make_engine

    with Session(make_engine()) as s:
        series, games = ev.market_value_series(s), ev.points_games(s)
        for h in (1, 3):
            r = ev.backtest_market_value(
                series,
                lambda rets, hh: momentum_forecast(
                    rets, horizon=hh, window=MV_WINDOW, decay=MV_DECAY
                ),
                h,
            )
            typer.echo(f"market value, {h} day(s): {r}")
        typer.echo(f"points next game: {ev.backtest_points(games, now=datetime.now(UTC))}")
        typer.echo(f"live: {live_quality(s)}")
        typer.echo(f"bid premiums: {ev.bid_premiums(s)}")
        typer.echo(f"market by price class: {ev.market_study(s, now=datetime.now(UTC))}")


@app.command()
def worker() -> None:
    """Scheduler starten (blockiert)."""
    from kb.jobs.worker import main

    main()


@app.command()
def api(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Start the HTTP API (health check)."""
    import uvicorn

    uvicorn.run("kb.api.app:app", host=host, port=port, proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    app()
