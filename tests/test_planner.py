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


def test_no_debt_without_surplus_players():
    plan = plan_trades(squad(11), [O("star", 15 * M, 0.10)], budget=0, days_to_lock=20)
    assert plan.actions == []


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
    tied = plan_trades(squad(11), market, budget=10 * M, reserved=10 * M, days_to_lock=20)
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
