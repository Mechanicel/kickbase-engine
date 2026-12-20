#pragma once
#include <string>
#include <vector>

namespace kb {

struct Holding {
  int position;
  double value;  // market value = what selling pays
  double pred3;
  double points;
  std::string name;
};

struct Offer {
  int position;
  double price;
  double bid;
  double pred3;
  double points;
  std::string name;
};

struct Limits {
  int min_squad_at_lock;
  int max_squad;
  double max_debt_share;
  double min_gain_per_action;
  double value_per_point;
  double bid_win_probability;
  double replacement_cost_share;
  int max_sell_candidates;
  int max_buy_candidates;
};

struct Search {
  std::vector<int> sells;  // indices into the squad
  std::vector<int> buys;   // indices into the offers
  bool feasible = false;
};

// Tries every combination of the pre-filtered sales and bids (a knapsack problem with side
// conditions) and returns the best. See docs/trading.md for the rules.
Search search_trades(const std::vector<Holding>& squad, const std::vector<Offer>& market, double cash,
                     bool hard, bool points_count, const Limits& limits,
                     const std::vector<std::string>& formations);

}  // namespace kb
