#include "shadow/application.h"
#include <cmath>
#include <cstring>

#ifndef SHADOW_SCALAR_ALPHA
#define SHADOW_SCALAR_ALPHA 1.0
#endif

namespace {
struct State {
    double estimate = 0;
    uint64_t previous_ns = 0;
};

int update(void* context, uint64_t, uint64_t acquired_ns, const uint8_t* input, uint8_t* output) {
    auto& state = *static_cast<State*>(context);
    double measurement = 0;
    std::memcpy(&measurement, input, sizeof(measurement));
    if (!std::isfinite(measurement) || acquired_ns <= state.previous_ns) return 0;
    const double previous = state.estimate;
    state.estimate = state.previous_ns ? previous + SHADOW_SCALAR_ALPHA * (measurement - previous) : measurement;
    const double rate = state.previous_ns
        ? (state.estimate - previous) / ((acquired_ns - state.previous_ns) / 1e9) : 0;
    const double estimate[]{state.estimate, rate};
    std::memcpy(output, estimate, sizeof(estimate));
    state.previous_ns = acquired_ns;
    return 1;
}
}

int main(int argc, char** argv) {
    if (argc != 4) return 2;
    State state;
    return shadow_application_worker(argv[3], sizeof(double), 2 * sizeof(double), update, &state);
}
