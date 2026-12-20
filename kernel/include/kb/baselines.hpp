#pragma once
#include <optional>
#include <utility>
#include <vector>

namespace kb {

// Predicted cumulative relative change over `horizon` days: the mean of the last `window` daily
// changes carried forward, damped by `decay` per further day. 0 without history.
double momentum_forecast(const std::vector<double>& returns, int horizon, int window, double decay);

// Signed length of the current same-direction streak.
int trend_streak(const std::vector<double>& returns);

// (mean points of the games played among the last n, share of those n games played).
std::pair<double, double> points_stats(const std::vector<std::optional<int>>& points, int n);

}  // namespace kb
