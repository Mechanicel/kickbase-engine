"""Feed entries keep one key although Kickbase changes some of their fields, and migration 0012
gives the entries stored before the same key and removes their later copies."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from kb.collectors.models import ActivityFeed
from kb.storage import models, repo

ADMIN_URL = os.environ.get("KB_TEST_PG_ADMIN_URL")
needs_db = pytest.mark.skipif(not ADMIN_URL, reason="KB_TEST_PG_ADMIN_URL not set")

AT = datetime(2026, 12, 25, 18, 9, 29, tzinfo=UTC)
LISTED_AT = datetime(2026, 12, 31, 15, 33, 23, tzinfo=UTC)
BUY = {
    "t": 1,
    "pi": "11561",
    "pn": "Grimm",
    "byr": "marmitta",
    "pim": "content/file/old.png",
    "tid": "84",
    "tim": "content/file/team.svg",
    "trp": 21_900_900,
}
LISTED = {
    "fn": "Larissa",
    "ln": "Haidner",
    "mv": 1_951_929,
    "pi": "11542",
    "pim": "content/file/player.png",
    "tid": "184",
    "tim": "content/file/team.svg",
    "iposl": False,
}


def migration():
    path = Path(repo.__file__).parent / "migrations" / "versions" / "0012_stable_event_key.py"
    spec = importlib.util.spec_from_file_location("migration_0012", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def old_key(at: datetime, type_: int, data: dict) -> str:
    """The key as it was before: over all of the data."""
    raw = json.dumps([at.isoformat(), type_, data], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode()).hexdigest()


def feed(buy: dict, listed: dict) -> ActivityFeed:
    return ActivityFeed.model_validate(
        {
            "af": [
                {"dt": AT.isoformat(), "t": 15, "data": buy},
                {"dt": LISTED_AT.isoformat(), "t": 3, "data": listed},
            ]
        }
    )


def test_key_ignores_image_names_and_the_value_of_the_day():
    renamed = {**BUY, "pim": "content/file/new.png"}
    assert repo.event_hash(AT, 15, renamed) == repo.event_hash(AT, 15, BUY)
    next_day = {**LISTED, "mv": 1_914_429, "tim": "content/file/other.svg"}
    assert repo.event_hash(LISTED_AT, 3, next_day) == repo.event_hash(LISTED_AT, 3, LISTED)


def test_a_different_price_player_or_moment_is_a_different_entry():
    key = repo.event_hash(AT, 15, BUY)
    assert repo.event_hash(AT, 15, {**BUY, "trp": 1}) != key
    assert repo.event_hash(AT, 15, {**BUY, "pi": "2"}) != key
    assert repo.event_hash(AT + timedelta(seconds=1), 15, BUY) != key
    assert repo.event_hash(AT, 3, BUY) != key


def test_key_does_not_depend_on_the_time_zone():
    berlin = AT.astimezone(timezone(timedelta(hours=1)))  # how the database hands the time back
    assert repo.event_hash(berlin, 15, BUY) == repo.event_hash(AT, 15, BUY)


def test_migration_and_collector_use_the_same_key():
    m12 = migration()
    assert m12.VOLATILE_EVENT_KEYS == repo.VOLATILE_EVENT_KEYS
    assert m12.stable_key(AT, 15, BUY) == repo.event_hash(AT, 15, BUY)
    assert m12.stable_key(LISTED_AT, 3, LISTED) == repo.event_hash(LISTED_AT, 3, LISTED)


def test_the_first_copy_of_each_key_is_kept():
    keep, drop = migration().first_copies([(1, "a"), (2, "b"), (5, "a"), (7, "a")])
    assert keep == {1: "a", 2: "b"} and drop == [5, 7]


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
    admin.dispose()


def stored(factory):
    with factory() as s:
        events = list(s.scalars(select(models.LeagueEvent).order_by(models.LeagueEvent.id)))
        transfers = list(
            s.scalars(select(models.LeagueTransfer).order_by(models.LeagueTransfer.id))
        )
    return events, transfers


@needs_db
def test_a_renamed_image_or_a_new_value_does_not_store_the_entry_again(factory):
    with factory.begin() as s:
        assert repo.save_activities(s, feed(BUY, LISTED)) == 2
    changed = feed({**BUY, "pim": "content/file/new.png"}, {**LISTED, "mv": 1_914_429})
    with factory.begin() as s:
        assert repo.save_activities(s, changed) == 0
    events, transfers = stored(factory)
    assert len(events) == 2 and len(transfers) == 1
    assert events[1].data["mv"] == 1_951_929  # the value seen first stays


@needs_db
def test_migration_rekeys_the_stored_entries_and_removes_later_copies(factory):
    def transfer(key: str, price: int = 21_900_900) -> models.LeagueTransfer:
        return models.LeagueTransfer(
            event_hash=key,
            occurred_at=AT,
            kind="buy",
            manager_name="marmitta",
            player_id="11561",
            player_name="Grimm",
            team_id="84",
            price=price,
        )

    renamed = {**BUY, "pim": "content/file/new.png"}
    bonus = {"bn": 100_000, "day": 14}
    entries = [  # as the old code stored them: a new row whenever an image or the value changed
        (AT, 15, BUY),
        (LISTED_AT, 3, LISTED),
        (LISTED_AT, 3, {**LISTED, "mv": 1_914_429}),
        (AT, 15, renamed),
        (LISTED_AT, 3, {**LISTED, "mv": 1_900_000, "pim": "content/file/new.png"}),
        (AT, 22, bonus),
    ]
    with factory.begin() as s:
        for at, type_, data in entries:
            s.add(
                models.LeagueEvent(
                    event_hash=old_key(at, type_, data), occurred_at=at, type=type_, data=data
                )
            )
            s.flush()
        s.add(transfer(old_key(AT, 15, BUY)))
        s.flush()
        s.add(transfer(old_key(AT, 15, renamed)))
        s.flush()
        s.add(transfer("entry-unknown", price=1))

    with factory.begin() as s:
        done = migration().rekey(s.connection())
    assert done == {
        "events_kept": 3,
        "events_removed": 3,
        "transfers_kept": 1,
        "transfers_removed": 1,
        "transfers_without_entry": 1,
    }
    events, transfers = stored(factory)
    assert [(e.type, e.data) for e in events] == [(15, BUY), (3, LISTED), (22, bonus)]
    assert all(e.event_hash == repo.event_hash(e.occurred_at, e.type, e.data) for e in events)
    assert [t.event_hash for t in transfers] == [repo.event_hash(AT, 15, BUY), "entry-unknown"]

    newest = feed(renamed, {**LISTED, "mv": 2_000_000})  # what the feed shows today
    with factory.begin() as s:
        assert repo.save_activities(s, newest) == 0
        assert migration().rekey(s.connection())["events_removed"] == 0  # running it again is safe
