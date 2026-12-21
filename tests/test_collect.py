"""Market run against a stubbed Kickbase client and a real (throwaway) Postgres database."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker

from kb.pipeline.collect import collect_market, players_without_values
from kb.pipeline.forecast import predict
from kb.storage import models

ADMIN_URL = os.environ.get("KB_TEST_PG_ADMIN_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="KB_TEST_PG_ADMIN_URL not set")

ME = "4747774"
TODAY = datetime.now(UTC).date()
YESTERDAY = TODAY - timedelta(days=1)
EPOCH = date(1970, 1, 1)


@pytest.fixture
def factory():
    name = f"kbtest_{uuid.uuid4().hex[:8]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    eng = create_engine(create_engine(ADMIN_URL).url.set(database=name))
    models.Base.metadata.create_all(eng)
    yield sessionmaker(eng, expire_on_commit=False)
    eng.dispose()
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))


def item(pid, expires=3600):
    return {
        "i": pid,
        "fn": "F",
        "n": f"P{pid}",
        "tid": "9",
        "pos": 3,
        "st": 0,
        "mv": 1_000_000,
        "mvt": 1,
        "tfhmvt": 10_000,
        "prc": 1_000_000,
        "exs": expires,
    }


class StubClient:
    """Answers like the Kickbase client and counts the requests per player."""

    user_name = "mechanicel"

    def __init__(self, market_ids, lagging=()):
        self.market_ids = market_ids
        self.lagging = set(lagging)  # players whose history ends a day early
        self.loaded: list[str] = []

    def me_user_id(self):
        return ME

    def market(self):
        return {
            "it": [item(p, 100 * (n + 1)) for n, p in enumerate(self.market_ids)],
            "mvud": "2099-01-01T21:00:00Z",
            "day": 13,
            "sn": "2026/2027",
        }

    def budget(self):
        return {"b": 5_000_000}

    def squad(self, manager_id):
        return {"u": manager_id, "unm": "mechanicel", "it": []}

    def activities(self, start=0):
        return {"af": []}

    def market_value_history(self, pid, days=92):
        self.loaded.append(pid)
        first = (YESTERDAY - EPOCH).days - 4 - (pid in self.lagging)
        values = [{"dt": first + n, "mv": 1_000_000 + 10_000 * n} for n in range(5)]
        return {"it": values, "lmv": 1, "hmv": 2}

    def performance(self, pid):
        return {"it": []}

    def player(self, pid):
        return {"i": pid, "tid": "9", "tn": "Team", "st": 0}


def known_player(s, pid, last_day):
    s.add(models.Player(id=pid, first_name="", last_name=pid, team_id="9", position=3, status=0))
    s.flush()
    for n in range(3):
        day = last_day - timedelta(days=n)
        s.add(models.MarketValueDaily(player_id=pid, day=day, market_value=10, change_day=0))


def test_only_players_new_since_the_last_full_run_are_loaded(factory):
    with factory.begin() as s:
        known_player(s, "1", YESTERDAY)
        known_player(s, "2", YESTERDAY - timedelta(days=5))  # was on the market a week ago
    with factory() as s:
        assert players_without_values(s, {"1", "2", "3"}, TODAY) == ["2", "3"]
        assert players_without_values(s, set(), TODAY) == []
    client = StubClient(["1", "2", "3"])
    got = collect_market(client, factory)
    assert got["new_players"] == 2
    assert client.loaded == ["2", "3"]
    with factory() as s:
        assert players_without_values(s, {"1", "2", "3"}, TODAY) == []
    client = StubClient(["1", "2", "3"])
    assert collect_market(client, factory)["new_players"] == 0  # nothing is loaded twice
    assert client.loaded == []


def test_a_history_that_ends_a_day_early_is_loaded_once_a_day(factory):
    with factory.begin() as s:
        known_player(s, "1", YESTERDAY)
    client = StubClient(["1", "4"], lagging=["4"])
    assert collect_market(client, factory)["new_players"] == 1
    assert collect_market(client, factory)["new_players"] == 0
    assert client.loaded == ["4"]
    with factory() as s:  # tomorrow it is tried again
        assert players_without_values(s, {"1", "4"}, TODAY + timedelta(days=1)) == ["4"]


def test_at_most_fifteen_new_players_per_run_and_ending_offers_first(factory):
    ids = [str(100 + n) for n in range(20)]
    with factory.begin() as s:
        known_player(s, "1", YESTERDAY)
    client = StubClient(list(reversed(ids)))  # the last ids end first
    assert collect_market(client, factory)["new_players"] == 15
    assert client.loaded == list(reversed(ids))[:15]


def test_new_players_get_a_forecast_without_touching_the_others(factory):
    with factory.begin() as s:
        known_player(s, "1", YESTERDAY)
    with factory.begin() as s:
        assert predict(s) > 0
    with factory() as s:
        before = s.scalar(select(func.count()).select_from(models.Prediction))
    collect_market(StubClient(["1", "3"]), factory)
    with factory.begin() as s:
        assert predict(s, only_missing=True) == 2  # 1 and 3 days, for the new player only
    with factory() as s:
        rows = s.execute(select(models.Prediction.player_id, models.Prediction.value)).all()
        assert len(rows) == before + 2
        assert all(v > 0 for pid, v in rows if pid == "3")  # the value was rising
    with factory.begin() as s:
        assert predict(s, only_missing=True) == 0
