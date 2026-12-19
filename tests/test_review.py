from datetime import UTC, date, datetime, timedelta

import pytest

from kb.pipeline.review import evaluate, summarize

D = date(2026, 12, 10)
MADE = datetime(2026, 12, 10, 21, 40, tzinfo=UTC)


def values(*vals):
    return {D + timedelta(days=i): v for i, v in enumerate(vals)}


def test_fills_horizons_step_by_step():
    buy = {"bid": 1_030_000}
    only_day_one = evaluate("buy", D, buy, values(1_000_000, 1_020_000), [], MADE)
    assert only_day_one["d1"]["right"] and "d3" not in only_day_one
    full = evaluate("buy", D, buy, values(1_000_000, 1_020_000, 1_030_000, 1_080_000), [], MADE)
    assert full["d3"]["change"] == pytest.approx(0.08) and full["d3"]["net_gain"] == 50_000
    assert evaluate("buy", D, buy, {}, [], MADE) == {"as_of": "2026-12-10"}  # no value history yet


def test_sell_counts_the_avoided_loss():
    out = evaluate("sell", D, {}, values(1_000_000, 970_000, 940_000, 900_000), [], MADE)
    assert out["d1"]["right"] and out["d3"]["avoided_loss"] == 100_000


def test_bid_is_compared_with_the_next_purchase_inside_the_offer_window():
    payload = {"bid": 1_030_000, "expires_at": (MADE + timedelta(hours=10)).isoformat()}
    buys = [
        (MADE - timedelta(hours=1), 900_000, "earlier"),  # before the suggestion
        (MADE + timedelta(hours=9), 1_050_000, "rival"),
        (MADE + timedelta(days=3), 800_000, "much later"),
    ]
    out = evaluate("buy", D, payload, values(1_000_000), buys, MADE)
    assert out["market"] == {"bought_for": 1_050_000, "buyer": "rival", "bid_would_have_won": False}
    assert "market" not in evaluate("buy", D, payload, values(1_000_000), buys[:1], MADE)


def test_summary_counts_hits_and_money():
    rows = [
        ("buy", {"d1": {"right": True, "net_gain": 100}, "market": {"bid_would_have_won": True}}),
        ("buy", {"d1": {"right": False, "net_gain": -40}}),
        ("sell", {"d1": {"right": True, "avoided_loss": 30}}),
        ("buy", None),
    ]
    s = summarize(rows, 1)
    assert s["buy"] == {"n": 2, "right": 1, "money": 60}
    assert s["sell"] == {"n": 1, "right": 1, "money": 30}
    assert s["bids"] == {"contested": 1, "would_have_won": 1}
    assert summarize(rows, 3)["buy"]["n"] == 0
