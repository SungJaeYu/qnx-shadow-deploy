#include "shadow/application.h"
#include <chrono>
#include <cstring>
#include <string_view>
#include <thread>
#include <unistd.h>

namespace {
int update(void* context, uint64_t, uint64_t, const uint8_t* input, uint8_t* output) {
    const auto mode = *static_cast<const std::string_view*>(context);
    double value = 0;
    std::memcpy(&value, input, sizeof(value));
    // The test arms this only after the worker completes replay.
    if (access("arm-fault", F_OK) == 0) {
        if (mode == "slow") std::this_thread::sleep_for(std::chrono::seconds(1));
        if (mode == "disconnect") return 0;
        if (mode == "semantic") value += 10;
    }
    const double estimate[]{value, 0};
    std::memcpy(output, estimate, sizeof(estimate));
    return 1;
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 3 || std::strcmp(argv[1], "enclosure-temp-v1") != 0) return 2;
    std::string_view mode = argv[2];
    return shadow_application_worker(argv[1], sizeof(double), 2 * sizeof(double), update, &mode);
}
