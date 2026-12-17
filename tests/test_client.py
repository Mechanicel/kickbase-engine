import httpx
import pytest

from kb.collectors.kickbase_client import KickbaseAuthError, KickbaseClient
from kb.collectors.models import Market, MarketValueHistory

LOGIN = {"tkn": "t0k", "tknex": "2099-01-01T00:00:00Z"}
MARKET = {
    "it": [
        {
            "i": "1",
            "fn": "A",
            "n": "B",
            "tid": "9",
            "pos": 3,
            "st": 0,
            "mvt": 1,
            "tfhmvt": 10,
            "mv": 1000,
            "prc": 1000,
            "exs": 60,
            "ofc": 0,
            "prob": 4,
            "extra": "ignoriert",
        }
    ],
    "mvud": "2026-12-17T21:00:00Z",
    "day": 13,
    "sn": "26/27",
}


def client(handler):
    return KickbaseClient(
        "a@b.de", "pw", "42", min_interval=0, transport=httpx.MockTransport(handler)
    )


def test_login_uses_tkn_and_bearer():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.path, req.headers.get("authorization")))
        if req.url.path == "/v4/user/login":
            return httpx.Response(200, json=LOGIN)
        return httpx.Response(200, json=MARKET)

    with client(handler) as c:
        m = Market.model_validate(c.market())
    assert seen[1] == ("/v4/leagues/42/market", "Bearer t0k")
    assert m.items[0].last_name == "B" and m.items[0].mv_change_day == 10


def test_login_denied_raises_without_retry():
    calls = []

    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(401, json={"err": 1})

    with client(handler) as c, pytest.raises(KickbaseAuthError):
        c.market()
    assert calls == ["/v4/user/login"]


def test_relogin_once_on_401():
    state = {"logins": 0, "market": 0}

    def handler(req):
        if req.url.path == "/v4/user/login":
            state["logins"] += 1
            return httpx.Response(200, json=LOGIN)
        state["market"] += 1
        return httpx.Response(401) if state["market"] == 1 else httpx.Response(200, json=MARKET)

    with client(handler) as c:
        c.market()
    assert state == {"logins": 2, "market": 2}


def test_retry_on_429(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    n = {"i": 0}

    def handler(req):
        if req.url.path == "/v4/user/login":
            return httpx.Response(200, json=LOGIN)
        n["i"] += 1
        return httpx.Response(429) if n["i"] == 1 else httpx.Response(200, json=MARKET)

    with client(handler) as c:
        c.market()
    assert n["i"] == 2


def test_raw_hook_gets_unchanged_json():
    got = []

    def handler(req):
        return httpx.Response(200, json=LOGIN if "login" in req.url.path else MARKET)

    c = KickbaseClient(
        "a",
        "b",
        "42",
        min_interval=0,
        transport=httpx.MockTransport(handler),
        on_response=lambda p, q, s, d: got.append((p, s, d)),
    )
    with c:
        c.market()
    assert got == [("/v4/leagues/42/market", 200, MARKET)]


def test_market_value_history_days_since_epoch():
    h = MarketValueHistory.parse({"it": [{"dt": 20803, "mv": 5.0}], "lmv": 1.0, "hmv": 9.0})
    assert str(h.points[0].day) == "2026-12-16"


def test_values_updated_detection():
    from datetime import UTC, datetime

    from kb.pipeline.collect import values_updated

    def mk(next_update):
        return Market.model_validate({**MARKET, "mvud": next_update})

    now = datetime(2026, 12, 17, 21, 30, tzinfo=UTC)
    assert values_updated(
        mk("2026-12-18T21:00:00Z"), now=now
    )  # next update tomorrow -> today's is done
    assert not values_updated(mk("2026-12-17T21:00:00Z"), now=now)  # not adjusted yet


def test_recent_kickoff_window():
    from datetime import UTC, datetime, timedelta

    from kb.pipeline.collect import recent_kickoff

    now = datetime(2026, 12, 20, 7, 0, tzinfo=UTC)
    assert recent_kickoff([now - timedelta(hours=14)], now=now)
    assert not recent_kickoff([now - timedelta(hours=1)], now=now)  # may still be running
    assert not recent_kickoff([now - timedelta(hours=80)], now=now)
    assert not recent_kickoff([], now=now)
