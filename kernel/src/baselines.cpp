#include "kb/baselines.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>

#include "kb/sum.hpp"

namespace kb {

double momentum_forecast(const std::vector<double>& returns, int horizon, int window, double decay) {
  if (returns.empty()) return 0.0;
  const std::size_t count =
      window > 0 ? std::min(returns.size(), static_cast<std::size_t>(window)) : returns.size();
  Sum recent;
  for (std::size_t i = returns.size() - count; i < returns.size(); ++i) recent.add(returns[i]);
  const double rate = recent.value() / static_cast<double>(count);
  Sum out;
  for (int k = 0; k < horizon; ++k) out.add(rate * std::pow(decay, k));
  return out.value();
}

int trend_streak(const std::vector<double>& returns) {
  if (returns.empty() || returns.back() == 0.0) return 0;
  const bool rising = returns.back() > 0.0;
  int n = 0;
  for (auto it = returns.rbegin(); it != returns.rend(); ++it) {
    if (*it == 0.0 || (*it > 0.0) != rising) break;
    ++n;
  }
  return rising ? n : -n;
}

std::pair<double, double> points_stats(const std::vector<std::optional<int>>& points, int n) {
  const std::size_t last = std::min(points.size(), static_cast<std::size_t>(std::max(n, 0)));
  long long total = 0;
  std::size_t played = 0;
  for (std::size_t i = points.size() - last; i < points.size(); ++i) {
    if (points[i]) {
      total += *points[i];
      ++played;
    }
  }
  if (last == 0 || played == 0) return {0.0, 0.0};
  return {static_cast<double>(total) / static_cast<double>(played),
          static_cast<double>(played) / static_cast<double>(last)};
}

}  // namespace kb
