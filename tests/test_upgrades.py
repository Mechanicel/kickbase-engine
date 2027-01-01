from dataclasses import replace
from datetime import UTC, datetime

from kb.trading.dryrun import upgrade_actions
from kb.trading.planner import FILL, FREE, Action, Holding, Limits, Offer, Plan
from kb.trading.upgrades import replaced_sales, upgrade_bids

M = 1_000_000
LIMITS = Limits()
DEADLINE = datetime(2027, 1, 14, 18, 30, tzinfo=UTC)
EARLY = "2027-01-13T12:00:00+00:00"
LATE = "2027-01-15T10:00:00+00:00"


def squad():
    positions = [1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4]
    return [Holding(f"p{i}", f"p{i}", pos, 10 * M, 0.0, 50.0) for i, pos in enumerate(positions)]


def offer(pid="star", pos=3, points=120.0, price=5 * M, expires_at=EARLY, **kw):
    return Offer(pid, pid, pos, price, price, 0.0, points, expires_at, **kw)


def bids(sq, offers, cash=20 * M, **kw):
    kw = {"open_upgrades": 0, "taken": set(), "debt_deadline": DEADLINE, **kw}
    return upgrade_bids(sq, offers, cash=cash, limits=LIMITS, **kw)


def test_bids_for_a_clear_upgrade_and_names_who_would_drop_out():
    got = bids(squad(), [offer()])
    assert [(a.kind, a.player_id) for a in got] == [("buy", "star")]
    assert got[0].details["replaces"].startswith("p") and got[0].details["points_gain"] == 70
    assert got[0].details["budget_after_plan"] == 15 * M


def test_no_upgrade_without_clear_gain_time_or_slot():
    assert bids(squad(), [offer(points=60)]) == []  # only +10 points
    assert bids(squad(), [offer(before_lock=False)]) == []
    assert bids(squad(), [offer()], open_upgrades=2) == []
    assert bids(squad()[:-1], [offer(pos=4)]) == []  # fills a gap: the planner's job


def test_may_go_below_zero_if_the_sale_of_the_replaced_player_covers_it():
    got = bids(squad(), [offer()], cash=1 * M)  # replaced player is worth 10M
    assert [a.player_id for a in got] == ["star"]
    assert got[0].details["budget_after_plan"] == -4 * M


def test_no_debt_if_the_sale_does_not_cover_it_or_comes_too_late():
    assert bids(squad(), [offer(price=12 * M)], cash=1 * M) == []  # 95% of 10M + 1M < 12M
    assert bids(squad(), [offer(expires_at=LATE)], cash=1 * M) == []
    assert bids(squad(), [offer()], cash=1 * M, debt_deadline=None) == []
    assert len(bids(squad(), [offer(expires_at=LATE)], cash=5 * M)) == 1  # paid in cash: fine


def test_a_sale_covers_only_one_bid():
    offers = [offer("a", price=9 * M), offer("b", points=110.0, price=9 * M)]
    got = bids(squad(), offers, cash=0)
    assert [a.player_id for a in got] == ["a", "b"]  # two bids, two different replaced players
    assert len({a.details["replaces"] for a in got}) == 2
    assert got[1].details["budget_after_plan"] == -18 * M


def bench(pid="bench", pred3=0.02, points=10.0, pos=3):
    return Holding(pid, pid, pos, 10 * M, pred3, points)


def test_in_a_full_squad_a_bench_player_makes_room_and_is_sold_before_the_bid():
    full = Limits(max_squad=12)
    sq = [*squad(), bench()]  # 12 of 12
    sale, bid = upgrade_bids(
        sq, [offer()], cash=1 * M, open_upgrades=0, taken=set(), limits=full, debt_deadline=DEADLINE
    )
    assert (sale.kind, sale.player_id) == ("sell", "bench")
    assert sale.details["for_bid"] == "star" and sale.details["for_upgrade"]
    assert (bid.kind, bid.player_id, bid.details["needs_sale"]) == ("buy", "star", "bench")
    assert bid.details["replaces"].startswith(
        "p"
    )  # the one that drops out of the eleven stays for now
    assert bid.details["budget_after_plan"] == 1 * M + 9.5 * M - 5 * M  # the sale pays for the bid


def test_the_bench_player_expected_to_gain_the_least_goes_and_nobody_the_team_needs():
    full = Limits(max_squad=13)
    riser, flat = bench("riser", pred3=0.10), bench("flat", pred3=0.0)
    got = bids([*squad(), riser, flat], [offer()], cash=20 * M)  # 13 of 16: room, nobody is sold
    assert [a.kind for a in got] == ["buy"]
    kw = {
        "cash": 20 * M,
        "open_upgrades": 0,
        "taken": set(),
        "limits": full,
        "debt_deadline": DEADLINE,
    }
    got = upgrade_bids([*squad(), riser, flat], [offer()], **kw)
    assert [(a.kind, a.player_id) for a in got] == [("sell", "flat"), ("buy", "star")]
    # a full squad of exactly eleven has nobody to spare: no bid
    assert upgrade_bids(squad(), [offer()], **{**kw, "limits": Limits(max_squad=11)}) == []
    # a player that is not ours yet (an open bid counted as won) cannot make room
    assert (
        upgrade_bids(
            [*squad(), flat],
            [offer()],
            **{**kw, "limits": Limits(max_squad=12), "owned": {h.player_id for h in squad()}},
        )
        == []
    )


def test_the_second_bid_needs_room_once_the_first_has_taken_the_last_place():
    kw = {"cash": 20 * M, "open_upgrades": 0, "taken": set(), "debt_deadline": DEADLINE}
    offers = [offer("a"), offer("b", points=110.0)]
    got = upgrade_bids([*squad(), bench()], offers, limits=Limits(max_squad=13), **kw)  # 12 of 13
    assert [(a.kind, a.player_id) for a in got] == [("buy", "a"), ("sell", "bench"), ("buy", "b")]
    assert "needs_sale" not in got[0].details and got[2].details["needs_sale"] == "bench"


def test_sells_the_replaced_player_only_once_the_new_one_is_there():
    new = Holding("star", "star", 3, 5 * M, 0.0, 120.0)
    swaps = [("star", "p5")]
    assert replaced_sales(squad(), swaps, limits=LIMITS) == []  # not arrived yet
    weak = [replace(h, points=10.0) if h.player_id == "p5" else h for h in squad()]
    got = replaced_sales([*weak, new], swaps, limits=LIMITS)
    assert [(a.kind, a.player_id) for a in got] == [("sell", "p5")]


def test_keeps_the_replaced_player_if_still_needed():
    new = Holding("star", "star", 3, 5 * M, 0.0, 120.0)
    injured = [replace(h, fit=False) if h.player_id == "p6" else h for h in squad()]
    assert replaced_sales([*injured, new], [("star", "p5")], limits=LIMITS) == []


def info(**kw):
    base = {
        "squad": squad(),
        "offers": [offer()],
        "phase": FILL,
        "swaps": [],
        "upgrade_open": {},
        "unfit": set(),
        "open_bids": {},
        "cash": 1 * M,
        "covered": 0,
        "debt_deadline": DEADLINE,
    }
    return {**base, **kw}


def plan(actions=()):
    return Plan(list(actions), 0, 11, True, "")


def test_no_upgrade_bids_far_from_the_matchday():
    assert upgrade_actions(info(phase=FREE), plan(), [], LIMITS) == []
    assert [a.player_id for a in upgrade_actions(info(), plan(), [], LIMITS)] == ["star"]


def test_planner_bids_and_open_upgrade_bids_count_towards_a_full_squad():
    twelve = Limits(max_squad=12)
    crowded = info(squad=[*squad(), bench()], cash=20 * M)  # 12 of 12
    got = upgrade_actions(crowded, plan(), [], twelve)
    assert [(a.kind, a.player_id) for a in got] == [("sell", "bench"), ("buy", "star")]
    roomy = info(cash=20 * M)  # 11 of 12, but the planner's bid may take the last place
    spent = Action("buy", "x", "x", 1 * M, 0.0)
    assert upgrade_actions(roomy, plan([spent]), [spent], twelve) == [spent]  # nobody to spare


def test_planner_bids_count_and_a_promised_player_is_not_sold_twice():
    spent = Action("buy", "x", "x", 8 * M, 0.0)
    assert upgrade_actions(info(), plan([spent]), [spent], LIMITS) == [spent]  # 1M-8M+9.5M < 5M
    details = {"replaces": "p5", "position": 3, "price": 5 * M, "points": 120.0}
    running = info(swaps=[("star", details)], upgrade_open={"star": 5 * M}, offers=[])
    sale = Action("sell", "p5", "p5", 10 * M, 0.0)
    assert upgrade_actions(running, plan([sale]), [sale], LIMITS) == []
