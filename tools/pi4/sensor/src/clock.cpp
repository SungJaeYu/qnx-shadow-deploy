#include "vendor/VL53L0X.h"

#include <cerrno>
#include <ctime>
#include <system_error>

uint64_t monotonic_ns() {
    timespec now{};
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
        throw std::system_error(errno, std::generic_category(), "CLOCK_MONOTONIC");
    }
    return uint64_t(now.tv_sec) * 1'000'000'000 + uint64_t(now.tv_nsec);
}

void sleep_until(uint64_t deadline_ns) {
    const timespec deadline{time_t(deadline_ns / 1'000'000'000),
                            long(deadline_ns % 1'000'000'000)};
    int status;
    do {
        status = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &deadline, nullptr);
    } while (status == EINTR);
    if (status != 0) {
        throw std::system_error(status, std::generic_category(), "clock_nanosleep");
    }
}
