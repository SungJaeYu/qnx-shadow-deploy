#pragma once

#include "motion.hpp"

#include <algorithm>
#include <cmath>

namespace motion {
class SpeedModel {
public:
    explicit SpeedModel(const double (&weights)[4]) : weights_(weights) {}

    Sample estimate(std::uint64_t sequence, std::uint64_t acquired_ns, Sample sample) {
        const bool complete = sample.valid == (speed_valid | rate_valid);
        const auto dt_ns = acquired_ns > previous_ns_ ? acquired_ns - previous_ns_ : 0;
        const auto magnitude = std::abs(sample.speed);
        if (previous_complete_ && complete && sequence > previous_sequence_ && sequence - previous_sequence_ == 1 &&
            magnitude > 0 && dt_ns >= 50'000'000 && dt_ns <= 250'000'000) {
            const double correction = weights_[0] + weights_[1] * (magnitude / 3.0) +
                weights_[2] * ((magnitude - previous_magnitude_) / (6e-9 * dt_ns)) +
                weights_[3] * (std::abs(sample.rate) / 2.0);
            const auto corrected = std::clamp(magnitude + correction, 0.0, max_speed_mps);
            sample.speed = std::copysign(corrected, sample.speed);
        }
        previous_ns_ = acquired_ns;
        previous_sequence_ = sequence;
        previous_magnitude_ = magnitude;
        previous_complete_ = complete;
        return sample;
    }

private:
    const double (&weights_)[4];
    std::uint64_t previous_ns_ = 0;
    std::uint64_t previous_sequence_ = 0;
    double previous_magnitude_ = 0;
    bool previous_complete_ = false;
};
} // namespace motion
