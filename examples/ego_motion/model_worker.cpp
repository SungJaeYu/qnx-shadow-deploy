#include "model_estimator.hpp"
#include "motion_model_data.hpp"
#include "shadow/application.h"

#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>

namespace {
int update(void* state, std::uint64_t sequence, std::uint64_t acquired_ns,
           const std::uint8_t* input, std::uint8_t* output) {
    auto& model = *static_cast<motion::SpeedModel*>(state);
    const auto sample = motion::decode(input);
    if (!std::isfinite(sample.speed) || !std::isfinite(sample.rate)) return 0;
    motion::encode(output, model.estimate(sequence, acquired_ns, sample));
    return 1;
}

void benchmark() {
    motion::SpeedModel model(model_artifact::weights);
    constexpr std::uint64_t warmup = 1000;
    constexpr std::uint64_t iterations = 1'000'000;
    const auto estimate = [&](std::uint64_t i) {
        const motion::Sample sample{0.5 + (i % 21) * 0.01, 0.05, 3, 0};
        return model.estimate(i + 1, (i + 1) * 100'000'000, sample).speed;
    };
    double checksum = 0;
    const auto warmup_start = std::chrono::steady_clock::now();
    for (std::uint64_t i = 0; i < warmup; ++i) checksum += estimate(i);
    const auto start = std::chrono::steady_clock::now();
    for (auto i = warmup; i < warmup + iterations; ++i) checksum += estimate(i);
    const auto elapsed = std::chrono::steady_clock::now() - start;
    const double warmup_ns = std::chrono::duration<double, std::nano>(start - warmup_start).count();
    const double elapsed_ns = std::chrono::duration<double, std::nano>(elapsed).count();
    std::printf("{\"model_sha256\":\"%s\",\"warmup_iterations\":%llu,\"warmup_ns\":%.0f,\"iterations\":%llu,"
                "\"elapsed_ns\":%.0f,\"mean_ns\":%.3f,\"checksum\":%.10f}\n",
                model_artifact::sha256, static_cast<unsigned long long>(warmup),
                warmup_ns, static_cast<unsigned long long>(iterations), elapsed_ns, elapsed_ns / iterations, checksum);
}
} // namespace

int main(int argc, char** argv) {
    if (argc == 2 && !std::strcmp(argv[1], "--model-info")) {
        const auto& bytes = model_artifact::bytes;
        return std::fwrite(bytes, 1, sizeof(bytes), stdout) == sizeof(bytes) ? 0 : 1;
    }
    if (argc == 2 && !std::strcmp(argv[1], "--benchmark")) {
        benchmark();
        return 0;
    }
    if (argc != 3 || std::strcmp(argv[1], motion::contract) || std::strcmp(argv[2], model_artifact::sha256)) {
        std::fprintf(stderr, "motion-model: incompatible contract or model identity (expected %s %s)\n",
                     motion::contract, model_artifact::sha256);
        return 2;
    }
    motion::SpeedModel model(model_artifact::weights);
    return shadow_application_worker(motion::contract, motion::size, motion::size, update, &model);
}
