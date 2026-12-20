#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>

#include "kb/baselines.hpp"
#include "kb/lineup.hpp"
#include "kb/planner.hpp"

using Catch::Approx;

namespace {
const std::vector<std::string> kFormations{"3-4-3", "4-4-2", "5-4-1"};
}

TEST_CASE("momentum carries the last change forward with damping") {
  REQUIRE(kb::momentum_forecast({0.01, 0.02}, 2, 1, 0.5) == Approx(0.03));
  REQUIRE(kb::momentum_forecast({}, 3, 1, 1.0) == 0.0);
  REQUIRE(kb::trend_streak({-0.1, 0.1, 0.2}) == 2);
}

TEST_CASE("lineup takes one goalkeeper and leaves out nobody who fits") {
  const std::vector<kb::LineupPlayer> squad{{1, 10, false, "a"}, {1, 90, false, "b"}, {2, 5, false, "c"},
                                            {3, 7, false, "d"},  {4, 9, false, "e"}};
  const auto lineup = kb::best_lineup(squad, kFormations);
  REQUIRE(lineup.players.size() == 4);
  REQUIRE(lineup.players.front() == 1);
  REQUIRE(lineup.total == Approx(111));
}

TEST_CASE("planner sells a falling player and nothing else") {
  std::vector<kb::Holding> squad{{1, 1e7, 0.02, 50, "gk"}};
  const int positions[] = {2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 3};
  for (int i = 0; i < 11; ++i) squad.push_back({positions[i], 1e7, 0.02, 50, "p"});
  squad.back().pred3 = -0.2;
  const kb::Limits limits{11, 16, 0.33, 1e5, 1e4, 0.8, 0.03, 12, 8};
  const auto result =
      kb::search_trades(squad, {}, 0.0, kb::Phase::kFree, false, limits, kFormations);
  REQUIRE(result.sells == std::vector<int>{11});
  REQUIRE(result.buys.empty());
  REQUIRE(result.feasible);
}
