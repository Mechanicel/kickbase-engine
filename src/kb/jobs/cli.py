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


@run.command("test-bid")
def run_test_bid(player_id: str, price: int, yes: bool = False) -> None:
    """ONE real bid with the collector account. Needs --yes."""
    _real_test(yes, lambda c: c.place_bid(player_id, price), player_id)


@run.command("test-withdraw")
def run_test_withdraw(player_id: str, offer_id: str, yes: bool = False) -> None:
    """Withdraw one bid again. Needs --yes."""
    _real_test(yes, lambda c: c.withdraw_bid(player_id, offer_id), player_id)


@run.command("test-sell")
def run_test_sell(player_id: str, yes: bool = False) -> None:
    """ONE real sale to Kickbase with the collector account. Cannot be undone. Needs --yes."""
    _real_test(yes, lambda c: c.sell_to_kickbase(player_id), player_id)


def _real_test(yes: bool, action, player_id: str) -> None:
    if not yes:
        raise typer.BadParameter("this changes your Kickbase account; add --yes")
    s = load_settings()
    s.require_collector_credentials()
    with KickbaseClient(
        s.kickbase_email,
        s.kickbase_password.get_secret_value(),
        s.kickbase_league_id,
        min_interval=1.5,
    ) as client:
        client.login()
        typer.echo(f"response: {action(client)}")
        market = client.market()
        entry = [i for i in market.get("it", []) if str(i.get("i")) == player_id]
        typer.echo(f"market entry now: {entry}")


@app.command("verify")
def verify(kind: str, ok: bool = True) -> None:
    """Record that a real test of 'buy' or 'sell' worked (or --no-ok to lock it again)."""
    from kb.trading.switches import set_verified

    if kind not in ("buy", "sell", "lineup"):
        raise typer.BadParameter("kind must be buy, sell or lineup")
    with make_session_factory().begin() as s:
        set_verified(s, kind, ok)
    typer.echo(f"{kind}: {'verified' if ok else 'locked'}")


@run.command("load-events")
def run_load_events(limit: int = 200) -> None:
    """Load the point breakdown of games, at most `limit` requests."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from kb.pipeline.events import load_match_events

    s = load_settings()
    s.require_collector_credentials()
    factory = make_session_factory()
    with KickbaseClient(
        s.kickbase_email,
        s.kickbase_password.get_secret_value(),
        s.kickbase_league_id,
        min_interval=2.0,
        on_response=raw_hook(factory),
    ) as client:
        typer.echo(load_match_events(client, factory, limit=limit))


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

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from kb.pipeline import evaluate as ev
    from kb.pipeline.baselines import MV_DECAY, MV_WINDOW, momentum_forecast
    from kb.pipeline.forecast import live_quality
    from kb.pipeline.points import load_games, load_results
    from kb.storage import models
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
        players = list(s.scalars(select(models.Player)))
        versus = ev.backtest_points_fixture(
            load_games(s),
            load_results(s),
            {p.id: p.position for p in players},
            {p.id: p.team_id for p in players},
        )
        typer.echo(f"points, last-5 rule vs. fixture rule: {versus}")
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
