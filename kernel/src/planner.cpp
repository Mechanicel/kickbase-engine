#include "kb/planner.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <numeric>

#include "kb/lineup.hpp"
#include "kb/sum.hpp"

namespace kb {
namespace {

// All index combinations of {0..n-1}, by size and then lexicographically (as itertools does).
std::vector<std::vector<int>> combinations(int n) {
  std::vector<std::vector<int>> out;
  for (int size = 0; size <= n; ++size) {
    std::vector<int> pick(size);
    std::iota(pick.begin(), pick.end(), 0);
    while (true) {
      out.push_back(pick);
      int i = size - 1;
      while (i >= 0 && pick[i] == n - size + i) --i;
      if (i < 0) break;
      ++pick[i];
      for (int j = i + 1; j < size; ++j) pick[j] = pick[j - 1] + 1;
    }
  }
  return out;
}

double lineup_total(const std::vector<LineupPlayer>& players, const std::vector<std::string>& formations) {
  return players.empty() ? 0.0 : best_lineup(players, formations).total;
}

}  // namespace

Search search_trades(const std::vector<Holding>& squad, const std::vector<Offer>& market, double cash,
                     Phase phase, bool points_count, const Limits& limits,
                     const std::vector<std::string>& formations) {
  const auto sell_gain = [](const Holding& h) { return -h.value * h.pred3; };
  const auto buy_gain = [&](const Offer& o) {
    return limits.bid_win_probability * (o.price * (1 + o.pred3) - o.bid);
  };

  double squad_value = 0.0;
  for (const auto& h : squad) squad_value += h.value;
  const double replacement =
      squad.empty() ? 0.0 : limits.replacement_cost_share * squad_value / static_cast<double>(squad.size());

  std::vector<int> buys;
  for (std::size_t i = 0; i < market.size(); ++i) {
    if (buy_gain(market[i]) > limits.min_gain_per_action) buys.push_back(static_cast<int>(i));
  }
  std::stable_sort(buys.begin(), buys.end(),
                   [&](int a, int b) { return buy_gain(market[a]) > buy_gain(market[b]); });
  if (static_cast<int>(buys.size()) > limits.max_buy_candidates) buys.resize(limits.max_buy_candidates);

  // Expected points of the best eleven of the squad without the players marked as gone and with
  // the given offers, as if every bid won. Players that are not fit count as zero.
  const auto eleven_points = [&](const std::vector<char>& gone, const std::vector<int>& arriving) {
    std::vector<LineupPlayer> players;
    for (std::size_t i = 0; i < squad.size(); ++i) {
      if (gone[i]) continue;
      players.push_back({squad[i].position, squad[i].fit ? squad[i].points : 0.0, false, squad[i].name});
    }
    for (int o : arriving) players.push_back({market[o].position, market[o].points, false, market[o].name});
    return lineup_total(players, formations);
  };
  const auto rises = [&](int i) { return !(sell_gain(squad[i]) > 0); };

  // Far from the lock and with money at hand a rising player may give up its place to a bid, so that
  // a full squad can still take a stronger player. The best eleven must not get weaker by that.
  const bool trade_places = phase == Phase::kFree && cash >= 0;
  std::vector<char> in_eleven(squad.size(), 0);
  if (trade_places && !squad.empty()) {
    std::vector<LineupPlayer> everyone;
    for (const auto& h : squad) everyone.push_back({h.position, h.fit ? h.points : 0.0, false, h.name});
    for (int i : best_lineup(everyone, formations).players) in_eleven[i] = 1;
  }

  // candidates: players forecast to fall; if money is missing, also the others (least harmful first)
  std::vector<int> sells(squad.size());
  std::iota(sells.begin(), sells.end(), 0);
  std::stable_sort(sells.begin(), sells.end(), [&](int a, int b) { return squad[a].pred3 < squad[b].pred3; });
  if (cash >= 0) {
    std::vector<int> makers;  // rising players that may make room, least harmful first
    const int room = limits.max_squad - static_cast<int>(squad.size());
    const int short_of = std::max(0, static_cast<int>(buys.size()) - std::max(0, room));
    if (trade_places && short_of > 0) {
      const auto less_harmful = [&](int a, int b) { return sell_gain(squad[a]) > sell_gain(squad[b]); };
      // from the bench: those expected to gain the least, as many as bids have no room
      for (int i : sells) {
        if (rises(i) && !in_eleven[i]) makers.push_back(i);
      }
      std::stable_sort(makers.begin(), makers.end(), less_harmful);
      if (static_cast<int>(makers.size()) > short_of) makers.resize(short_of);
      // from the best eleven: for each bid the player it can replace without weakening the eleven
      const std::vector<char> nobody(squad.size(), 0);
      const double eleven_now = eleven_points(nobody, {});
      for (int o : buys) {
        int pick = -1;
        for (int i : sells) {
          if (!rises(i) || !in_eleven[i] || (pick >= 0 && !less_harmful(i, pick))) continue;
          std::vector<char> gone(squad.size(), 0);
          gone[i] = 1;
          if (eleven_points(gone, {o}) >= eleven_now - 1e-9) pick = i;
        }
        if (pick >= 0 && std::find(makers.begin(), makers.end(), pick) == makers.end()) makers.push_back(pick);
      }
      std::stable_sort(makers.begin(), makers.end(), less_harmful);
    }
    std::erase_if(sells, [&](int i) { return rises(i); });
    sells.insert(sells.end(), makers.begin(), makers.end());
  }
  if (static_cast<int>(sells.size()) > limits.max_sell_candidates) sells.resize(limits.max_sell_candidates);

  const auto pitch_count = [&](const std::vector<LineupPlayer>& players) {
    return players.empty() ? 0 : static_cast<int>(best_lineup(players, formations).players.size());
  };
  std::vector<LineupPlayer> now_all;
  bool keeper_now = false;
  for (const auto& h : squad) {
    if (!h.fit) continue;
    now_all.push_back({h.position, 1.0, false, h.name});
    keeper_now = keeper_now || h.position == 1;
  }
  const int on_pitch_now = pitch_count(now_all);

  // gaps come first: add offers that fill them in time, even without a gain
  if (phase != Phase::kFree && (on_pitch_now < limits.min_squad_at_lock || !keeper_now)) {
    const auto worth = [&](int i) { return (market[i].points + 1) / market[i].bid; };
    const auto by_worth = [&](int a, int b) { return worth(a) > worth(b); };
    std::vector<int> fill;
    for (int position = 1; position <= 4; ++position) {
      std::vector<int> ranked;
      for (std::size_t i = 0; i < market.size(); ++i) {
        if (market[i].before_lock && market[i].position == position) ranked.push_back(static_cast<int>(i));
      }
      std::stable_sort(ranked.begin(), ranked.end(), by_worth);
      const int take = std::min(limits.max_fill_per_position, static_cast<int>(ranked.size()));
      fill.insert(fill.end(), ranked.begin(), ranked.begin() + take);
    }
    std::stable_sort(fill.begin(), fill.end(), by_worth);
    for (int i : buys) {
      if (std::find(fill.begin(), fill.end(), i) == fill.end()) fill.push_back(i);
    }
    if (static_cast<int>(fill.size()) > limits.max_all_buy_candidates) fill.resize(limits.max_all_buy_candidates);
    buys = std::move(fill);
  } else if (phase != Phase::kFree &&
             static_cast<int>(buys.size()) > limits.max_all_buy_candidates) {
    buys.resize(limits.max_all_buy_candidates);
  }

  const auto as_player = [](const Holding& h, double expected) {
    return LineupPlayer{h.position, expected, false, h.name};
  };
  double now_points = 0.0;
  if (points_count) {
    std::vector<LineupPlayer> players;
    for (const auto& h : squad) players.push_back(as_player(h, h.points));
    now_points = lineup_total(players, formations);
  }

  const auto buy_sets = combinations(static_cast<int>(buys.size()));
  bool found = false;
  double best_violation = 0.0;
  double best_score = 0.0;
  int best_actions = 0;
  Search best;

  for (const auto& sell_pick : combinations(static_cast<int>(sells.size()))) {
    const int n_sold = static_cast<int>(sell_pick.size());
    std::vector<char> sold(squad.size(), 0);
    double proceeds = 0.0;
    Sum sell_score;
    for (int k : sell_pick) {
      sold[sells[k]] = 1;
      proceeds += squad[sells[k]].value;
      sell_score.add(sell_gain(squad[sells[k]]));
    }
    const int kept = static_cast<int>(squad.size()) - n_sold;
    // a rising player of the best eleven gives up its place only if the eleven does not get weaker
    bool gives_up_starter = false;
    std::vector<char> fallen(squad.size(), 0);  // sold because they are forecast to fall
    if (trade_places) {
      for (int k : sell_pick) {
        const int i = sells[k];
        if (rises(i)) {
          gives_up_starter = gives_up_starter || in_eleven[i];
        } else {
          fallen[i] = 1;
        }
      }
    }
    const double eleven_before = gives_up_starter ? eleven_points(fallen, {}) : 0.0;
    std::vector<LineupPlayer> everybody;  // for "how many can be on the pitch"
    bool has_keeper = false;
    for (std::size_t i = 0; i < squad.size(); ++i) {
      if (sold[i]) continue;
      if (!squad[i].fit) continue;
      everybody.push_back(as_player(squad[i], 1.0));
      has_keeper = has_keeper || squad[i].position == 1;
    }
    const int on_pitch =
        everybody.empty() ? 0 : static_cast<int>(best_lineup(everybody, formations).players.size());

    for (const auto& buy_pick : buy_sets) {
      const int n_bought = static_cast<int>(buy_pick.size());
      if (kept + n_bought > limits.max_squad) continue;
      if (gives_up_starter) {
        std::vector<int> arriving;
        for (int k : buy_pick) arriving.push_back(buys[k]);
        if (eleven_points(sold, arriving) < eleven_before - 1e-9) continue;
      }
      double bids = 0.0;
      Sum gains;
      for (int k : buy_pick) {
        bids += market[buys[k]].bid;
        gains.add(buy_gain(market[buys[k]]));
      }
      const double after = cash + proceeds - bids;
      // close to the lock a bid may only be paid with money that is there
      if (phase != Phase::kFree && n_bought > 0 && after < 0) continue;
      const double debt = std::max(0.0, -after);
      // how many can be on the pitch if every bid of this set that ends in time wins
      int pitch_if_won = on_pitch;
      bool keeper = has_keeper;
      if (phase != Phase::kFree || (n_bought > 0 && on_pitch < limits.min_squad_at_lock)) {
        std::vector<LineupPlayer> arriving = everybody;
        for (int k : buy_pick) {
          const Offer& o = market[buys[k]];
          if (!o.before_lock) continue;
          arriving.push_back({o.position, 1.0, false, o.name});
          keeper = keeper || o.position == 1;
        }
        pitch_if_won = pitch_count(arriving);
      }
      double violation = 0.0;
      if (phase == Phase::kFree) {
        violation = std::max(0.0, debt - limits.max_debt_share * squad_value);
      } else {
        int missing = std::max(0, limits.min_squad_at_lock - pitch_if_won);
        missing += keeper ? 0 : 1;
        violation = debt + missing * 1e9;
        if (phase == Phase::kStrict) {  // a negative budget costs the whole matchday
          violation += debt > 0 ? 1e15 : 0.0;
        } else {  // never sell below what can play now while there is a gap to fill
          violation += on_pitch < std::min(limits.min_squad_at_lock, on_pitch_now) ? 1e12 : 0.0;
        }
      }
      double score = sell_score.value() + gains.value();
      score -= limits.min_gain_per_action * (n_sold + n_bought);
      // a gap has to be filled before the lock, which costs a premium. A bid counts as the
      // replacement only if its position helps, and only with its chance of winning
      const double expected_on_pitch =
          on_pitch + limits.bid_win_probability * (pitch_if_won - on_pitch);
      score -= replacement * std::max(0.0, limits.min_squad_at_lock - expected_on_pitch);
      if (points_count) {
        std::vector<LineupPlayer> players;
        for (std::size_t i = 0; i < squad.size(); ++i) {
          if (!sold[i]) players.push_back(as_player(squad[i], squad[i].points));
        }
        for (int k : buy_pick) {
          const Offer& o = market[buys[k]];
          players.push_back({o.position, o.points * limits.bid_win_probability, false, o.name});
        }
        score += limits.value_per_point * (lineup_total(players, formations) - now_points);
      }
      // whole euros (half to even, like Python's round): ties are decided by "fewer actions", never
      // by rounding noise
      score = std::nearbyint(score);
      const int actions = n_sold + n_bought;
      // order: least violation, then highest score, then fewest actions
      const bool better =
          !found || violation < best_violation ||
          (violation == best_violation &&
           (score > best_score || (score == best_score && actions < best_actions)));
      if (better) {
        found = true;
        best_violation = violation;
        best_score = score;
        best_actions = actions;
        best.sells.clear();
        best.buys.clear();
        for (int k : sell_pick) best.sells.push_back(sells[k]);
        for (int k : buy_pick) best.buys.push_back(buys[k]);
      }
    }
  }
  best.feasible = found && best_violation == 0.0;
  return best;
}

}  // namespace kb
