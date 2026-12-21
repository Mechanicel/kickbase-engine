#include "kb/points.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>

#include "kb/sum.hpp"

namespace kb {

namespace {

constexpr int kMaxGoals = 10;  // scores above 9 goals are ignored

bool valid(int team, int teams) { return team >= 0 && team < teams; }

// P(0..kMaxGoals-1 goals) for an expected number of goals.
void poisson(double expected, double out[kMaxGoals]) {
  out[0] = std::exp(-expected);
  for (int k = 1; k < kMaxGoals; ++k) out[k] = out[k - 1] * expected / k;
}

}  // namespace

Strengths team_strengths(const std::vector<Result>& results, int teams, const PointsParams& params) {
  const std::size_t n = static_cast<std::size_t>(std::max(teams, 0));
  std::vector<Sum> scored(n), conceded(n), games(n);
  Sum goals, sides;
  for (const auto& r : results) {
    if (!valid(r.home, teams) || !valid(r.away, teams)) continue;
    const double w = r.previous_season ? params.previous_season_team : 1.0;
    scored[r.home].add(w * r.home_goals);
    conceded[r.home].add(w * r.away_goals);
    scored[r.away].add(w * r.away_goals);
    conceded[r.away].add(w * r.home_goals);
    games[r.home].add(w);
    games[r.away].add(w);
    goals.add(w * (r.home_goals + r.away_goals));
    sides.add(2.0 * w);
  }
  Strengths out;
  out.attack.assign(n, 1.0);
  out.defence.assign(n, 1.0);
  out.known.assign(n, false);
  if (sides.value() <= 0.0 || goals.value() <= 0.0) return out;
  out.mean_goals = goals.value() / sides.value();
  const double prior = params.prior_team_games;
  for (std::size_t t = 0; t < n; ++t) {
    const double played = games[t].value();
    if (played <= 0.0) continue;
    out.known[t] = true;
    out.attack[t] = (scored[t].value() + prior * out.mean_goals) / (played + prior) / out.mean_goals;
    out.defence[t] = (conceded[t].value() + prior * out.mean_goals) / (played + prior) / out.mean_goals;
  }
  return out;
}

Outlook fixture_outlook(const Strengths& s, int team, int opponent, bool home,
                        const PointsParams& params) {
  const int teams = static_cast<int>(s.attack.size());
  Outlook out;
  if (!valid(team, teams) || !valid(opponent, teams) || s.mean_goals <= 0.0) return out;
  const double with_home = params.home_factor, without = 2.0 - params.home_factor;
  out.goals_for = s.mean_goals * s.attack[team] * s.defence[opponent] * (home ? with_home : without);
  out.goals_against = s.mean_goals * s.attack[opponent] * s.defence[team] * (home ? without : with_home);
  double ours[kMaxGoals], theirs[kMaxGoals];
  poisson(out.goals_for, ours);
  poisson(out.goals_against, theirs);
  Sum win, loss;
  for (int i = 0; i < kMaxGoals; ++i) {
    for (int j = 0; j < kMaxGoals; ++j) {
      if (i > j) win.add(ours[i] * theirs[j]);
      if (i < j) loss.add(ours[i] * theirs[j]);
    }
  }
  out.win = win.value();
  out.loss = loss.value();
  out.clean_sheet = theirs[0];
  return out;
}

std::vector<PointsForecast> points_forecasts(const std::vector<PlayerInput>& players,
                                             const std::vector<Result>& results, int teams,
                                             const PointsParams& params) {
  const Strengths strengths = team_strengths(results, teams, params);

  // how likely a clean sheet is in an average fixture
  Sum clean;
  int fixtures = 0;
  for (int a = 0; a < teams; ++a) {
    for (int b = 0; b < teams; ++b) {
      if (a == b || !strengths.known[a] || !strengths.known[b]) continue;
      clean.add(fixture_outlook(strengths, a, b, true, params).clean_sheet);
      clean.add(fixture_outlook(strengths, a, b, false, params).clean_sheet);
      fixtures += 2;
    }
  }
  const double usual_clean_sheet = fixtures > 0 ? clean.value() / fixtures : 1.0;

  auto weight = [&](const PastGame& g) {
    return g.season == 0 ? 1.0 : g.season == 1 ? params.previous_season_player : 0.0;
  };
  auto position_index = [](int position) { return position >= 1 && position <= 4 ? position - 1 : -1; };

  // average points per game played, by position
  Sum position_points[4], position_games[4];
  for (const auto& p : players) {
    const int pos = position_index(p.position);
    if (pos < 0) continue;
    for (const auto& g : p.games) {
      if (!g.points) continue;
      position_points[pos].add(weight(g) * *g.points);
      position_games[pos].add(weight(g));
    }
  }

  std::vector<PointsForecast> out;
  out.reserve(players.size());
  for (const auto& p : players) {
    PointsForecast f;
    const int pos = position_index(p.position);
    Sum points, games;
    for (const auto& g : p.games) {
      if (!g.points) continue;
      points.add(weight(g) * *g.points);
      games.add(weight(g));
    }
    const double usual =
        pos >= 0 && position_games[pos].value() > 0.0
            ? position_points[pos].value() / position_games[pos].value()
            : 0.0;
    const double prior = params.prior_player_games;
    if (games.value() + prior > 0.0) {
      f.average = (points.value() + prior * usual) / (games.value() + prior);
    }

    const std::size_t last =
        std::min(p.games.size(), static_cast<std::size_t>(std::max(params.recent_games, 0)));
    std::size_t played = 0;
    long long minutes = 0;
    for (std::size_t i = p.games.size() - last; i < p.games.size(); ++i) {
      if (!p.games[i].points) continue;
      ++played;
      minutes += p.games[i].minutes;
    }
    if (played > 0) {
      f.play_share = static_cast<double>(played) / static_cast<double>(last);
      const double on_pitch = static_cast<double>(minutes) / static_cast<double>(played) / 90.0;
      if (valid(p.team, teams) && valid(p.opponent, teams) && strengths.mean_goals > 0.0) {
        const Outlook o = fixture_outlook(strengths, p.team, p.opponent, p.home, params);
        const double clean_points = pos >= 0 ? params.clean_sheet[pos] : 0.0;
        f.fixture = params.win_points * (o.win - o.loss) +
                    on_pitch * params.goal_points * (o.goals_for - o.goals_against) +
                    on_pitch * clean_points * (o.clean_sheet - usual_clean_sheet);
      }
    }
    f.value = f.play_share * (f.average + f.fixture);
    out.push_back(f);
  }
  return out;
}

}  // namespace kb
