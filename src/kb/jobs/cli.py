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
