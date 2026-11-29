#include "shadow/application.h"
#include "shadow/io.hpp"
#include "interlock/interlock.h"
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <csignal>
#include <string_view>
#include <thread>
#include <unistd.h>

int main(int argc, char** argv) {
    if (argc != 5) {
        std::fprintf(stderr, "Usage: shadow-example-producer temperature|interlock FD SAMPLES PERIOD_MS\n");
        return 2;
    }
    const std::string_view profile = argv[1];
    const int fd = std::atoi(argv[2]);
    const unsigned samples = std::strtoul(argv[3], nullptr, 10);
    const unsigned period_ms = std::strtoul(argv[4], nullptr, 10);
    if ((profile != "temperature" && profile != "interlock") || fd < 0 || !samples || !period_ms) return 2;
    std::signal(SIGPIPE, SIG_IGN);
    const auto origin = shadow::monotonic_ns();
    for (unsigned i = 1; i <= samples; ++i) {
        const auto acquired_ns = shadow::monotonic_ns();
        if (profile == "temperature") {
            char line[128];
            const auto size = std::snprintf(line, sizeof(line), "scalar enclosure-temp-v1 %u %llu %.17g\n",
                i, static_cast<unsigned long long>(acquired_ns), 22.0 + 0.2 * ((acquired_ns - origin) / 1e9));
            if (size <= 0 || static_cast<std::size_t>(size) >= sizeof(line) ||
                write(fd, line, size) != size) {
                std::perror("scalar input write");
                return 1;
            }
        } else {
            // Keep the interlock open in the handoff window. Exercise every
            // contact combination before and after it.
            const unsigned pattern = i >= 5 && i <= 13 ? 2 : i;
            const uint8_t contacts[]{static_cast<uint8_t>((pattern >> 1) & 1), static_cast<uint8_t>(pattern & 1)};
            if (shadow_application_write(fd, INTERLOCK_CONTRACT, i, acquired_ns, contacts, sizeof(contacts))) {
                std::perror("interlock input write");
                return 1;
            }
        }
        if (i < samples) std::this_thread::sleep_for(std::chrono::milliseconds(period_ms));
    }
}
