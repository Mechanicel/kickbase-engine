"""Login flow against a stubbed Kickbase API and a real (throwaway) Postgres database.

Needs KB_TEST_PG_ADMIN_URL, e.g. postgresql+psycopg://user:pw@localhost:5432/postgres
(locally derived from .env by conftest, in CI provided by the postgres service). Skipped otherwise.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from kb.api import auth, deps
from kb.api.app import create_app
from kb.collectors.kickbase_client import KickbaseClient
from kb.settings import Settings
from kb.storage import models

ADMIN_URL = os.environ.get("KB_TEST_PG_ADMIN_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="KB_TEST_PG_ADMIN_URL not set")

ME, OTHER = "4747774", "9999999"
KEY = Fernet.generate_key().decode()


def _stub_login(accounts: dict[str, tuple[str, str, str]]):
    """accounts: email -> (password, user id, name). Mimics api.kickbase.com."""

    def login(email: str, password: str) -> KickbaseClient:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/v4/user/login":
                import json

                body = json.loads(req.content)
                acc = accounts.get(body["em"])
                if not acc or acc[0] != body["pass"]:
                    return httpx.Response(401, json={"err": 1})
                return httpx.Response(
                    200,
                    json={
                        "tkn": "t",
                        "tknex": "2099-01-01T00:00:00Z",
                        "u": {"id": acc[1], "name": acc[2]},
                    },
                )
            if req.url.path.endswith("/me/budget"):
                return httpx.Response(200, json={"b": 5_000_000, "bs": 1, "pbas": 0})
            return httpx.Response(404)

        c = KickbaseClient(
            email, password, "1", min_interval=0, transport=httpx.MockTransport(handler)
        )
        c.login()
        return c

    return login


@pytest.fixture
def env():
    name = f"kbtest_{uuid.uuid4().hex[:8]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    url = create_engine(ADMIN_URL).url.set(database=name)
    eng = create_engine(url)
    models.Base.metadata.create_all(eng)
    factory = sessionmaker(eng, expire_on_commit=False)
    with factory.begin() as s:
        s.add_all(
            [
                models.Manager(id=ME, name="mechanicel", is_me=True),
                models.Manager(id="5", name="Other"),
            ]
        )
        s.add_all(
            [
                models.Player(
                    id="1", first_name="A", last_name="B", team_id="9", position=3, status=0
                )
            ]
        )
        s.flush()
        s.add(
            models.SquadSnapshot(
                snapshot_date=date.today(), manager_id=ME, player_id="1", market_value=10
            )
        )
        s.add(
            models.MarketValueDaily(player_id="1", day=date.today(), market_value=10, change_day=2)
        )
        s.add(
            models.MarketListing(
                fetched_at=datetime.now(UTC),
                player_id="1",
                price=9,
                market_value=10,
                expires_at=datetime.now(UTC),
            )
        )
    yield eng, factory
    eng.dispose()
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()


def make_client(env, *, allowed=ME, secret="s" * 32, key=KEY, accounts=None):
    _eng, factory = env
    settings = Settings(
        app_session_secret=secret,
        app_encryption_key=key,
        app_allowed_manager_ids=allowed,
        app_cookie_secure=False,
        kickbase_league_id="1",
    )
    app = create_app(settings)
    app.dependency_overrides[deps.get_factory] = lambda: factory
    app.dependency_overrides[deps.get_kickbase_login] = lambda: _stub_login(
        accounts or {"me@x.de": ("pw", ME, "mechanicel")}
    )
    auth.throttle._fails.clear()
    return TestClient(app)


def test_login_not_configured_gives_503(env):
    c = make_client(env, secret="", allowed="")
    assert c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw"}).status_code == 503


def test_login_success_flow_and_encrypted_credentials(env):
    _, factory = env
    c = make_client(env)
    r = c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw", "remember": True})
    assert r.status_code == 200 and r.json()["manager_id"] == ME
    me = c.get("/api/me").json()
    assert me["name"] == "mechanicel" and me["budget"] == 5_000_000 and me["credentials_stored"]
    with factory() as s:
        row = s.get(models.AppUser, ME)
        assert row.credentials_enc and "pw" != row.credentials_enc
        assert Fernet(KEY.encode()).decrypt(row.credentials_enc.encode()).decode() == "pw"
    assert c.get("/api/squad").json()["players"][0]["name"] == "A B"
    assert c.get("/api/market").json()["listings"][0]["price"] == 9
    assert c.get("/api/league").json()["managers"][0]["players"] == 1
    assert c.get("/api/players/1/history").json()["series"][0]["market_value"] == 10
    assert c.post("/api/auth/logout").status_code == 200
    assert c.get("/api/me").status_code == 401


def test_unchecked_remember_deletes_stored_credentials(env):
    _, factory = env
    c = make_client(env)
    c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw", "remember": True})
    c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw", "remember": False})
    with factory() as s:
        row = s.scalar(select(models.AppUser).where(models.AppUser.manager_id == ME))
        assert row.credentials_enc is None and row.consent_store_credentials is False


def test_wrong_password_401_then_throttled_429_without_more_kickbase_calls(env):
    c = make_client(env)
    for _ in range(5):
        r = c.post("/api/auth/login", json={"email": "me@x.de", "password": "bad"})
        assert r.status_code == 401
    assert (
        c.post("/api/auth/login", json={"email": "me@x.de", "password": "bad"}).status_code == 429
    )
    assert c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw"}).status_code == 429


def test_account_not_in_allowlist_is_forbidden(env):
    c = make_client(env, accounts={"x@x.de": ("pw", OTHER, "Stranger")})
    assert c.post("/api/auth/login", json={"email": "x@x.de", "password": "pw"}).status_code == 403
    assert c.get("/api/me").status_code == 401


def test_allowed_id_that_is_not_a_league_manager_is_forbidden(env):
    c = make_client(env, allowed=OTHER, accounts={"x@x.de": ("pw", OTHER, "Stranger")})
    assert c.post("/api/auth/login", json={"email": "x@x.de", "password": "pw"}).status_code == 403


def test_remember_without_encryption_key_gives_503(env):
    c = make_client(env, key="")
    r = c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw", "remember": True})
    assert r.status_code == 503


def test_recommendations_and_forecast_columns(env):
    from kb.pipeline.baselines import MODEL_MV

    _, factory = env
    with factory.begin() as s:
        s.add(
            models.Prediction(
                model_version=MODEL_MV,
                player_id="1",
                made_on=date.today(),
                target="market_value_pct",
                horizon_days=3,
                value=0.05,
            )
        )
        s.add(
            models.Recommendation(
                day=date.today(),
                action="sell",
                player_id="1",
                manager_id=ME,
                rationale="r",
                payload={"pred_3d": -0.05},
            )
        )
        s.add(
            models.Recommendation(
                day=date.today(),
                action="buy",
                player_id="1",
                manager_id="5",
                rationale="not mine",
                payload={},
            )
        )
    c = make_client(env)
    c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw"})
    rec = c.get("/api/recommendations").json()
    assert [x["rationale"] for x in rec["sell"]] == ["r"] and rec["buy"] == []  # only my own
    assert c.get("/api/squad").json()["players"][0]["pred_3d"] == 0.05
    assert c.get("/api/market").json()["listings"][0]["pred_3d"] == 0.05
    assert c.get("/api/model-quality").json()["model"] == MODEL_MV


def test_save_player_details_updates_team_status_and_daily_row(env):
    from kb.collectors.models import PlayerDetails
    from kb.storage import repo

    _, factory = env
    d = PlayerDetails.model_validate(
        {"i": "1", "tid": "9", "tn": "Team Nine", "st": 2, "stl": [2], "prob": 3}
    )
    with factory.begin() as s:
        repo.save_player_details(s, d, date.today())
        repo.save_player_details(s, d, date.today())  # idempotent
    with factory() as s:
        assert s.get(models.Team, "9").name == "Team Nine"
        assert s.get(models.Player, "1").status == 2
        row = s.get(models.PlayerDaily, ("1", date.today()))
        assert row.start_prob == 3 and row.status_list == [2]
    c = make_client(env)
    c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw"})
    assert c.get("/api/squad").json()["players"][0]["team_name"] == "Team Nine"


def test_save_activities_is_idempotent_and_parses_transfers(env):
    from kb.collectors.models import ActivityFeed
    from kb.pipeline.evaluate import bid_premiums
    from kb.storage import repo

    _, factory = env
    feed = ActivityFeed.model_validate(
        {
            "af": [
                {
                    "dt": "2026-12-17T10:00:00Z",
                    "t": 15,
                    "data": {
                        "t": 1,
                        "byr": "me",
                        "pi": "1",
                        "pn": "A B",
                        "tid": "9",
                        "trp": 10_500,
                    },
                },
                {"dt": "2026-12-17T11:00:00Z", "t": 3, "data": {"pi": "1", "mv": 10_000}},
            ]
        }
    )
    with factory.begin() as s:
        assert repo.save_activities(s, feed) == 2
    with factory.begin() as s:
        assert repo.save_activities(s, feed) == 0  # nothing new the second time
    with factory() as s:
        assert s.scalar(select(models.LeagueEvent.id).limit(1)) is not None
        assert len(s.scalars(select(models.LeagueTransfer)).all()) == 1
        # value 10 000 dated 2026-12-16 was valid at 11:00 Berlin on 17 Dec -> premium 5 %
    with factory.begin() as s:
        s.add(
            models.MarketValueDaily(
                player_id="1", day=date(2026, 12, 16), market_value=10_000, change_day=0
            )
        )
    with factory() as s:
        r = bid_premiums(s)
        assert r["usable"] == 1 and round(r["median"], 4) == 0.05


def test_review_writes_outcomes_and_performance_is_per_user(env):
    from kb.pipeline.review import review

    _, factory = env
    day = date.today() - timedelta(days=1)
    with factory.begin() as s:
        s.add(models.MarketValueDaily(player_id="1", day=day, market_value=100, change_day=0))
        s.add(
            models.Recommendation(
                day=day,
                action="sell",
                player_id="1",
                manager_id=ME,
                rationale="r",
                payload={"as_of": day.isoformat()},
            )
        )
    with factory() as s:
        pass
    with factory.begin() as s:
        s.query(models.MarketValueDaily).filter_by(player_id="1", day=date.today()).update(
            {"market_value": 90}
        )
    with factory.begin() as s:
        assert review(s) == 1
    with factory.begin() as s:
        assert review(s) == 0  # nothing new the second time
    c = make_client(env)
    c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw"})
    perf = c.get("/api/performance").json()
    assert perf["1"]["sell"] == {"n": 1, "right": 1, "money": 10}


def _plan_setup(factory):
    now = datetime.now(UTC)
    with factory.begin() as s:
        s.add(models.MyBudget(manager_id=ME, fetched_at=now, budget=0))
        for h, v in ((1, -0.05), (3, -0.20)):
            s.add(
                models.Prediction(
                    model_version="baseline-momentum-v2",
                    player_id="1",
                    made_on=date.today(),
                    target="market_value_pct",
                    horizon_days=h,
                    value=v,
                )
            )
        s.query(models.SquadSnapshot).update({"market_value": 5_000_000})


def test_dry_run_logs_once_and_the_switches_never_allow_real_trading(env):
    from kb.trading.dryrun import run_dry_run

    _, factory = env
    c = make_client(env)
    c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw"})
    _plan_setup(factory)
    with factory.begin() as s:
        assert run_dry_run(s) == {ME: 1}  # sell the falling player
    with factory.begin() as s:
        assert run_dry_run(s) == {ME: 0}  # nothing is logged twice
    r = c.get("/api/trading").json()
    assert [(a["kind"], a["name"], a["amount"]) for a in r["actions"]] == [
        ("sell", "A B", 5_000_000)
    ]
    assert r["mode"] == "dry_run" and "your own switch is off" in r["blockers"]
    assert (
        c.post("/api/trading/enabled", json={"enabled": True}).status_code == 400
    )  # risk not accepted
    on = c.post("/api/trading/enabled", json={"enabled": True, "accept_risk": True}).json()
    assert on["auto_trade_enabled"] and on["blockers"]  # still blocked: DRY_RUN, not verified
    paused = c.post("/api/trading/pause", json={"paused": True}).json()
    assert paused["paused"] and "trading is paused for everyone" in paused["blockers"]
    with factory() as s:
        row = s.scalar(select(models.TradeAction))
        assert row.mode == "dry_run" and row.status == "planned"


class FakeKickbase:
    """Records what would be sent. `fail` raises an unclear outcome."""

    def __init__(self, value=5_000_000, fail=False):
        self.sent, self.value, self.fail = [], value, fail

    def login(self):
        pass

    def close(self):
        pass

    def market(self):
        return {"it": [], "mvud": "2099-01-01T21:00:00Z", "day": 1, "sn": "x"}

    def budget(self):
        return {"b": 0}

    def squad(self, manager_id):
        player = {"pi": "1", "pn": "B", "tid": "9", "pos": 3, "st": 0, "mv": self.value}
        return {"u": manager_id, "unm": "me", "it": [player]}

    def sell_to_kickbase(self, player_id):
        from kb.collectors.kickbase_client import KickbaseUnknownOutcome

        self.sent.append(("sell", player_id))
        if self.fail:
            raise KickbaseUnknownOutcome("timeout")
        return {}


def _live_setup(env, *, verified=True):
    from kb.trading import switches
    from kb.trading.dryrun import run_dry_run

    _, factory = env
    c = make_client(env)
    c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw"})
    c.post("/api/trading/enabled", json={"enabled": True, "accept_risk": True})
    _plan_setup(factory)
    with factory.begin() as s:
        run_dry_run(s)
        if verified:
            switches.set_verified(s, "sell", True)
    live = Settings(
        dry_run=False, kickbase_email="me@x.de", kickbase_password="pw", kickbase_league_id="1"
    )
    return factory, live


def _run(factory, settings, fake):
    from kb.trading.executor import execute_user

    return execute_user(factory, settings, ME, make_client=lambda *_: fake)


def test_live_trade_is_sent_exactly_once_and_only_when_everything_allows_it(env):
    factory, live = _live_setup(env)
    fake = FakeKickbase()
    assert _run(factory, live.model_copy(update={"dry_run": True}), fake) == {} and fake.sent == []
    assert _run(factory, live, fake)["done"] == 1
    assert _run(factory, live, fake)["done"] == 0  # never a second time
    assert fake.sent == [("sell", "1")]
    with factory() as s:
        row = s.scalar(select(models.TradeAction))
        assert (row.status, row.mode) == ("done", "live")


def test_nothing_is_sent_for_unverified_kinds_or_when_stopped(env):
    from kb.trading import switches

    factory, live = _live_setup(env, verified=False)
    fake = FakeKickbase()
    assert _run(factory, live, fake) == {}
    with factory.begin() as s:
        switches.set_verified(s, "buy", True)  # sales are still not verified
    assert _run(factory, live, fake)["done"] == 0
    with factory.begin() as s:
        switches.set_verified(s, "sell", True)
        switches.set_paused(s, True, ME)
    assert _run(factory, live, fake) == {} and fake.sent == []


def test_a_dropped_value_is_skipped_and_an_unclear_result_turns_the_switch_off(env):
    factory, live = _live_setup(env)
    cheap = FakeKickbase(value=1_000_000)
    assert _run(factory, live, cheap)["skipped"] == 1 and cheap.sent == []
    with factory.begin() as s:
        s.query(models.TradeAction).update({"status": "planned"})
    broken = FakeKickbase(fail=True)
    assert _run(factory, live, broken)["unknown"] == 1
    with factory() as s:
        assert s.get(models.AppUser, ME).auto_trade_enabled is False
        assert s.scalar(select(models.TradeAction)).status == "unknown"
    assert _run(factory, live, broken) == {} and len(broken.sent) == 1


def test_trading_routes_need_login(env):
    c = make_client(env)
    assert c.get("/api/trading").status_code == 401
    assert c.post("/api/trading/enabled", json={"enabled": True}).status_code == 401
    assert c.post("/api/trading/pause", json={"paused": True}).status_code == 401


def test_budget_refresh_flags_a_rejected_password_and_stops(env):
    from kb.pipeline.budgets import refresh_user_budgets

    _, factory = env
    enc = Fernet(KEY.encode()).encrypt(b"old-password").decode()
    with factory.begin() as s:
        s.add(
            models.AppUser(
                manager_id="5",
                kickbase_email="o@x.de",
                credentials_enc=enc,
                consent_store_credentials=True,
            )
        )
    calls = []
    login = _stub_login({"o@x.de": ("new-password", "5", "Other")})

    def make(email, pw):
        calls.append(email)

        class Client:
            def login(self):
                login(email, pw)

            def close(self):
                pass

        return Client()

    settings = Settings(app_encryption_key=KEY, kickbase_league_id="1", kickbase_email="me@x.de")
    assert refresh_user_budgets(factory, settings, make_client=make) == {"5": "rejected"}
    assert refresh_user_budgets(factory, settings, make_client=make) == {}  # not tried again
    assert calls == ["o@x.de"]


def test_bids_already_sent_count_against_the_budget(env):
    from datetime import timedelta as td

    from kb.trading import switches
    from kb.trading.late_bids import run_late_bids

    factory, live = _live_setup(env)
    now = datetime.now(UTC)
    offer = {
        "i": "2",
        "n": "B",
        "tid": "9",
        "pos": 3,
        "st": 0,
        "mvt": 1,
        "tfhmvt": 0,
        "mv": 600,
        "prc": 600,
        "exs": 3600,
    }

    class Market(FakeKickbase):
        def market(self):
            mine = {pid: {"uop": 600, "uoid": "me"} for _, pid in self.sent}
            return {
                "it": [{**o, **mine.get(o["i"], {})} for o in (offer, {**offer, "i": "3"})],
                "mvud": "2099-01-01T21:00:00Z",
                "day": 1,
                "sn": "x",
            }

        def budget(self):
            return {"b": 1000}

        def place_bid(self, player_id, price):
            self.sent.append(("buy", player_id))
            return {}

    end = (now + td(seconds=100)).isoformat()  # both offers end soon: the bids are due
    with factory.begin() as s:
        s.query(models.TradeAction).delete()
        switches.set_verified(s, "buy", True)
        s.add(  # close to a matchday: no debt allowed
            models.Fixture(
                match_id="soon",
                season="2026/2027",
                matchday=99,
                home_id="9",
                away_id="8",
                kickoff=now + td(days=1),
            )
        )
        for pid in ("2", "3"):
            s.add(
                models.TradeAction(
                    day=now.date(),
                    manager_id=ME,
                    kind="buy",
                    player_id=pid,
                    amount=600,
                    expected_gain=1,
                    mode="dry_run",
                    status="planned",
                    details={
                        "planned_at": now.isoformat(),
                        "expires_at": end,
                        "price": 600,
                        "budget_after_plan": 100,
                    },
                )
            )
    fake = Market()
    result = run_late_bids(factory, live, now=now, make_client=lambda *_: fake)
    assert [pid for _, pid in fake.sent] == ["2"]  # the second one no longer fits
    assert sorted(result.values()) == ["done", "passed"]  # 1000 covers only one


class FakeSquad(FakeKickbase):
    """13 players: the two midfielders on the bench are fit, one starter is injured."""

    def __init__(self, size=13):
        super().__init__()
        self.size, self.lineups = size, []

    def squad(self, manager_id):
        positions = [1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 3, 3][: self.size]
        items = []
        for n, pos in enumerate(positions):
            item = {
                "pi": str(100 + n),
                "pn": f"p{n}",
                "tid": "9",
                "pos": pos,
                "st": 1 if n == 5 else 0,
                "mv": 1,
            }
            if n < 11:
                item["lo"] = n
            items.append(item)
        return {"u": manager_id, "unm": "me", "it": items}

    def set_lineup(self, formation, player_ids):
        self.lineups.append((formation, player_ids))


def _lineup_setup(env, *, verified=True):
    from kb.trading import switches

    _, factory = env
    c = make_client(env)
    c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw"})
    assert c.post("/api/trading/lineup", json={"enabled": True}).status_code == 400  # risk first
    on = c.post("/api/trading/lineup", json={"enabled": True, "accept_risk": True}).json()
    assert on["auto_lineup_enabled"] and on["auto_trade_enabled"] is False  # separate switches
    today = date.today()
    with factory.begin() as s:
        for n in range(13):
            s.add(
                models.Player(
                    id=str(100 + n),
                    first_name="",
                    last_name=f"p{n}",
                    team_id="9",
                    position=3,
                    status=0,
                )
            )
        s.flush()
        for n in range(13):
            s.add(
                models.Prediction(
                    model_version="baseline-points-v1",
                    player_id=str(100 + n),
                    made_on=today,
                    target="points_next_game",
                    horizon_days=3,
                    value=10.0 + n,
                )
            )
        if verified:
            switches.set_verified(s, "lineup", True)
    live = Settings(
        dry_run=False, kickbase_email="me@x.de", kickbase_password="pw", kickbase_league_id="1"
    )
    return factory, live


def test_lineup_is_set_once_per_matchday_and_only_when_allowed(env):
    from kb.trading.lineup_exec import set_lineup_for

    factory, live = _lineup_setup(env)
    lock = datetime.now(UTC)
    fake = FakeSquad()
    call = lambda settings: set_lineup_for(factory, settings, ME, lock, make_client=lambda *_: fake)
    assert call(live.model_copy(update={"dry_run": True})) == "off" and fake.lineups == []
    assert call(live) == "set"
    assert call(live) == "already" and len(fake.lineups) == 1
    formation, ids = fake.lineups[0]
    assert (
        len(ids) == 11 and ids[0] == "100" and "105" not in ids
    )  # goalkeeper first, injured left out
    assert formation.count("-") == 2


def test_lineup_needs_a_test_and_eleven_players(env):
    from kb.trading.lineup_exec import set_lineup_for

    factory, live = _lineup_setup(env, verified=False)
    lock = datetime.now(UTC)
    fake = FakeSquad()
    assert set_lineup_for(factory, live, ME, lock, make_client=lambda *_: fake) == "off"
    from kb.trading import switches

    with factory.begin() as s:
        switches.set_verified(s, "lineup", True)
    small = FakeSquad(size=10)
    assert set_lineup_for(factory, live, ME, lock, make_client=lambda *_: small) == "incomplete"
    assert small.lineups == []


def test_lineups_only_run_shortly_before_a_matchday(env):
    from datetime import timedelta as td

    from kb.trading.lineup_exec import run_lineups

    _, factory = env
    with factory.begin() as s:
        s.add(
            models.Fixture(
                match_id="m",
                season="s",
                matchday=1,
                home_id="1",
                away_id="2",
                kickoff=datetime.now(UTC) + td(days=3),
            )
        )
    assert run_lineups(factory, Settings(dry_run=False, kickbase_league_id="1")) == {}


def test_a_suggestion_that_disappears_from_the_plan_is_never_sent(env):
    from kb.trading.dryrun import run_dry_run

    factory, live = _live_setup(env)  # plans the sale of player 1
    with factory.begin() as s:
        s.query(models.Prediction).filter_by(player_id="1").update(
            {"value": 0.05}
        )  # now rising: keep
    with factory.begin() as s:
        run_dry_run(s)
    with factory() as s:
        assert s.scalar(select(models.TradeAction)).status == "dropped"
    fake = FakeKickbase()
    assert _run(factory, live, fake)["done"] == 0 and fake.sent == []
    with factory.begin() as s:
        s.query(models.Prediction).filter_by(player_id="1").update(
            {"value": -0.20}
        )  # falling again
    with factory.begin() as s:
        run_dry_run(s)
    with factory() as s:
        assert s.scalar(select(models.TradeAction)).status == "planned"


def test_a_skipped_action_is_planned_again_but_a_sent_or_failed_one_is_not(env):
    from kb.trading.dryrun import run_dry_run

    factory, _ = _live_setup(env)
    for before, after in (
        ("skipped", "planned"),
        ("done", "done"),
        ("failed", "failed"),
        ("unknown", "unknown"),
    ):
        with factory.begin() as s:
            s.query(models.TradeAction).update({"status": before})
        with factory.begin() as s:
            run_dry_run(s)
        with factory() as s:
            assert s.scalar(select(models.TradeAction)).status == after, before


M = 1_000_000


class OfferMarket(FakeKickbase):
    """Market with offers on players 7 and 8; `bids` are the offers Kickbase shows as ours."""

    def __init__(self, bids):
        super().__init__()
        self.bids = dict(bids)

    def market(self):
        items = []
        for pid in ("7", "8"):
            item = {
                "i": pid,
                "n": "x",
                "tid": "9",
                "pos": 3,
                "st": 0,
                "mvt": 1,
                "tfhmvt": 0,
                "mv": 10 * M,
                "prc": 10 * M,
                "exs": 3600,
            }
            if pid in self.bids:
                item |= {"uop": self.bids[pid], "uoid": "me"}
            items.append(item)
        return {"it": items, "mvud": "2099-01-01T21:00:00Z", "day": 1, "sn": "x"}

    def budget(self):
        return {"b": 12 * M}

    def place_bid(self, player_id, price):
        self.sent.append(("buy", player_id))
        self.bids[player_id] = price
        return {}

    def withdraw_bid(self, player_id, offer_id):
        self.sent.append(("withdraw", player_id))
        self.bids.pop(player_id, None)
        return {}


def _open_bid_setup(env, *, forecast_7, forecast_8):
    """We have an open bid of 10.3 M on player 7; player 8 is also on the market. Budget 12 M."""
    from datetime import timedelta as td

    from kb.trading import switches

    _, factory = env
    c = make_client(env)
    c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw"})
    c.post("/api/trading/enabled", json={"enabled": True, "accept_risk": True})
    now = datetime.now(UTC)
    with factory.begin() as s:
        s.query(models.MarketListing).delete()
        s.add(models.MyBudget(manager_id=ME, fetched_at=now + td(seconds=5), budget=12 * M))
        for pid, f in (("7", forecast_7), ("8", forecast_8)):
            s.add(
                models.Player(
                    id=pid, first_name="", last_name=f"p{pid}", team_id="9", position=3, status=0
                )
            )
            s.flush()
            s.add(
                models.MarketListing(
                    fetched_at=now,
                    player_id=pid,
                    price=10 * M,
                    market_value=10 * M,
                    expires_at=now + td(hours=5),
                )
            )
            for h in (1, 3):
                s.add(
                    models.Prediction(
                        model_version="baseline-momentum-v2",
                        player_id=pid,
                        made_on=date.today(),
                        target="market_value_pct",
                        horizon_days=h,
                        value=f,
                    )
                )
        s.add(
            models.TradeAction(
                day=now.date(),
                manager_id=ME,
                kind="buy",
                player_id="7",
                amount=10_300_000,
                expected_gain=1,
                mode="live",
                status="done",
                details={"expires_at": (now + td(hours=5)).isoformat()},
            )
        )
        for kind in ("buy", "sell"):
            switches.set_verified(s, kind, True)
    live = Settings(
        dry_run=False, kickbase_email="me@x.de", kickbase_password="pw", kickbase_league_id="1"
    )
    return factory, live


def _planned(factory):
    from kb.trading.dryrun import run_dry_run

    with factory.begin() as s:
        run_dry_run(s)
    with factory() as s:
        rows = s.scalars(select(models.TradeAction).where(models.TradeAction.status == "planned"))
        return sorted((r.kind, r.player_id) for r in rows if r.kind != "sell")


def test_open_bid_is_withdrawn_when_the_player_starts_falling(env):
    factory, live = _open_bid_setup(env, forecast_7=-0.10, forecast_8=-0.10)
    assert _planned(factory) == [("withdraw", "7")]
    fake = OfferMarket({"7": 10_300_000})
    assert _run(factory, live, fake)["done"] == 1
    assert fake.sent == [("withdraw", "7")] and fake.bids == {}
    with factory() as s:
        status = s.scalar(select(models.TradeAction.status).where(models.TradeAction.kind == "buy"))
        assert status == "withdrawn"
    assert _planned(factory) == []  # no flip-flop: not bid again


def test_open_bid_is_kept_against_an_equal_offer_and_swapped_for_a_clearly_better_one(env):
    factory, _ = _open_bid_setup(env, forecast_7=0.10, forecast_8=0.10)
    assert _planned(factory) == []  # equally good: keep the bid, only one of the two is affordable
    with factory.begin() as s:
        s.query(models.Prediction).filter_by(player_id="8").update({"value": 0.20})
    assert _planned(factory) == [("buy", "8"), ("withdraw", "7")]


def test_withdrawal_is_sent_the_new_bid_waits_and_a_bid_changed_by_hand_is_left_alone(env):
    factory, live = _open_bid_setup(env, forecast_7=0.10, forecast_8=0.20)
    _planned(factory)
    fake = OfferMarket({"7": 10_300_000})
    assert _run(factory, live, fake)["done"] == 1
    assert fake.sent == [("withdraw", "7")]  # the bid on player 8 waits for the end of its offer

    with factory.begin() as s:
        s.query(models.TradeAction).filter_by(kind="withdraw").update({"status": "planned"})
    by_hand = OfferMarket({"7": 9_000_000})
    assert _run(factory, live, by_hand)["skipped"] >= 1
    assert by_hand.bids == {"7": 9_000_000} and ("withdraw", "7") not in by_hand.sent


def test_a_new_squad_snapshot_drops_sold_players(env):
    from kb.collectors.models import Squad
    from kb.storage import repo

    _, factory = env

    def squad(*ids):
        players = [{"pi": i, "pn": i, "tid": "9", "pos": 3, "st": 0, "mv": 1} for i in ids]
        return Squad.model_validate({"u": ME, "unm": "me", "it": players})

    today = date.today()
    with factory.begin() as s:
        repo.save_squad(s, squad("20", "21"), today)
    with factory.begin() as s:
        repo.save_squad(s, squad("21"), today)  # "20" was sold in between
    with factory() as s:
        ids = s.scalars(
            select(models.SquadSnapshot.player_id).where(
                models.SquadSnapshot.manager_id == ME, models.SquadSnapshot.snapshot_date == today
            )
        )
        assert sorted(ids) == ["21"]


def test_match_events_load_played_games_newest_first_within_the_limit(env):
    from datetime import timedelta as td

    from kb.pipeline.events import load_match_events

    _, factory = env
    now = datetime.now(UTC)
    with factory.begin() as s:
        for day, played in ((1, 40), (2, None), (3, 70)):
            s.add(
                models.Fixture(
                    match_id=f"m{day}",
                    season="2026/2027",
                    matchday=day,
                    home_id="1",
                    away_id="2",
                    kickoff=now - td(days=30 - day),
                )
            )
            s.flush()
            s.add(models.MatchPerformance(player_id="1", match_id=f"m{day}", points=played))

    class Client:
        def __init__(self):
            self.calls = []

        def competition_id(self):
            return "4"

        def event_types(self):
            return {"it": [{"i": 7, "ti": "Ball intercepted"}]}

        def player_center(self, competition, player_id, matchday):
            self.calls.append(matchday)
            return {"mi": "x", "p": 15, "events": [{"eti": 7, "p": 15, "mt": 3}]}

    client = Client()
    assert load_match_events(client, factory, limit=1) == {"loaded": 1, "failed": 0, "remaining": 1}
    assert load_match_events(client, factory, limit=10)["loaded"] == 1
    assert client.calls == [3, 1]  # newest first, the game not played is skipped
    assert load_match_events(client, factory) == {"loaded": 0, "remaining": 0}
    with factory() as s:
        row = s.get(models.MatchEvent, ("1", "2026/2027", 3))
        assert row.events == [[7, 15, 3]] and s.get(models.EventType, 7).name == "Ball intercepted"


def test_wealth_is_the_last_budget_of_a_day_plus_the_squad_value(env):
    from datetime import time

    _, factory = env
    today = date.today()

    def at(days_ago, hour):
        return datetime.combine(today - timedelta(days=days_ago), time(hour), tzinfo=UTC)

    with factory.begin() as s:
        for days_ago, value in ((4, 90), (3, 100), (2, 110), (1, 120)):
            s.add(
                models.SquadSnapshot(
                    snapshot_date=today - timedelta(days=days_ago),
                    manager_id=ME,
                    player_id="1",
                    market_value=value,
                )
            )
        s.add(
            models.SquadSnapshot(
                snapshot_date=today - timedelta(days=3),
                manager_id="5",
                player_id="1",
                market_value=999,
            )
        )
        s.add_all(
            [
                models.MyBudget(manager_id=ME, fetched_at=at(3, 8), budget=5),
                models.MyBudget(manager_id=ME, fetched_at=at(3, 21), budget=7),  # last of that day
                models.MyBudget(manager_id=ME, fetched_at=at(1, 12), budget=-20),
                models.MyBudget(manager_id="5", fetched_at=at(2, 12), budget=1000),
            ]
        )
    c = make_client(env)
    assert c.get("/api/wealth").status_code == 401
    c.post("/api/auth/login", json={"email": "me@x.de", "password": "pw"})  # reads today's budget
    series = c.get("/api/wealth").json()["series"]
    # four days ago there was no budget reading yet; two days ago uses the one from the day before
    assert [(p["budget"], p["squad_value"], p["wealth"]) for p in series] == [
        (7, 100, 107),
        (7, 110, 117),
        (-20, 120, 100),
        (5_000_000, 10, 5_000_010),
    ]
    assert series[0]["day"] == (today - timedelta(days=3)).isoformat() and series[0]["players"] == 1
