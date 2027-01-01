"""Bids are placed shortly before the offer ends: the decision (pure) and the whole step against a
stubbed Kickbase client and a real (throwaway) Postgres database."""

from __future__ import annotations

import os
import random
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from kb.collectors.kickbase_client import KickbaseUnknownOutcome
from kb.pipeline.baselines import MODEL_MV
from kb.pipeline.evaluate import bid_premiums, value_day_in_effect
from kb.pipeline.forecast import TARGET_MV
from kb.settings import Settings
from kb.storage import models
from kb.trading import switches
from kb.trading.dryrun import drop_unplanned, run_dry_run
from kb.trading.executor import execute_user
from kb.trading.late_bids import LEAD_MAX, LEAD_MIN, decide, run_late_bids
from kb.trading.planner import Limits

ADMIN_URL = os.environ.get("KB_TEST_PG_ADMIN_URL")
needs_db = pytest.mark.skipif(not ADMIN_URL, reason="KB_TEST_PG_ADMIN_URL not set")

ME, PID = "4747774", "1"
NOW = datetime.now(UTC)
SETTINGS = Settings(
    dry_run=False, kickbase_email="me@x.de", kickbase_password="pw", kickbase_league_id="1"
)

# --- the decision ----------------------------------------------------------------------------

PLAN = {
    "planned_bid": 1_027_000,
    "planned_price": 1_000_000,
    "price": 1_000_000,
    "base": 1_000_000,
    "pred1": 0.03,
    "pred3": 0.30,
    "fit": True,
    "buffer": 0.027,
    "budget": 5_000_000,
    "committed": 0,
    "others_planned": 0,
    "budget_after_plan": 3_973_000,
    "debt_floor": 0,
    "for_gain": True,
}


def choose(**changes):
    return decide(**{**PLAN, **changes})


def test_unchanged_price_means_the_planned_bid():
    d = choose()
    assert d.bid == 1_027_000 and d.expected_gain is None


def test_risen_price_raises_the_bid_if_the_gain_carries_it():
    d = choose(price=1_040_000, base=1_040_000)
    assert d.bid == 1_069_000  # 1,040,000 + 2.7 %, rounded up to thousands
    assert d.expected_gain == pytest.approx(0.8 * (1_040_000 * 1.3 - 1_069_000))


def test_fallen_price_lowers_the_bid():
    assert choose(price=950_000, base=950_000).bid == 976_000


def test_forecast_older_than_the_price_counts_from_its_own_value():
    # value update done, evening run not yet: the forecast still starts from yesterday's value
    small = choose(price=1_040_000, base=1_000_000, pred3=0.05)  # 1,050,000 expected, 5,000 left
    assert small.bid is None and "too small" in small.reason
    gone = choose(price=1_040_000, base=1_000_000, pred3=0.02)  # expected below the price of now
    assert gone.bid is None and "no gain left" in gone.reason


def test_bids_for_the_team_are_not_judged_by_gain():
    stale = {"price": 1_040_000, "base": 1_000_000, "pred3": 0.10}  # 31,000 left after the bid
    assert choose(**stale).bid is None
    assert choose(**stale, for_gain=False).bid == 1_069_000
    assert choose(price=1_040_000, pred3=None, for_gain=False).bid == 1_069_000
    assert choose(price=1_040_000, pred3=None).bid is None  # for gain there must be a forecast


def test_close_to_a_matchday_more_than_planned_needs_money_that_is_there():
    short = choose(price=1_040_000, base=1_040_000, budget=1_050_000)
    assert short.bid is None and "no room" in short.reason
    needed_elsewhere = choose(price=1_040_000, base=1_040_000, others_planned=4_500_000)
    assert needed_elsewhere.bid is None


def test_far_from_a_matchday_more_than_planned_may_go_into_debt_up_to_the_cap():
    risen = {"price": 1_040_000, "base": 1_040_000, "debt_floor": -2_000_000}
    assert choose(**risen, budget=1_050_000, budget_after_plan=23_000).bid == 1_069_000
    # the plan was in debt already: the higher bid goes deeper, the plan itself still holds
    in_debt = {**risen, "budget": 500_000, "budget_after_plan": -527_000}
    assert choose(**in_debt).bid == 1_069_000
    at_the_cap = choose(**in_debt, others_planned=1_500_000)  # would end at -2,069,000
    assert at_the_cap.bid is None and "no room" in at_the_cap.reason


def test_the_plan_itself_must_still_hold():
    # the planned amount may use the debt the plan allowed, but not more
    assert choose(budget=500_000, budget_after_plan=-600_000).bid == 1_027_000
    late = choose(budget=500_000)
    assert late.bid is None and late.reason == "budget no longer fits the plan"


def test_unfit_player_gets_no_bid():
    assert choose(fit=False).bid is None


# --- the whole step --------------------------------------------------------------------------


class FakeClient:
    """Answers like the Kickbase client and records what was asked of it."""

    def __init__(
        self,
        *,
        price=1_000_000,
        left=200,
        status=0,
        own_bid=None,
        error=None,
        budget=5_000_000,
        squad=None,
    ):
        self.money = budget
        self.owned = dict(squad or {"someone": 500_000})  # player id -> market value
        self.item = {
            "i": PID,
            "n": "Player",
            "tid": "9",
            "pos": 3,
            "st": status,
            "mv": price,
            "mvt": 1,
            "tfhmvt": 0,
            "prc": price,
            "exs": left,
        }
        if own_bid:
            self.item |= {"uop": own_bid, "uoid": "55", "ofc": 1}
        self.error = error
        self.calls: list = []

    def __call__(self, settings, user):  # stands in for executor.user_client
        return self

    def login(self):
        self.calls.append("login")

    def close(self):
        pass

    def market(self):
        self.calls.append("market")
        return {"it": [self.item], "mvud": "2099-01-01T21:00:00Z", "day": 13, "sn": "2026/2027"}

    def budget(self):
        self.calls.append("budget")
        return {"b": self.money}

    def squad(self, manager_id):
        self.calls.append("squad")
        players = [
            {"pi": pid, "pn": pid, "tid": "9", "pos": 3, "st": 0, "mv": value}
            for pid, value in self.owned.items()
        ]
        return {"u": manager_id, "unm": "me", "it": players}

    def place_bid(self, player_id, price):
        self.calls.append(("bid", player_id, price))
        if self.error:
            raise self.error
        return {"ofi": "77"}

    def sell_to_kickbase(self, player_id):
        self.calls.append(("sell", player_id))
        self.money += self.owned.pop(player_id)
        return {}


class Earliest:
    """Draws the earliest moment: 5 minutes before the end."""

    def uniform(self, a, b):
        return b


def plan_row(
    *,
    amount=1_030_000,
    ends_in=timedelta(minutes=4),
    planned_ago=timedelta(hours=1),
    day=0,
    after=3_970_000,
):
    return models.TradeAction(
        day=NOW.date() - timedelta(days=day),
        manager_id=ME,
        kind="buy",
        player_id=PID,
        amount=amount,
        expected_gain=200_000,
        mode="dry_run",
        status="planned",
        details={
            "price": 1_000_000,
            "bid": amount,
            "pred_3d": 0.3,
            "expires_at": (NOW + ends_in).isoformat(),
            "planned_at": (NOW - planned_ago).isoformat(),
            "budget_after_plan": after,
        },
    )


@pytest.fixture
def factory():
    name = f"kbtest_{uuid.uuid4().hex[:8]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    eng = create_engine(create_engine(ADMIN_URL).url.set(database=name))
    models.Base.metadata.create_all(eng)
    factory = sessionmaker(eng, expire_on_commit=False)
    with factory.begin() as s:
        s.add(models.Manager(id=ME, name="mechanicel", is_me=True))
        s.add(models.Player(id=PID, last_name="Player", team_id="9", position=3, status=0))
        s.flush()
        s.add(
            models.AppUser(
                manager_id=ME,
                kickbase_email="me@x.de",
                auto_trade_enabled=True,
                auto_trade_consent_at=NOW,
            )
        )
        s.add(models.MarketValueDaily(player_id=PID, day=NOW.date(), market_value=1_000_000))
        for horizon, value in ((1, 0.1), (3, 0.3)):
            s.add(
                models.Prediction(
                    model_version=MODEL_MV,
                    player_id=PID,
                    made_on=NOW.date(),
                    target=TARGET_MV,
                    horizon_days=horizon,
                    value=value,
                )
            )
        switches.set_verified(s, "buy", True)
    yield factory
    eng.dispose()
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()


def add(factory, *rows):
    with factory.begin() as s:
        s.add_all(rows)
    return [r.id for r in rows]


def rows(factory):
    with factory() as s:
        return list(s.scalars(select(models.TradeAction).order_by(models.TradeAction.id)))


def run(factory, client, rng=None, now=NOW, limits=None):
    return run_late_bids(
        factory,
        SETTINGS,
        now=now,
        rng=rng or Earliest(),
        make_client=client,
        limits=limits or Limits(),
    )


@needs_db
def test_nothing_is_sent_before_the_moment(factory):
    add(factory, plan_row(ends_in=timedelta(minutes=30)))
    client = FakeClient()
    assert run(factory, client, random.Random(1)) == {} and client.calls == []
    (row,) = rows(factory)
    lead = NOW + timedelta(minutes=30) - datetime.fromisoformat(row.details["bid_at"])
    assert LEAD_MIN < lead <= LEAD_MAX and row.status == "planned"


@needs_db
def test_the_planned_bid_is_placed_once(factory):
    (action_id,) = add(factory, plan_row())
    client = FakeClient()
    assert run(factory, client) == {action_id: "done"}
    assert client.calls == ["login", "market", "budget", "squad", ("bid", PID, 1_030_000)]
    (row,) = rows(factory)
    assert (row.status, row.mode, row.amount) == ("done", "live", 1_030_000)
    assert row.details["response"] == {"ofi": "77"}
    assert row.details["late"]["offers"] == 0 and row.details["late"]["planned_bid"] == 1_030_000
    assert run(factory, client) == {} and len(client.calls) == 5  # never a second time


@needs_db
def test_a_risen_price_raises_the_bid(factory):
    with factory.begin() as s:  # the evening run has seen the new value already
        s.get(models.MarketValueDaily, (PID, NOW.date())).market_value = 1_040_000
    (action_id,) = add(factory, plan_row())
    client = FakeClient(price=1_040_000)
    assert run(factory, client) == {action_id: "done"}
    assert client.calls[-1] == ("bid", PID, 1_072_000)  # 1,040,000 + 3 % (buffer without history)
    (row,) = rows(factory)
    assert row.amount == 1_072_000 and row.details["bid"] == 1_072_000
    assert row.details["price"] == 1_040_000 and row.details["late"]["planned_bid"] == 1_030_000


@needs_db
def test_far_from_a_matchday_the_higher_bid_may_go_into_debt(factory):
    with factory.begin() as s:
        s.get(models.MarketValueDaily, (PID, NOW.date())).market_value = 1_040_000
    (action_id,) = add(factory, plan_row(after=-30_000))  # planned with a budget of 1,000,000
    client = FakeClient(price=1_040_000, budget=1_000_000)
    assert run(factory, client) == {action_id: "passed"}  # no squad value known: no debt allowed
    with factory.begin() as s:
        s.get(models.TradeAction, action_id).status = "planned"
        s.add(
            models.SquadSnapshot(
                snapshot_date=NOW.date(), manager_id=ME, player_id=PID, market_value=6_000_000
            )
        )
    assert run(factory, client) == {action_id: "done"}  # the cap is a third of 6,000,000
    assert client.calls[-1] == ("bid", PID, 1_072_000)


@needs_db
def test_no_bid_if_the_gain_is_gone_at_the_new_price(factory):
    with factory.begin() as s:  # forecast: +2 % from 1,000,000, but the price is 1,040,000 now
        for p in s.scalars(select(models.Prediction)):
            p.value = 0.02
    (action_id,) = add(factory, plan_row())
    client = FakeClient(price=1_040_000)
    assert run(factory, client) == {action_id: "passed"}
    assert client.calls == ["login", "market", "budget"]
    (row,) = rows(factory)
    assert row.status == "passed" and "no gain left" in row.details["late"]["note"]
    assert run(factory, client) == {}


@needs_db
def test_unfit_player_and_own_bid_by_hand_get_no_bid(factory):
    (action_id,) = add(factory, plan_row())
    unfit = FakeClient(status=1)
    assert (
        run(factory, unfit) == {action_id: "passed"} and ("bid", PID, 1_030_000) not in unfit.calls
    )
    with factory.begin() as s:
        s.get(models.TradeAction, action_id).status = "planned"
    by_hand = FakeClient(own_bid=1_100_000)
    assert run(factory, by_hand) == {action_id: "passed"}
    assert by_hand.calls == ["login", "market", "budget"]


@needs_db
def test_unclear_answer_switches_the_user_off(factory):
    (action_id,) = add(factory, plan_row())
    client = FakeClient(error=KickbaseUnknownOutcome("POST: ReadTimeout"))
    assert run(factory, client) == {action_id: "unknown"}
    with factory() as s:
        assert s.get(models.AppUser, ME).auto_trade_enabled is False
        assert s.get(models.TradeAction, action_id).status == "unknown"
    assert run(factory, client) == {} and client.calls.count(("bid", PID, 1_030_000)) == 1


@needs_db
def test_a_user_who_is_not_live_keeps_the_plan(factory):
    with factory.begin() as s:
        s.get(models.AppUser, ME).auto_trade_enabled = False
    add(factory, plan_row())
    client = FakeClient()
    assert run(factory, client) == {} and client.calls == []
    assert rows(factory)[0].status == "planned"


@needs_db
def test_an_old_plan_is_not_used(factory):
    add(factory, plan_row(planned_ago=timedelta(hours=13)))
    client = FakeClient()
    assert run(factory, client) == {} and client.calls == []


@needs_db
def test_the_newest_plan_counts_and_older_copies_are_dropped(factory):
    _, new = add(
        factory,
        plan_row(amount=1_010_000, planned_ago=timedelta(hours=10), day=1),
        plan_row(amount=1_030_000),
    )
    client = FakeClient()
    assert run(factory, client) == {new: "done"}
    assert [r.status for r in rows(factory)] == ["dropped", "done"]
    assert client.calls.count(("bid", PID, 1_030_000)) == 1 and run(factory, client) == {}


@needs_db
def test_the_planning_run_does_not_send_bids(factory):
    add(factory, plan_row(planned_ago=timedelta(minutes=1)))
    client = FakeClient()
    result = execute_user(factory, SETTINGS, ME, now=NOW, make_client=client)
    assert not any(result.values()) and client.calls == []
    assert rows(factory)[0].status == "planned"


# --- a sale that makes room for a bid ---------------------------------------------------------

TWO = Limits(max_squad=2)  # a squad of two is full


def sale_row(*, player="weak", value=2_000_000, planned_ago=timedelta(hours=1)):
    return models.TradeAction(
        day=NOW.date(),
        manager_id=ME,
        kind="sell",
        player_id=player,
        amount=value,
        expected_gain=-20_000,
        mode="dry_run",
        status="planned",
        details={
            "price": value,
            "for_bid": PID,
            "planned_at": (NOW - planned_ago).isoformat(),
            "budget_after_plan": 3_970_000,
        },
    )


def swap(factory, **sale):
    """A bid whose offer ends in 7 minutes and the sale that makes room for it; sales verified."""
    with factory.begin() as s:
        switches.set_verified(s, "sell", True)
    return add(factory, plan_row(ends_in=timedelta(minutes=7)), sale_row(**sale))


def full_squad(**client):
    return FakeClient(squad={"weak": 2_000_000, "other": 500_000}, **client)


@needs_db
def test_the_weak_player_is_sold_shortly_before_the_bid_and_then_the_bid_is_placed(factory):
    bid, sale = swap(factory)
    client = full_squad()
    # Earliest: the sale 10 minutes before the end (due), the bid 5 minutes before (not yet)
    assert run(factory, client, limits=TWO) == {sale: "done"}
    assert client.calls == ["login", "market", "budget", "squad", ("sell", "weak")]
    bid_row, sale_row_ = rows(factory)
    assert (sale_row_.status, sale_row_.mode) == ("done", "live") and bid_row.status == "planned"
    assert sale_row_.details["late"]["for_bid"] == PID
    assert sale_row_.details["late"]["value"] == 2_000_000

    later = NOW + timedelta(minutes=3)  # now the bid is due, and there is room for it
    assert run(factory, client, now=later, limits=TWO) == {bid: "done"}
    assert client.calls[-1] == ("bid", PID, 1_030_000) and client.calls.count(("sell", "weak")) == 1


@needs_db
def test_nobody_is_sold_if_the_bid_would_not_be_placed(factory):
    _, sale = swap(factory)
    client = full_squad(status=1)  # the player we wanted is not fit any more
    assert run(factory, client, limits=TWO) == {sale: "skipped"}
    assert ("sell", "weak") not in client.calls
    assert "not fit" in rows(factory)[1].details["late"]["note"]


@needs_db
def test_nobody_is_sold_if_the_squad_has_room_or_the_value_dropped(factory):
    _, sale = swap(factory)
    client = full_squad()
    assert run(factory, client, limits=Limits(max_squad=3)) == {sale: "skipped"}
    assert "room" in rows(factory)[1].details["late"]["note"]
    with factory.begin() as s:
        s.get(models.TradeAction, sale).status = "planned"
    cheap = FakeClient(squad={"weak": 1_800_000, "other": 500_000})  # less than 95 % of the plan
    assert run(factory, cheap, limits=TWO) == {sale: "skipped"}
    assert not any(
        call[0] == "sell" for call in client.calls + cheap.calls if isinstance(call, tuple)
    )


@needs_db
def test_a_sale_waits_for_its_moment_and_for_both_kinds_to_be_verified(factory):
    with factory.begin() as s:  # sales not verified yet
        s.add_all([plan_row(ends_in=timedelta(minutes=7)), sale_row()])
    client = full_squad()
    assert run(factory, client, limits=TWO) == {} and client.calls == []
    with factory.begin() as s:
        switches.set_verified(s, "sell", True)
        for row in s.scalars(select(models.TradeAction)):
            end = NOW + timedelta(minutes=30)  # the offer ends much later: nothing is due
            row.details = {
                k: v
                for k, v in {**row.details, "expires_at": end.isoformat()}.items()
                if k != "sell_at"
            }
    assert run(factory, client, random.Random(1), limits=TWO) == {} and client.calls == []
    sale = rows(factory)[1]
    lead = NOW + timedelta(minutes=30) - datetime.fromisoformat(sale.details["sell_at"])
    assert timedelta(minutes=5) < lead <= timedelta(minutes=10)


@needs_db
def test_a_full_squad_gets_no_bid(factory):
    (action_id,) = add(factory, plan_row())
    client = full_squad()
    assert run(factory, client, limits=TWO) == {action_id: "passed"}
    assert client.calls == ["login", "market", "budget", "squad"]
    assert rows(factory)[0].details["late"]["note"] == "the squad is full"


@needs_db
def test_the_planning_run_does_not_send_a_sale_that_waits_for_its_bid(factory):
    with factory.begin() as s:
        switches.set_verified(s, "sell", True)
    add(factory, sale_row(planned_ago=timedelta(minutes=1)))
    client = full_squad()
    result = execute_user(factory, SETTINGS, ME, now=NOW, make_client=client)
    assert not any(result.values()) and client.calls == []


@needs_db
def test_close_to_a_matchday_nobody_is_sold_for_a_bid_planned_earlier(factory):
    _, sale = swap(factory)
    with factory.begin() as s:  # the next matchday starts in three days
        s.add(
            models.Fixture(
                match_id="m1",
                season="2026/2027",
                matchday=14,
                home_id="9",
                away_id="8",
                kickoff=NOW + timedelta(days=3),
            )
        )
    client = full_squad()
    assert run(factory, client, limits=TWO) == {sale: "skipped"} and client.calls == []
    assert "close to a matchday" in rows(factory)[1].details["late"]["note"]


@needs_db
def test_close_to_a_matchday_a_bench_player_still_makes_room_for_a_points_swap(factory):
    with factory.begin() as s:
        switches.set_verified(s, "sell", True)
        s.add(
            models.Fixture(
                match_id="m1",
                season="2026/2027",
                matchday=14,
                home_id="9",
                away_id="8",
                kickoff=NOW + timedelta(days=3),
            )
        )
    bid, sale = plan_row(ends_in=timedelta(minutes=7)), sale_row()
    bid.details = {**bid.details, "replaces": "other"}  # a swap for points, not for value
    sale.details = {**sale.details, "for_upgrade": True}
    _, sale_id = add(factory, bid, sale)
    client = full_squad()
    assert run(factory, client, limits=TWO) == {sale_id: "done"}
    assert client.calls[-1] == ("sell", "weak")


# --- offers that end close together -----------------------------------------------------------


class TwoOffers(FakeClient):
    def __init__(self, left2, **kw):
        super().__init__(**kw)
        self.second = {**self.item, "i": "2", "exs": left2}
        self.bids = {}

    def market(self):
        out = super().market()
        out["it"] = [
            i | ({"uop": self.bids[i["i"]], "uoid": "5"} if i["i"] in self.bids else {})
            for i in (self.item, self.second)
        ]
        return out

    def place_bid(self, player_id, price):
        self.bids[player_id] = price
        return super().place_bid(player_id, price)


def _second(ends_in):
    b = plan_row(ends_in=ends_in)
    b.player_id = "2"
    return b


@needs_db
def test_two_sales_for_offers_that_end_together_both_go_out(factory):
    with factory.begin() as s:
        switches.set_verified(s, "sell", True)
    s2 = sale_row(player="other")
    s2.details = {**s2.details, "for_bid": "2"}
    add(
        factory,
        plan_row(ends_in=timedelta(minutes=7)),
        _second(timedelta(minutes=8)),
        sale_row(),
        s2,
    )
    c = TwoOffers(480, left=420, squad={"weak": 2_000_000, "other": 2_000_000})
    for minute in range(7):
        run(factory, c, now=NOW + timedelta(minutes=minute), limits=TWO)
    got = [
        (r.kind, r.player_id, r.status, r.details.get("late", {}).get("note"))
        for r in rows(factory)
    ]
    assert [g[2] for g in got] == ["done"] * 4, got


@needs_db
def test_the_free_place_of_another_bid_is_not_room(factory):
    with factory.begin() as s:
        switches.set_verified(s, "sell", True)
    s2 = sale_row(player="weak")
    s2.details = {**s2.details, "for_bid": "2"}
    add(factory, plan_row(ends_in=timedelta(minutes=7)), _second(timedelta(minutes=8)), s2)
    c = TwoOffers(480, left=420, squad={"weak": 2_000_000})
    for minute in range(7):
        run(factory, c, now=NOW + timedelta(minutes=minute), limits=TWO)
    got = [
        (r.kind, r.player_id, r.status, r.details.get("late", {}).get("note"))
        for r in rows(factory)
    ]
    assert [g[2] for g in got] == ["done"] * 3, got


def test_a_later_sale_may_pay_for_an_earlier_bid_in_the_free_phase():
    # free phase, cap 50 M; 1 M cash, this bid 8 M, a later room sale of 10 M pays for it
    d = decide(
        **{
            **PLAN,
            "planned_bid": 8_000_000,
            "planned_price": 7_800_000,
            "price": 7_800_000,
            "budget": 1_000_000,
            "budget_after_plan": 1_000_000,
            "debt_floor": -50_000_000,
        }
    )
    assert d.bid == 8_000_000, d
    # never beyond the cap, and not at all close to a matchday
    plan = {"planned_bid": 1_027_000, "budget": 500_000, "budget_after_plan": 1_000_000}
    assert choose(**plan, debt_floor=-527_000).bid == 1_027_000
    assert choose(**plan, debt_floor=-526_999).bid is None
    assert choose(**plan, debt_floor=0).bid is None


@needs_db
def test_no_sale_for_a_place_that_an_unfit_player_will_not_take(factory):
    with factory.begin() as s:
        switches.set_verified(s, "sell", True)
    s2 = sale_row()
    s2.details = {**s2.details, "for_bid": "2"}
    add(factory, plan_row(ends_in=timedelta(minutes=7)), _second(timedelta(minutes=8)), s2)
    c = TwoOffers(480, left=420, squad={"weak": 2_000_000})
    c.item = {**c.item, "st": 1}
    run(factory, c, limits=TWO)
    assert rows(factory)[2].status == "skipped" and ("sell", "weak") not in c.calls


@needs_db
def test_a_planning_run_and_a_late_bid_exclude_each_other(factory):
    add(factory, plan_row())
    client, out = FakeClient(), []
    planning = factory()
    run_dry_run(planning, NOW)  # no squad stored: no plan for the user, but the lock is held
    drop_unplanned(planning, ME, set())
    late = threading.Thread(target=lambda: out.append(run(factory, client)))
    late.start()
    late.join(1)
    assert late.is_alive() and client.calls == []  # waits for the plan
    planning.commit()
    planning.close()
    late.join(20)
    assert out == [{}] and client.calls == [] and rows(factory)[0].status == "dropped"


@needs_db
def test_a_bid_that_was_sent_is_not_dropped_by_the_plan(factory):
    add(factory, plan_row())
    with factory() as s:
        assert s.scalars(select(models.TradeAction)).one().status == "planned"  # read before
        run(factory, FakeClient())
        drop_unplanned(s, ME, set())
        s.commit()
    assert rows(factory)[0].status == "done"


@needs_db
def test_the_buffer_ignores_purchases_of_the_engine(factory):
    bought = datetime.combine(NOW.date(), datetime.min.time(), UTC) + timedelta(hours=12)
    with factory.begin() as s:
        day = value_day_in_effect(bought)
        s.add(models.MarketValueDaily(player_id=PID, day=day, market_value=1_000_000))
        for i, (name, price) in enumerate([("mechanicel", 1_030_000), ("marmitta", 1_000_000)]):
            s.add(
                models.LeagueTransfer(
                    event_hash=str(i),
                    occurred_at=bought,
                    kind="buy",
                    manager_name=name,
                    player_id=PID,
                    team_id="9",
                    price=price,
                )
            )
    with factory.begin() as s:
        assert bid_premiums(s)["usable"] == 1 and bid_premiums(s)["max"] == 0
        s.get(models.AppUser, ME).auto_trade_consent_at = None  # trades by hand: counts
        s.flush()
        assert bid_premiums(s)["usable"] == 2
