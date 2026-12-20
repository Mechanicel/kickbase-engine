#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <string>
#include <tuple>
#include <vector>

#include "kb/baselines.hpp"
#include "kb/lineup.hpp"
#include "kb/planner.hpp"
#include "kb/version.hpp"

namespace py = pybind11;

PYBIND11_MODULE(_kbcore, m) {
  m.doc() = "kbcore: C++ computation kernel";
  m.def("version", &kb::version, "Kernel version string");
  m.def("momentum_forecast", &kb::momentum_forecast, py::arg("returns"), py::arg("horizon"),
        py::arg("window"), py::arg("decay"));
  m.def("trend_streak", &kb::trend_streak, py::arg("returns"));
  m.def("points_stats", &kb::points_stats, py::arg("points"), py::arg("n"));

  // squad: (position, expected, in_lineup, name) -> (formation, indices, total)
  m.def(
      "best_lineup",
      [](const std::vector<std::tuple<int, double, bool, std::string>>& squad,
         const std::vector<std::string>& formations) {
        std::vector<kb::LineupPlayer> players;
        for (const auto& [position, expected, in_lineup, name] : squad) {
          players.push_back({position, expected, in_lineup, name});
        }
        const auto lineup = kb::best_lineup(players, formations);
        return std::make_tuple(lineup.formation, lineup.players, lineup.total);
      },
      py::arg("squad"), py::arg("formations"));

  // squad: (position, value, pred3, points, name); market: (position, price, bid, pred3, points, name)
  m.def(
      "search_trades",
      [](const std::vector<std::tuple<int, double, double, double, std::string, bool>>& squad,
         const std::vector<std::tuple<int, double, double, double, double, std::string, bool>>& market,
         double cash, int phase, bool points_count, int min_squad_at_lock, int max_squad,
         double max_debt_share, double min_gain_per_action, double value_per_point,
         double bid_win_probability, double replacement_cost_share, int max_sell_candidates,
         int max_buy_candidates, int max_fill_per_position, int max_all_buy_candidates,
         const std::vector<std::string>& formations) {
        std::vector<kb::Holding> holdings;
        for (const auto& [position, value, pred3, points, name, fit] : squad) {
          holdings.push_back({position, value, pred3, points, name, fit});
        }
        std::vector<kb::Offer> offers;
        for (const auto& [position, price, bid, pred3, points, name, before_lock] : market) {
          offers.push_back({position, price, bid, pred3, points, name, before_lock});
        }
        const kb::Limits limits{min_squad_at_lock,      max_squad,
                                max_debt_share,         min_gain_per_action,
                                value_per_point,        bid_win_probability,
                                replacement_cost_share, max_sell_candidates,
                                max_buy_candidates,     max_fill_per_position,
                                max_all_buy_candidates};
        kb::Search result;
        {
          py::gil_scoped_release release;
          result = kb::search_trades(holdings, offers, cash, static_cast<kb::Phase>(phase), points_count, limits, formations);
        }
        return std::make_tuple(result.sells, result.buys, result.feasible);
      },
      py::arg("squad"), py::arg("market"), py::arg("cash"), py::arg("phase"), py::arg("points_count"),
      py::arg("min_squad_at_lock"), py::arg("max_squad"), py::arg("max_debt_share"),
      py::arg("min_gain_per_action"), py::arg("value_per_point"), py::arg("bid_win_probability"),
      py::arg("replacement_cost_share"), py::arg("max_sell_candidates"), py::arg("max_buy_candidates"), py::arg("max_fill_per_position"),
      py::arg("max_all_buy_candidates"),
      py::arg("formations"));
}
