import pytest

from kb.pipeline.lineup import FORMATIONS, LineupPlayer, best_lineup, current_lineup, formation_of


def P(pid, pos, exp, slot=None):
    return LineupPlayer(pid, pid, pos, exp, slot)


def squad_14():
    return [
        P("gk1", 1, 50), P("gk2", 1, 10),
        P("d1", 2, 80), P("d2", 2, 70), P("d3", 2, 60), P("d4", 2, 50), P("d5", 2, 5),
        P("m1", 3, 90), P("m2", 3, 85), P("m3", 3, 40), P("m4", 3, 30), P("m5", 3, 20),
        P("f1", 4, 100), P("f2", 4, 95),
    ]  # fmt: skip


def test_picks_the_formation_with_the_most_points_and_orders_by_slot():
    lu = best_lineup(squad_14())
    # 3-4-3 is impossible (only 2 forwards -> 1 empty slot). Compare to the best fully used ones.
    assert lu.formation in FORMATIONS
    assert [p.position for p in lu.players] == sorted(p.position for p in lu.players)
    assert lu.players[0].player_id == "gk1"  # one goalkeeper, the better one
    # check optimality by brute force over the formations
    sq = squad_14()

    def top(pos, n):
        return sum(sorted((p.expected for p in sq if p.position == pos), reverse=True)[:n])

    totals = {}
    for f in FORMATIONS:
        d, m, fw = (int(x) for x in f.split("-"))
        totals[f] = top(1, 1) + top(2, d) + top(3, m) + top(4, fw)
    assert lu.total == pytest.approx(max(totals.values()))


def test_small_squad_leaves_slots_empty_instead_of_failing():
    squad = [P("gk", 1, 10), P("d1", 2, 5), P("d2", 2, 5), P("m1", 3, 7), P("f1", 4, 9)]
    lu = best_lineup(squad)
    assert len(lu.players) == 5 and lu.total == pytest.approx(36)


def test_no_goalkeeper_still_returns_a_lineup():
    lu = best_lineup([P("d1", 2, 5), P("m1", 3, 7), P("f1", 4, 9)])
    assert all(p.position != 1 for p in lu.players) and lu.total == pytest.approx(21)


def test_tie_prefers_current_players_and_current_formation():
    squad = [P("gk", 1, 10)] + [P(f"d{i}", 2, 10, slot=i) for i in range(1, 5)]
    squad += [P(f"m{i}", 3, 10, slot=4 + i) for i in range(1, 5)] + [
        P("f1", 4, 10, slot=9),
        P("f2", 4, 10, slot=10),
    ]
    squad += [
        P("d_extra", 2, 10),
        P("m_extra", 3, 10),
        P("f_extra", 4, 10),
    ]  # equal value, not in the lineup
    squad[0] = P("gk", 1, 10, slot=0)
    lu = best_lineup(squad)
    assert lu.formation == "4-4-2" and {p.player_id for p in lu.players} == {
        p.player_id for p in squad if p.current_slot is not None
    }


def test_current_lineup_and_formation_string():
    squad = [
        P("gk", 1, 5, 0),
        P("d1", 2, 5, 1),
        P("m1", 3, 5, 2),
        P("f1", 4, 5, 3),
        P("bench", 3, 99),
    ]
    cur = current_lineup(squad)
    assert cur.formation == "1-1-1" and cur.total == 20
    assert formation_of(squad[:1]) == "0-0-0" and current_lineup([P("x", 2, 1)]) is None


def test_complete_formation_wins_over_an_incomplete_one_with_negative_points():
    # 4 DEF, 4 MID (one with negative expected points), 2 FWD, 1 GK = 11 players.
    squad = [P("gk", 1, 20)]
    squad += [P(f"d{i}", 2, 50) for i in range(4)]
    squad += [P("m1", 3, 90), P("m2", 3, 80), P("m3", 3, 70), P("m_neg", 3, -1)]
    squad += [P("f1", 4, 60), P("f2", 4, 55)]
    lu = best_lineup(squad)
    assert lu.formation == "4-4-2" and len(lu.players) == 11  # not an incomplete 4-3-3
    assert any(p.player_id == "m_neg" for p in lu.players)
