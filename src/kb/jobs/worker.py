"""Scheduler: runs the jobs at fixed times (Europe/Berlin)."""

from __future__ import annotations

import logging
import threading
import time

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from kb.collectors.kickbase_client import KickbaseClient
from kb.collectors.models import Market
from kb.pipeline.budgets import refresh_user_budgets
from kb.pipeline.collect import collect_daily, collect_market, collect_matchday, values_updated
from kb.pipeline.events import load_match_events
from kb.pipeline.forecast import predict, recommend, run_forecasts
from kb.settings import load_settings
from kb.storage.db import make_session_factory
from kb.storage.raw import raw_hook
from kb.trading import late_bids
from kb.trading.dryrun import run_dry_run
from kb.trading.executor import execute_all
from kb.trading.lineup_exec import run_lineups

log = logging.getLogger(__name__)
TZ = "Europe/Berlin"
# a planning run rewrites the plan: it must not overlap with a late bid being placed
_trading = threading.Lock()
_late_factory = None  # one connection pool for the job that runs every few seconds


def _client(factory):
    s = load_settings()
    s.require_collector_credentials()
    return KickbaseClient(
        s.kickbase_email,
        s.kickbase_password.get_secret_value(),
        s.kickbase_league_id,
        min_interval=1.5,
        on_response=raw_hook(factory),
    )


def job_collect_daily(wait_minutes: int = 10, max_tries: int = 6) -> None:
    """22:30: waits until the market value update is done, then runs the full collection."""
    factory = make_session_factory()
    with _client(factory) as client:
        for attempt in range(1, max_tries + 1):
            if values_updated(Market.model_validate(client.market())):
                log.info(
                    "Market values updated, starting collect_daily: %s",
                    collect_daily(client, factory),
                )
                _forecast(factory)
                return
            log.warning("Update not done yet (attempt %d/%d)", attempt, max_tries)
            time.sleep(wait_minutes * 60)
        log.error("Market value update not detected, running collect_daily anyway")
        collect_daily(client, factory)
        _forecast(factory)


def _forecast(factory) -> None:
    """Forecasts must never make the collection job fail: log and carry on."""
    try:
        log.info("user budgets: %s", refresh_user_budgets(factory, load_settings()))
    except Exception:
        log.exception("budget refresh failed")
    try:
        log.info("forecast: %s", run_forecasts(factory))
        _execute(factory)
    except Exception:
        log.exception("forecast failed")


def _execute(factory) -> None:
    """Send planned trades (only for users whose switches allow it)."""
    try:
        with _trading:
            with factory.begin() as s:  # fresh plan right before sending
                run_dry_run(s)
            if result := execute_all(factory, load_settings()):
                log.info("executed: %s", result)
    except Exception:
        log.exception("execution failed")


def job_late_bids() -> None:
    """Every few seconds, database only unless the offer of a planned bid is about to end."""
    global _late_factory
    if _late_factory is None:
        _late_factory = make_session_factory()
    with _trading:
        if result := late_bids.run_late_bids(_late_factory, load_settings()):
            log.info("late bids: %s", result)


def job_collect_market() -> None:
    factory = make_session_factory()
    with _client(factory) as client:
        log.info("collect_market: %s", collect_market(client, factory))
    try:  # the market changed: refresh the recommendations (database only)
        with factory.begin() as s:
            if added := predict(s, only_missing=True):
                log.info("forecasts for new players: %d", added)
        with factory.begin() as s:
            log.info("recommend: %s", recommend(s))
        with factory.begin() as s:
            log.info("plan: %s", run_dry_run(s))
        _execute(factory)
    except Exception:
        log.exception("recommend failed")


def job_collect_matchday() -> None:
    factory = make_session_factory()
    with _client(factory) as client:
        log.info("collect_matchday: %s", collect_matchday(client, factory))


def job_lineups() -> None:
    """Cheap unless a matchday is about to start."""
    factory = make_session_factory()
    if result := run_lineups(factory, load_settings()):
        log.info("lineups: %s", result)


def job_load_events() -> None:
    """At night, politely: how the players' points came about (limited per run)."""
    factory = make_session_factory()
    with _client(factory) as client:
        log.info("match events: %s", load_match_events(client, factory))


def build_scheduler() -> BlockingScheduler:
    sched = BlockingScheduler(timezone=TZ)
    common = {"max_instances": 1, "coalesce": True, "misfire_grace_time": 3600}
    sched.add_job(
        job_collect_daily,
        CronTrigger(hour=22, minute=30, timezone=TZ),
        id="collect_daily",
        **common,
    )
    sched.add_job(
        job_collect_market,
        CronTrigger(hour="8,13,18", minute=5, timezone=TZ),
        id="collect_market",
        **common,
    )
    sched.add_job(
        job_collect_matchday,
        CronTrigger(hour="7", minute=0, timezone=TZ),
        id="collect_matchday",
        **common,
    )
    sched.add_job(job_lineups, CronTrigger(minute="*/5", timezone=TZ), id="lineups", **common)
    sched.add_job(
        job_load_events, CronTrigger(hour=2, minute=30, timezone=TZ), id="load_events", **common
    )
    sched.add_job(
        job_late_bids,
        IntervalTrigger(seconds=int(late_bids.EVERY.total_seconds()), timezone=TZ),
        id="late_bids",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=10,  # a late look is useless, the next one comes in seconds
    )
    return sched


class _QuietLateBids(logging.Filter):
    """The scheduler logs every run of a job: noise for the one that runs every few seconds."""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= logging.ERROR or "job_late_bids" not in record.getMessage()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for name in ("apscheduler.executors.default", "apscheduler.scheduler"):
        logging.getLogger(name).addFilter(_QuietLateBids())
    sched = build_scheduler()
    for job in sched.get_jobs():
        log.info("Scheduled: %s", job.id)
    sched.start()
