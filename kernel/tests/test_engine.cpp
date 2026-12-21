#include <cmath>
#include <optional>

#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>

#include "kb/baselines.hpp"
#include "kb/lineup.hpp"
#include "kb/planner.hpp"
#include "kb/points.hpp"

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

TEST_CASE("planner: a bid replaces a sold player only if its position helps") {
  // goalkeeper, 4 defenders, 3 midfielders, 3 forwards: exactly eleven; one midfielder is falling
  std::vector<kb::Holding> squad{{1, 1e7, 0.02, 50, "gk"}};
  const int positions[] = {2, 2, 2, 2, 3, 3, 3, 4, 4, 4};
  for (int p : positions) squad.push_back({p, 1e7, 0.02, 50, "p"});
  squad[5].pred3 = -0.035;  // avoids a loss of 350k; a replacement costs 0.03 * 10M = 300k
  const kb::Limits limits{11, 16, 0.33, 1e5, 1e4, 0.8, 0.03, 12, 8};
  const auto plan = [&](int position) {
    const std::vector<kb::Offer> market{{position, 5e6, 5.1e6, 0.10, 50, "rising"}};
    return kb::search_trades(squad, market, 5e7, kb::Phase::kFree, false, limits, kFormations);
  };
  // a forward does not fill the gap in midfield: selling would cost a full replacement
  REQUIRE(plan(4).sells.empty());
  REQUIRE(plan(4).buys == std::vector<int>{0});
  // a midfielder does, with 80 %: 350k - 100k - 0.2 * 300k > 0
  REQUIRE(plan(3).sells == std::vector<int>{5});
}

TEST_CASE("team strengths and fixture outlook follow the results") {
  const kb::PointsParams params;
  // team 0 beats team 1 3:0 twice, home and away
  const std::vector<kb::Result> results{{0, 1, 3, 0, false}, {1, 0, 0, 3, false}};
  const auto s = kb::team_strengths(results, 3, params);
  REQUIRE(s.mean_goals == Approx(1.5));
  REQUIRE(s.attack[0] == Approx((6 + 3 * 1.5) / 5 / 1.5));
  REQUIRE(s.defence[0] == Approx((0 + 3 * 1.5) / 5 / 1.5));
  REQUIRE(s.attack[2] == 1.0);
  REQUIRE_FALSE(s.known[2]);
  const auto strong = kb::fixture_outlook(s, 0, 1, true, params);
  const auto weak = kb::fixture_outlook(s, 1, 0, false, params);
  REQUIRE(strong.goals_for == Approx(weak.goals_against));
  REQUIRE(strong.win > 0.6);
  REQUIRE(strong.win == Approx(weak.loss));
  REQUIRE(strong.clean_sheet == Approx(std::exp(-strong.goals_against)));
  REQUIRE(strong.clean_sheet > weak.clean_sheet);
}

TEST_CASE("points forecast: average times play share, shifted by the opponent") {
  const kb::PointsParams params;
  const std::vector<kb::Result> results{{0, 1, 3, 0, false}, {1, 0, 0, 3, false}};
  const std::vector<kb::PastGame> games{{100, 90, 0}, {std::nullopt, 0, 0}, {60, 90, 0}, {80, 90, 0}};
  std::vector<kb::PlayerInput> players{
      {2, games, 0, 1, true},    // defender of the strong team
      {2, games, 1, 0, false},   // same history, weak team
      {2, games, -1, -1, false}, // fixture unknown
      {2, {{std::nullopt, 0, 0}}, 0, 1, true},  // never played
  };
  const auto f = kb::points_forecasts(players, results, 2, params);
  // all played games are worth 80 on average, so is the position: (240 + 3 * 80) / 6
  REQUIRE(f[2].average == Approx(80.0));
  REQUIRE(f[2].play_share == Approx(0.75));
  REQUIRE(f[2].fixture == 0.0);
  REQUIRE(f[2].value == Approx(60.0));
  REQUIRE(f[0].fixture > 10.0);
  REQUIRE(f[1].fixture < -10.0);
  REQUIRE(f[0].value == Approx(0.75 * (80.0 + f[0].fixture)));
  REQUIRE(f[3].value == 0.0);
}

TEST_CASE("points forecast: last season counts less, older seasons not at all") {
  const kb::PointsParams params;
  const std::vector<kb::PlayerInput> players{
      {3, {{200, 90, 2}, {40, 90, 1}, {100, 90, 0}}, -1, -1, false}};
  const auto f = kb::points_forecasts(players, {}, 0, params);
  // (0.25 * 40 + 100) / 1.25 = 88 is also the position average
  REQUIRE(f[0].average == Approx(88.0));
  REQUIRE(f[0].play_share == Approx(1.0));
}
