#include "kb/lineup.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <stdexcept>

#include "kb/sum.hpp"

namespace kb {
namespace {

std::array<int, 3> counts(const std::string& formation) {
  std::array<int, 3> c{};
  if (std::sscanf(formation.c_str(), "%d-%d-%d", &c[0], &c[1], &c[2]) != 3) {
    throw std::invalid_argument("bad formation: " + formation);
  }
  return c;
}

}  // namespace

Lineup best_lineup(const std::vector<LineupPlayer>& squad, const std::vector<std::string>& formations) {
  if (formations.empty()) throw std::invalid_argument("no formations");
  std::array<std::vector<int>, 4> by_pos;
  std::array<int, 4> current{};
  for (std::size_t i = 0; i < squad.size(); ++i) {
    const int pos = squad[i].position;
    if (pos < 1 || pos > 4) continue;
    by_pos[pos - 1].push_back(static_cast<int>(i));
    if (squad[i].in_lineup) ++current[pos - 1];
  }
  for (auto& group : by_pos) {
    std::stable_sort(group.begin(), group.end(), [&](int a, int b) {
      const auto& x = squad[a];
      const auto& y = squad[b];
      if (x.expected != y.expected) return x.expected > y.expected;
      if (x.in_lineup != y.in_lineup) return x.in_lineup;
      return x.name < y.name;
    });
  }
  const std::string now = std::to_string(current[1]) + "-" + std::to_string(current[2]) + "-" +
                          std::to_string(current[3]);

  std::vector<std::string> fillable;
  for (const auto& f : formations) {
    const auto c = counts(f);
    if (!by_pos[0].empty() && static_cast<int>(by_pos[1].size()) >= c[0] &&
        static_cast<int>(by_pos[2].size()) >= c[1] && static_cast<int>(by_pos[3].size()) >= c[2]) {
      fillable.push_back(f);
    }
  }

  Lineup best;
  bool found = false;
  for (const auto& f : fillable.empty() ? formations : fillable) {
    const auto c = counts(f);
    const std::array<int, 4> want{1, c[0], c[1], c[2]};
    Lineup lineup;
    lineup.formation = f;
    Sum total;
    for (int pos = 0; pos < 4; ++pos) {
      const int take = std::min(want[pos], static_cast<int>(by_pos[pos].size()));
      for (int k = 0; k < take; ++k) {
        lineup.players.push_back(by_pos[pos][k]);
        total.add(squad[by_pos[pos][k]].expected);
      }
    }
    lineup.total = total.value();
    const bool better = !found || lineup.total > best.total + 1e-9;
    const bool tie_current = found && std::fabs(lineup.total - best.total) <= 1e-9 && f == now &&
                             best.formation != now;
    if (better || tie_current) {
      best = std::move(lineup);
      found = true;
    }
  }
  return best;
}

}  // namespace kb
