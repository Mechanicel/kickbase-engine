#pragma once
#include <cmath>

namespace kb {

// Compensated (Neumaier) summation, the same as Python 3.12's sum() for floats. Using it keeps the
// kernel's totals bit-identical to the Python reference, so ties are decided the same way.
class Sum {
 public:
  void add(double x) {
    const double t = total_ + x;
    if (std::fabs(total_) >= std::fabs(x)) {
      lost_ += (total_ - t) + x;
    } else {
      lost_ += (x - t) + total_;
    }
    total_ = t;
  }
  double value() const { return total_ + lost_; }

 private:
  double total_ = 0.0;
  double lost_ = 0.0;
};

}  // namespace kb
