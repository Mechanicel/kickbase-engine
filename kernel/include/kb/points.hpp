#pragma once
#include <optional>
#include <vector>

namespace kb {

// Expected points in the next game: the player's average, shifted by how good the fixture is.
// Teams are indices 0..teams-1.

struct Result {
  int home;
  int away;
  int home_goals;
  int away_goals;
  bool previous_season;  // counts with less weight
};

struct PointsParams {
  double win_points = 15.0;   // Kickbase: game won +15, game lost -15
  double goal_points = 5.0;   // per team goal +5, per goal conceded -5, while on the pitch
  double clean_sheet[4] = {50.0, 30.0, 20.0, 10.0};  // full game, by position 1..4
  double home_factor = 1.1;   // goals expected at home; away: 2 - home_factor
  double previous_season_team = 0.4;     // weight of last season's results
  double previous_season_player = 0.25;  // weight of last season's games of a player
  double prior_team_games = 3.0;    // a team is pulled towards the league average by this many games
  double prior_player_games = 3.0;  // a player towards the average of the position
  int recent_games = 5;             // team games that decide the play share and the minutes
};

struct Strengths {
  double mean_goals = 0.0;  // goals per team and game
  std::vector<double> attack;   // 1 = league average, higher = scores more
  std::vector<double> defence;  // 1 = league average, higher = concedes more
  std::vector<bool> known;      // the team has results
};

Strengths team_strengths(const std::vector<Result>& results, int teams, const PointsParams& params);

struct Outlook {
  double goals_for = 0.0;
  double goals_against = 0.0;
  double win = 0.0;
  double loss = 0.0;
  double clean_sheet = 1.0;
};

Outlook fixture_outlook(const Strengths& strengths, int team, int opponent, bool home,
                        const PointsParams& params);

struct PastGame {
  std::optional<int> points;  // empty = did not play
  int minutes;
  int season;  // 0 = the season of the coming game, 1 = the one before, 2 = older
};

struct PlayerInput {
  int position;                 // 1 goalkeeper .. 4 forward
  std::vector<PastGame> games;  // team games in time order
  int team;                     // -1 = fixture unknown: no shift
  int opponent;
  bool home;
};

struct PointsForecast {
  double value = 0.0;       // play_share * (average + fixture)
  double average = 0.0;     // season average, pulled towards the position
  double play_share = 0.0;  // share of the recent team games the player played in
  double fixture = 0.0;     // points more or less than usual because of the opponent
};

std::vector<PointsForecast> points_forecasts(const std::vector<PlayerInput>& players,
                                             const std::vector<Result>& results, int teams,
                                             const PointsParams& params);

}  // namespace kb
