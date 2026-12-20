#pragma once
#include <string>
#include <vector>

namespace kb {

struct LineupPlayer {
  int position;  // 1 goalkeeper, 2 defender, 3 midfielder, 4 forward
  double expected;
  bool in_lineup;  // already set up by the manager (wins ties)
  std::string name;
};

struct Lineup {
  std::string formation;
  std::vector<int> players;  // indices into the squad, ordered GK, DEF, MID, FWD
  double total = 0.0;
};

// Formation and players with the most expected points. Formations the squad can fill completely
// win over formations with empty slots.
Lineup best_lineup(const std::vector<LineupPlayer>& squad, const std::vector<std::string>& formations);

}  // namespace kb
