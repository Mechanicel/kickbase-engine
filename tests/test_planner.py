from kb.trading.planner import Holding, Limits, Offer, plan_trades

M = 1_000_000


def H(pid, value, pred3, pos=3, points=50):
    return Holding(pid, pid, pos, value, pred3, points)


def O(pid, price, pred3, pos=3, points=50):
    return Offer(pid, pid, pos, price, int(price * 1.02), pred3, points)


def squad(n=11, extra=()):
    # a 4-4-2 plus spares, so that everybody up to n can actually be on the pitch
    positions = [2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 2, 3, 4, 2, 3]
    base = [H("gk", 10 * M, 0.02, pos=1)] + [
        H(f"p{i}", 10 * M, 0.02, pos=positions[i]) for i in range(n - 1)
    ]
    return base + list(extra)


def test_sells_falling_players_and_ignores_tiny_gains():
    s = squad(extra=[H("falling", 10 * M, -0.10), H("tiny", 1 * M, -0.05)])  # tiny: 50k < 100k
    plan = plan_trades(s, [], budget=0, days_to_lock=20)
    assert [(a.kind, a.player_id) for a in plan.actions] == [("sell", "falling")]


def test_buys_on_debt_when_the_debt_is_repairable_far_from_the_lock():
    s = squad(13)  # two surplus players of 10 M can repair up to 20 M
    plan = plan_trades(s, [O("star", 15 * M, 0.10)], budget=0, days_to_lock=20)
    assert (
        [a.player_id for a in plan.actions] == ["star"] and plan.budget_after < 0 and plan.feasible
    )


def test_far_from_the_lock_debt_needs_no_surplus_but_is_capped():
    plan = plan_trades(squad(11), [O("star", 15 * M, 0.10)], budget=0, days_to_lock=20)
    assert [a.player_id for a in plan.actions] == ["star"] and plan.budget_after < 0
    too_dear = plan_trades(
        squad(11), [O("dear", 60 * M, 0.10)], budget=0, days_to_lock=20
    )  # > 33 % of 110 M
    assert too_dear.actions == []


def test_close_to_the_lock_bids_are_only_paid_with_money_that_is_there():
    plan = plan_trades(squad(10), [O("filler", 9 * M, 0.02)], budget=2 * M, days_to_lock=3)
    assert plan.actions == []  # a gap, but no money for it and nothing may be sold


def test_close_to_the_lock_the_budget_must_not_be_negative():
    s = squad(13)
    plan = plan_trades(s, [O("star", 15 * M, 0.10)], budget=0, days_to_lock=0.5)
    assert plan.budget_after >= 0


def test_fewer_than_eleven_is_fine_far_from_the_lock_but_not_near_it():
    s = squad(10, extra=[H("falling", 10 * M, -0.20)])  # exactly 11 players
    far = plan_trades(s, [], budget=0, days_to_lock=20)
    assert [a.player_id for a in far.actions] == ["falling"] and far.squad_after == 10
    near = plan_trades(s, [], budget=0, days_to_lock=0.5)
    assert near.actions == [] and near.feasible


def test_negative_budget_at_the_lock_forces_sales_of_surplus_players():
    s = squad(13)
    plan = plan_trades(s, [], budget=-15 * M, days_to_lock=0.5)
    assert plan.budget_after >= 0 and plan.squad_after == 11 and plan.feasible


def test_reports_when_the_rules_cannot_be_met():
    plan = plan_trades(squad(11), [], budget=-15 * M, days_to_lock=0.5)
    assert not plan.feasible and "cannot be met" in plan.note


def test_respects_max_squad_and_open_bids():
    limits = Limits(max_squad=12)
    market = [O("a", 5 * M, 0.10), O("b", 5 * M, 0.09)]
    plan = plan_trades(squad(11), market, budget=100 * M, days_to_lock=20, limits=limits)
    assert [a.player_id for a in plan.actions] == ["a"]
    # money tied up in open bids: close to the lock nothing is bid that is not covered
    tied = plan_trades(squad(11), market, budget=10 * M, reserved=10 * M, days_to_lock=3)
    assert tied.actions == []


def test_does_not_thin_the_squad_for_a_gain_smaller_than_buying_again():
    small = squad(10, extra=[H("dip", 10 * M, -0.02)])  # 200k avoided loss, rebuy costs ~300k
    assert plan_trades(small, [], budget=0, days_to_lock=20).actions == []
    big = squad(10, extra=[H("crash", 10 * M, -0.20)])
    assert [a.player_id for a in plan_trades(big, [], budget=0, days_to_lock=20).actions] == [
        "crash"
    ]


def test_a_second_goalkeeper_does_not_count_towards_the_eleven():
    from kb.trading.planner import fieldable

    two_keepers = squad(11, extra=[H("gk2", 1 * M, 0.4, pos=1)])  # 12 heads, 11 can play
    assert fieldable(two_keepers) == 11
    falling = [*two_keepers[:-2], H("dip", 10 * M, -0.20), two_keepers[-1]]
    near = plan_trades(falling, [], budget=0, days_to_lock=0.5)
    assert near.actions == []  # selling would leave 10 on the pitch although 11 stay in the squad


def thin(n_field=8):
    """A goalkeeper plus n field players: a gap to fill."""
    return squad(n_field + 1)


def test_filling_phase_bids_for_gap_players_even_without_a_gain():
    market = [O("falling", 4 * M, -0.05, pos=3), O("late", 4 * M, 0.10, pos=3)]
    market[1] = Offer("late", "late", 3, 4 * M, int(4 * M * 1.02), 0.10, 50, before_lock=False)
    far = plan_trades(thin(9), market, budget=20 * M, days_to_lock=20)
    assert "falling" not in [a.player_id for a in far.actions]  # free phase: gain only
    near = plan_trades(thin(9), market, budget=20 * M, days_to_lock=3)
    assert "falling" in [a.player_id for a in near.actions]  # 10 can play: fill the 11th
    assert "filling" in near.note


def test_filling_phase_never_sells_below_what_can_play():
    s = squad(10, extra=[H("dip", 10 * M, -0.20)])  # exactly 11
    plan = plan_trades(s, [], budget=0, days_to_lock=3)
    assert plan.actions == []


def test_offers_ending_after_the_lock_do_not_fill_the_gap():
    late = Offer("late", "late", 3, 2 * M, int(2 * M * 1.02), -0.01, 50, before_lock=False)
    plan = plan_trades(thin(9), [late], budget=20 * M, days_to_lock=3)
    assert plan.actions == [] and not plan.feasible


def test_in_the_last_days_the_budget_beats_the_full_team():
    s = squad(11)  # exactly eleven, and money is missing
    plan = plan_trades(s, [], budget=-5 * M, days_to_lock=1)
    assert plan.budget_after >= 0 and plan.squad_after == 10
    earlier = plan_trades(s, [], budget=-5 * M, days_to_lock=3)
    assert earlier.squad_after == 11  # still time: keep the team, fill and repair first


def test_reserves_money_for_the_gap_before_chasing_gains():
    market = [O("gain", 10 * M, 0.20, pos=3), O("filler", 9 * M, -0.01, pos=3)]
    plan = plan_trades(thin(9), market, budget=10 * M, days_to_lock=3)
    assert [a.player_id for a in plan.actions] == ["filler"]


def test_injured_players_do_not_count_towards_the_eleven():
    from dataclasses import replace

    from kb.trading.planner import fieldable

    healthy = squad(11)
    injured = [*healthy[:-1], replace(healthy[-1], fit=False)]
    assert fieldable(healthy) == 11 and fieldable(injured) == 10
    sub = O("sub", 4 * M, -0.01, pos=healthy[-1].position)
    assert plan_trades(healthy, [sub], budget=20 * M, days_to_lock=3).actions == []
    plan = plan_trades(injured, [sub], budget=20 * M, days_to_lock=3)
    assert [a.player_id for a in plan.actions] == ["sub"]  # fill the gap the injury left


def test_an_injured_goalkeeper_is_no_goalkeeper():
    from dataclasses import replace

    s = squad(11)
    s[0] = replace(s[0], fit=False)
    keeper = O("gk2", 2 * M, -0.01, pos=1)
    plan = plan_trades(s, [keeper], budget=20 * M, days_to_lock=3)
    assert [a.player_id for a in plan.actions] == ["gk2"]


def eleven_with_a_falling_midfielder():
    positions = [2, 2, 2, 2, 3, 3, 3, 4, 4, 4]
    players = [H("gk", 10 * M, 0.02, pos=1)]
    players += [H(f"p{i}", 10 * M, 0.02, pos=p) for i, p in enumerate(positions)]
    players[5] = H("falling", 10 * M, -0.035, pos=3)  # avoids 350k; a replacement costs 300k
    return players


def test_a_bid_replaces_a_sold_player_only_if_its_position_helps():
    s = eleven_with_a_falling_midfielder()
    forward = plan_trades(s, [O("fwd", 5 * M, 0.10, pos=4)], budget=50 * M, days_to_lock=20)
    assert [(a.kind, a.player_id) for a in forward.actions] == [("buy", "fwd")]
    midfielder = plan_trades(s, [O("mid", 5 * M, 0.10, pos=3)], budget=50 * M, days_to_lock=20)
    assert {(a.kind, a.player_id) for a in midfielder.actions} == {
        ("sell", "falling"),
        ("buy", "mid"),
    }


def test_a_bid_that_may_lose_does_not_fully_replace_a_sold_player():
    s = eleven_with_a_falling_midfielder()
    s[5] = H("falling", 10 * M, -0.015, pos=3)  # avoids only 150k: 150k - 100k < 0.2 * 300k
    plan = plan_trades(s, [O("mid", 5 * M, 0.10, pos=3)], budget=50 * M, days_to_lock=20)
    assert [(a.kind, a.player_id) for a in plan.actions] == [("buy", "mid")]


# --- a full squad: a weak riser makes room for a strong one ---------------------------------------

TWELVE = Limits(max_squad=12)


def test_with_a_full_squad_a_weak_riser_makes_room_and_its_sale_waits_for_the_bid():
    s = [*squad(11), H("spare", 10 * M, 0.005, points=10)]  # 12 of 12; the spare gains 50k
    # 0.8 * (5.5M - 5.1M) = 320k for the bid, 50k given up, two actions of 100k: 70k left
    plan = plan_trades(s, [O("star", 5 * M, 0.10)], budget=50 * M, days_to_lock=20, limits=TWELVE)
    sell, buy = plan.actions
    assert (sell.kind, sell.player_id, sell.details["for_bid"]) == ("sell", "spare", "star")
    assert (buy.kind, buy.player_id, buy.details["needs_sale"]) == ("buy", "star", "spare")
    # a smaller gain does not pay for the swap, and close to a matchday nobody is swapped for value
    small = plan_trades(s, [O("ok", 5 * M, 0.08)], budget=50 * M, days_to_lock=20, limits=TWELVE)
    near = plan_trades(s, [O("star", 5 * M, 0.10)], budget=50 * M, days_to_lock=3, limits=TWELVE)
    assert small.actions == [] and near.actions == []


def test_a_falling_player_is_sold_at_once_and_the_bid_takes_its_place():
    s = [*squad(11), H("falling", 10 * M, -0.10, points=10)]
    plan = plan_trades(s, [O("star", 5 * M, 0.10)], budget=50 * M, days_to_lock=20, limits=TWELVE)
    sell, buy = plan.actions
    assert (sell.player_id, buy.player_id) == ("falling", "star")
    assert "for_bid" not in sell.details and "needs_sale" not in buy.details


def test_a_player_of_the_best_eleven_gives_up_its_place_only_to_one_at_least_as_good():
    s = squad(11)
    s[5] = H("flat", 10 * M, 0.0, pos=3)  # in the eleven (50 points), expected to gain nothing
    s.append(H("bench", 10 * M, 0.02, points=10))  # not in the eleven, gains 200k
    budget = {"budget": 50 * M, "days_to_lock": 20, "limits": TWELVE}
    as_good = plan_trades(s, [O("star", 5 * M, 0.10, points=50)], **budget)
    assert [(a.kind, a.player_id) for a in as_good.actions] == [("sell", "flat"), ("buy", "star")]
    # a weaker player would cost the eleven 10 points, and the bench player gains too much to go
    weaker = plan_trades(s, [O("ok", 5 * M, 0.10, points=40)], **budget)
    assert weaker.actions == []
