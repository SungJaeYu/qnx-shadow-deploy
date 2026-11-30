#include "shadow/application.h"
#include "shadow/io.hpp"
#include "interlock/interlock.h"
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <fcntl.h>
#include <string_view>
#include <thread>
#include <unistd.h>

int main(int argc, char** argv) {
    const bool qualification = argc == 8;
    if (argc != 5 && !qualification) {
        std::fputs("Usage: shadow-example-producer PROFILE FD SAMPLES PERIOD_MS\n"
                   "   or: shadow-example-producer PROFILE INPUT_FIFO SAMPLES PERIOD_MS JOURNAL INVALID_AT READY_FIFO\n",
                   stderr);
        return 2;
    }
    const std::string_view profile = argv[1];
    const int fd = qualification ? open(argv[2], O_WRONLY) : std::atoi(argv[2]);
    const unsigned samples = std::strtoul(argv[3], nullptr, 10);
    const unsigned period_ms = std::strtoul(argv[4], nullptr, 10);
    const auto invalid_at = qualification ? std::strtoul(argv[6], nullptr, 10) : 0;
    if ((profile != "range" && profile != "temperature" && profile != "interlock") ||
        fd < 0 || !samples || !period_ms) return 2;
    auto* journal = qualification ? std::fopen(argv[5], "w") : nullptr;
    if (qualification && !journal) return 2;
    if (qualification) {
        const int ready = open(argv[7], O_RDONLY);
        char marker[6];
        if (ready < 0 || !shadow::read_exact(ready, marker, sizeof(marker)) ||
            std::string_view(marker, sizeof(marker)) != "ready\n" || close(ready) == -1) return 2;
    }
    std::signal(SIGPIPE, SIG_IGN);
    const bool report_timing = std::getenv("SHADOW_APPLICATION_PRODUCER_TIMING") != nullptr;
    const auto origin = shadow::monotonic_ns();
    auto wake_due_ns = origin;
    const char* write_error = profile == "interlock" ? "interlock input write" :
        profile == "temperature" ? "scalar input write" : "range input write";
    for (unsigned i = 1; i <= samples; ++i) {
        const auto planned_ns = origin + (i - 1ULL) * period_ms * 1000000;
        if (qualification) {
            // Keep the release grid fixed even when an earlier wake-up slips.
            for (auto now = shadow::monotonic_ns(); now < planned_ns; now = shadow::monotonic_ns())
                std::this_thread::sleep_for(std::chrono::nanoseconds(planned_ns - now));
        }
        const auto sequence = i == invalid_at ? i + 1 : i;
        const auto acquired_ns = shadow::monotonic_ns();
        if (report_timing) {
            std::fprintf(stderr, "application_producer_timing sequence=%u wake_due_ns=%llu wake_ns=%llu\n",
                         sequence, static_cast<unsigned long long>(qualification ? planned_ns : wake_due_ns),
                         static_cast<unsigned long long>(acquired_ns));
        }
        bool written;
        if (profile == "interlock") {
            const unsigned pattern = journal ? ((i - 1) / 10) % 4 : (i >= 5 && i <= 13 ? 2 : i);
            const uint8_t contacts[]{static_cast<uint8_t>((pattern >> 1) & 1), static_cast<uint8_t>(pattern & 1)};
            written = !shadow_application_write(fd, INTERLOCK_CONTRACT, sequence, acquired_ns, contacts, sizeof(contacts));
        } else {
            char line[128];
            const auto size = profile == "range"
                ? std::snprintf(line, sizeof(line), "mm %u %llu 10250\n", sequence,
                                static_cast<unsigned long long>(acquired_ns))
                : std::snprintf(line, sizeof(line), "scalar enclosure-temp-v1 %u %llu %.17g\n", sequence,
                                static_cast<unsigned long long>(acquired_ns),
                                journal ? 22.0 + 0.01 * (i % 100 <= 50 ? i % 100 : 100 - i % 100)
                                        : 22.0 + 0.2 * ((acquired_ns - origin) / 1e9));
            written = size > 0 && static_cast<std::size_t>(size) < sizeof(line) && write(fd, line, size) == size;
        }
        const int write_errno = errno;
        if (report_timing) {
            const auto write_return_ns = shadow::monotonic_ns();
            std::fprintf(stderr, "application_producer_timing sequence=%u write_return_ns=%llu written=%u write_errno=%d\n",
                         sequence, static_cast<unsigned long long>(write_return_ns), written ? 1U : 0U,
                         written ? 0 : write_errno);
        }
        if (journal && (std::fprintf(journal, "%u %u %llu %llu %u\n", i, sequence,
                                    static_cast<unsigned long long>(planned_ns),
                                    static_cast<unsigned long long>(acquired_ns), written ? 1U : 0U) < 0 ||
                        std::fflush(journal) == EOF)) return 2;
        if (!written) {
            errno = write_errno;
            std::perror(write_error);
            return 1;
        }
        if (!qualification && i < samples) {
            if (report_timing) wake_due_ns = shadow::monotonic_ns() + period_ms * 1'000'000ULL;
            std::this_thread::sleep_for(std::chrono::milliseconds(period_ms));
        }
    }
    return journal && std::fclose(journal) == EOF ? 2 : 0;
}
