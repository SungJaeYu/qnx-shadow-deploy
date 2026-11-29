#include "motion.hpp"
#include "shadow/application.h"
#include <cmath>
#include <cstring>

#ifndef MOTION_SMOOTHING_SECONDS
#define MOTION_SMOOTHING_SECONDS 0.0
#endif

namespace {
struct Filter { motion::Sample previous{}; std::uint64_t last_ns = 0; };

int update(void* state, std::uint64_t, std::uint64_t acquired_ns,
           const std::uint8_t* input, std::uint8_t* output) {
    auto& filter = *static_cast<Filter*>(state);
    auto sample = motion::decode(input);
    constexpr double tau = MOTION_SMOOTHING_SECONDS;
    if constexpr (tau > 0) {
        if (filter.last_ns && acquired_ns > filter.last_ns) {
            const double dt = (acquired_ns - filter.last_ns) * 1e-9;
            const double alpha = -std::expm1(-dt / tau);
            const auto continuous = filter.previous.valid & sample.valid;
            if (continuous & motion::speed_valid)
                sample.speed = filter.previous.speed + alpha * (sample.speed - filter.previous.speed);
            if (continuous & motion::rate_valid)
                sample.rate = filter.previous.rate + alpha * (sample.rate - filter.previous.rate);
        }
    }
    motion::encode(output, sample);
    filter = {sample, acquired_ns};
    return 1;
}
}
int main(int argc, char** argv) {
    if (argc != 2 || std::strcmp(argv[1], motion::contract)) return 2;
    Filter filter;
    return shadow_application_worker(motion::contract, motion::size, motion::size, update, &filter);
}
