#include "model_estimator.hpp"

#include <cmath>
#include <cstdio>
#include <cstdlib>

namespace {
void check(motion::SpeedModel& model, std::uint64_t sequence, std::uint64_t ms,
           motion::Sample sample, double speed) {
    const auto result = model.estimate(sequence, ms * 1'000'000, sample);
    if (!std::isfinite(result.speed) || std::abs(result.speed - speed) > 1e-12 ||
        std::signbit(result.speed) != std::signbit(speed) ||
        result.rate != sample.rate || result.valid != sample.valid || result.rate_age_us != sample.rate_age_us) {
        std::fprintf(stderr, "sample %llu: expected speed %.12g and unchanged motion metadata, got %.12g\n",
                     static_cast<unsigned long long>(sequence), speed, result.speed);
        std::exit(1);
    }
}
} // namespace

int main() {
    const double weights[]{0.25, -0.3, 0.6, -0.2};
    motion::SpeedModel model(weights);
    const motion::Sample reverse{-2.0, -1.0, 3, 25'000};
    check(model, 1, 100, {1.0, 1.0, 3, 0}, 1.0);
    check(model, 2, 200, reverse, -2.95);
    check(model, 3, 300, {2.5, 0.0, 1, 0}, 2.5);
    check(model, 4, 400, reverse, -2.0);
    check(model, 5, 500, reverse, -1.95);
    check(model, 7, 600, reverse, -2.0);
    check(model, 8, 600, reverse, -2.0);
    check(model, 9, 901, reverse, -2.0);
    check(model, 10, 951, {-0.0, 1.0, 3, 0}, -0.0);
    check(model, 11, 1201, reverse, -(2.0 + 0.25 - 0.2 + 0.8 - 0.1));

    const double large[]{64.0, 0.0, 0.0, 0.0};
    motion::SpeedModel clamped(large);
    check(clamped, 1, 100, {90.0, 0.0, 3, 0}, 90.0);
    check(clamped, 2, 200, {90.0, 0.0, 3, 0}, motion::max_speed_mps);
    const double negative[]{-64.0, 0.0, 0.0, 0.0};
    motion::SpeedModel zero(negative);
    check(zero, 1, 100, reverse, -2.0);
    check(zero, 2, 200, reverse, -0.0);
}
