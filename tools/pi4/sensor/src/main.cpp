#include "measurement.hpp"
#include <reader_bus.hpp>

#include <charconv>
#include <cinttypes>
#include <cstdio>
#include <cstring>
#include <system_error>
#include <unistd.h>
#include <stdexcept>
#include <string_view>

namespace {

struct Options {
    bool wire = false;
    bool triggered = false;
    unsigned period_ms = 100;
    int ready_fd = -1;
};

void usage(FILE *stream) {
    std::fputs("Usage: vl53l0x-reader [--period-ms 60..10000] "
               "[--wire [--triggered] [--ready-fd FD]]\n"
               "Default mode prints distance in mm. --wire emits live-range records.\n"
               "--triggered waits for 'g\\n' on stdin before each acquisition.\n", stream);
}

unsigned number(std::string_view text) {
    unsigned value;
    const auto result = std::from_chars(text.data(), text.data() + text.size(), value);
    if (result.ec != std::errc{} || result.ptr != text.data() + text.size()) {
        throw std::invalid_argument("expected a decimal integer");
    }
    return value;
}

Options parse_options(int argc, char **argv) {
    Options options;
    for (int i = 1; i < argc; ++i) {
        const std::string_view arg(argv[i]);
        if (arg == "--wire") {
            options.wire = true;
        } else if (arg == "--triggered") {
            options.triggered = true;
        } else if (arg == "--period-ms" && i + 1 < argc) {
            options.period_ms = number(argv[++i]);
            if (options.period_ms < 60 || options.period_ms > 10'000) {
                throw std::invalid_argument("period must be in 60..10000 ms");
            }
        } else if (arg == "--ready-fd" && i + 1 < argc) {
            const unsigned fd = number(argv[++i]);
            if (fd < 3 || fd > INT32_MAX) {
                throw std::invalid_argument("ready fd must be above 2");
            }
            options.ready_fd = static_cast<int>(fd);
        } else {
            throw std::invalid_argument("unknown or incomplete option");
        }
    }
    if (!options.wire && (options.triggered || options.ready_fd != -1)) {
        throw std::invalid_argument("trigger and readiness options require --wire");
    }
    return options;
}

bool receive_trigger() {
    const int trigger = std::getchar();
    if (trigger == EOF && std::feof(stdin)) {
        return false;
    }
    if (trigger != 'g' || std::getchar() != '\n') {
        throw std::runtime_error("expected acquisition trigger 'g\\n'");
    }
    return true;
}

void ready(int fd) {
    if (fd < 0) {
        return;
    }
    const char marker[] = "READY\n";
    ssize_t wrote;
    do {
        wrote = ::write(fd, marker, sizeof(marker) - 1);
    } while (wrote == -1 && errno == EINTR);
    const int status = errno;
    ::close(fd);
    if (wrote != sizeof(marker) - 1) {
        throw std::system_error(wrote < 0 ? status : EIO, std::generic_category(),
                                "report sensor readiness");
    }
}

void run(const Options &options, RegisterBus &bus) {
    VL53L0X sensor(bus);
    sensor.setTimeout(80);
    if (!sensor.init()) {
        throw std::runtime_error("VL53L0X identity or reference calibration failed");
    }
    if (!sensor.setMeasurementTimingBudget(33'000)) {
        throw std::runtime_error("cannot configure VL53L0X timing budget");
    }

    if (options.wire) {
        // A warm-up result must never appear on the broker pipe.
        bool valid = false;
        for (unsigned attempt = 0; attempt < 5 && !valid; ++attempt) {
            valid = acquire(sensor).valid();
        }
        if (!valid) {
            throw std::runtime_error("VL53L0X warm-up found no valid target");
        }
        ready(options.ready_fd);
    }

    uint64_t previous_ns = 0;
    uint64_t sequence = 1;
    while (!options.triggered || receive_trigger()) {
        if (previous_ns != 0) {
            // In wire mode, begin the shot at or after the broker's next read release.
            const unsigned lead_ms = options.wire ? 0 : 33;
            sleep_until(previous_ns + uint64_t(options.period_ms - lead_ms) * 1'000'000);
        }

        const Measurement sample = acquire(sensor);
        if (sample.acquired_ns <= previous_ns) {
            throw std::runtime_error("monotonic acquisition timestamp did not advance");
        }
        previous_ns = sample.acquired_ns;
        if (!sample.valid()) {
            std::fprintf(stderr, "vl53l0x-reader: discarded range status %u\n", sample.status);
            if (options.wire) {
                throw std::runtime_error("invalid live range sample");
            }
            continue;
        }

        const int result = options.wire
            ? std::printf("mm %" PRIu64 " %" PRIu64 " %u\n",
                          sequence++, sample.acquired_ns, sample.range_mm)
            : std::printf("%u mm\n", sample.range_mm);
        if (result < 0 || std::fflush(stdout) != 0) {
            throw std::runtime_error("cannot publish range");
        }
    }
}

} // namespace

int main(int argc, char **argv) {
    if (argc == 2 && std::strcmp(argv[1], "--help") == 0) {
        usage(stdout);
        return 0;
    }
    try {
        const auto options = parse_options(argc, argv);
        ReaderBus bus;
        run(options, bus);
    } catch (const std::exception &error) {
        std::fprintf(stderr, "vl53l0x-reader: %s\n", error.what());
        return 1;
    }
    return 0;
}
