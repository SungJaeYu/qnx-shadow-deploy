#include "shadow/trace_replay.hpp"
#include "shadow/application.h"
#include "shadow/config.hpp"
#include "shadow/io.hpp"
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <limits>
#include <locale>
#include <sstream>
#include <stdexcept>
#include <system_error>
#include <thread>
#include <time.h>
#include <vector>
#include <unistd.h>
#ifdef __QNXNTO__
#include <sys/neutrino.h>
#endif

namespace shadow {
namespace {
volatile std::sig_atomic_t replay_stopped = 0;
void stop_replay(int) { replay_stopped = 1; }

#ifdef __QNXNTO__
bool timer_tolerance_unavailable(int status) {
    return status == -EPERM || status == -ENOTSUP || status == -EINVAL || status == -ENOSYS;
}

int sleep_at_acquisition(std::uint64_t absolute_ns, const timespec& deadline) {
    constexpr std::uint64_t tolerance_ns = 50'000;
    static thread_local bool use_high_resolution = true;
    if (use_high_resolution) {
        std::uint64_t previous_ns = 0;
        const auto setup = TimerTimeout_r(CLOCK_MONOTONIC, TIMER_TOLERANCE,
                                          nullptr, &tolerance_ns, &previous_ns);
        auto status = setup;
        if (setup == 0) {
            status = TimerTimeout_r(CLOCK_MONOTONIC, TIMER_ABSTIME | _NTO_TIMEOUT_NANOSLEEP,
                                    nullptr, &absolute_ns, nullptr);
            // Restore the thread's own tolerance before resuming replay or falling back.
            int restore;
            do {
                restore = TimerTimeout_r(CLOCK_MONOTONIC, TIMER_TOLERANCE,
                                         nullptr, &previous_ns, nullptr);
            } while (restore == -EINTR);
            if (restore != 0)
                throw std::system_error(-restore, std::generic_category(), "restore replay timer tolerance");
        }
        if (!timer_tolerance_unavailable(status)) return -status;
        use_high_resolution = false;
    }
    return clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &deadline, nullptr);
}
#endif

void wait_for_acquisition(std::uint64_t acquired_ns) {
#ifdef __APPLE__
    wait_monotonic_until(acquired_ns, &replay_stopped);
#else
    // Limit the cancellation race between checking the flag and starting the sleep.
    constexpr std::uint64_t max_sleep_ns = 250'000'000;
    constexpr std::uint64_t second_ns = 1'000'000'000;
    for (auto now = monotonic_ns(); now < acquired_ns && !replay_stopped; now = monotonic_ns()) {
        const auto target = acquired_ns - now > max_sleep_ns ? now + max_sleep_ns : acquired_ns;
        const timespec deadline{static_cast<time_t>(target / second_ns), static_cast<long>(target % second_ns)};
#ifdef __QNXNTO__
        const auto status = target == acquired_ns
            ? sleep_at_acquisition(target, deadline)
            : clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &deadline, nullptr);
#else
        const auto status = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &deadline, nullptr);
#endif
        if (status && status != EINTR)
            throw std::system_error(status, std::generic_category(), "replay clock_nanosleep");
    }
#endif
}

struct ReplayTiming {
    std::uint64_t source_ns = 0, scheduled_ns = 0, wake_ns = 0, write_begin_ns = 0, write_end_ns = 0;
    int write_errno = 0;
    const char* result = "waiting";
};
struct ReplayTimings {
    explicit ReplayTimings(bool enabled) { if (enabled) rows.reserve(input_timing_capacity); }
    ~ReplayTimings() {
        unsigned sequence = 0;
        for (const auto& row : rows) {
            std::clog << "{\"type\":\"replay_input_timing\",\"sequence\":" << ++sequence
                      << ",\"source_ns\":" << row.source_ns << ",\"scheduled_ns\":" << row.scheduled_ns
                      << ",\"wake_ns\":" << row.wake_ns << ",\"write_begin_ns\":" << row.write_begin_ns
                      << ",\"write_end_ns\":" << row.write_end_ns << ",\"write_errno\":" << row.write_errno
                      << ",\"result\":\"" << row.result << "\"}\n";
        }
        if (!rows.empty()) std::clog.flush();
    }
    std::vector<ReplayTiming> rows;
};
int nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return 10 + c - 'a';
    if (c >= 'A' && c <= 'F') return 10 + c - 'A';
    return -1;
}
void await_broker(const char* path) {
    const auto timeout = monotonic_ns() + 10'000'000'000ULL;
    while (access(path, F_OK) != 0) {
        if (errno != ENOENT || monotonic_ns() >= timeout)
            throw std::runtime_error("broker readiness marker unavailable");
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
}
} // namespace

int replay_trace(const char* profile, const char* path, const char* ready_path, bool timing) {
    const auto config = read_service_config(profile);
    const auto& app = config.contract.application;
    if (config.deployment != DeploymentMode::observe || app.id.empty())
        throw std::invalid_argument("CSV comparison requires deployment=observe and an application contract");
    const auto header = app.scalar() ? "source_ns," + app.quantity + "[" + app.unit + "]" :
                                       "source_ns,payload_hex[" + app.id + "]";
    std::ifstream input(path);
    if (!input) throw std::invalid_argument("cannot open CSV recording: " + std::string(path));
    char buffer[514];
    std::string line;
    const auto read_line = [&] {
        if (!input.getline(buffer, sizeof(buffer))) {
            if (input.eof() && !input.gcount()) return false;
            throw std::invalid_argument("CSV read failed or row exceeds 512 bytes");
        }
        const auto length = input.gcount() - (input.eof() ? 0 : 1);
        if (length > 512) throw std::invalid_argument("CSV row exceeds 512 bytes");
        line.assign(buffer, static_cast<std::size_t>(length));
        if (!line.empty() && line.back() == '\r') line.pop_back();
        return true;
    };
    if (!read_line() || line != header) {
        const std::string prefix = "source_ns,";
        const auto bracket = line.find('[', prefix.size());
        if (line.compare(0, prefix.size(), prefix) == 0 && bracket != std::string::npos &&
            bracket + 1 < line.size() && line.back() == ']' && line.find(',', prefix.size()) == std::string::npos) {
            const auto name = line.substr(prefix.size(), bracket - prefix.size());
            const auto tag = line.substr(bracket + 1, line.size() - bracket - 2);
            const auto expected_name = app.scalar() ? app.quantity : "payload_hex";
            if (name != expected_name)
                throw std::invalid_argument("CSV unknown field '" + name + "'. Expected '" + expected_name + "'");
            const auto expected_tag = app.scalar() ? app.unit : app.id;
            const auto kind = app.scalar() ? "unit" : "payload contract";
            throw std::invalid_argument(std::string("CSV ") + kind + " mismatch for " + name +
                                        ": got '" + tag + "', expected '" + expected_tag + "'");
        }
        throw std::invalid_argument("expected CSV header " + header);
    }
    ReplayTimings timings(timing);
    if (timing) {
        std::signal(SIGTERM, stop_replay);
        std::signal(SIGINT, stop_replay);
        std::signal(SIGPIPE, SIG_IGN);
    }
    std::uint64_t first = 0, previous = 0, origin = 0;
    unsigned count = 0;
    while ((!timing || !replay_stopped) && read_line()) {
        ++count;
        const auto error = [&](const char* why) {
            return std::invalid_argument("CSV row " + std::to_string(count + 1) + ": " + why);
        };
        const auto comma = line.find(',');
        if (count > 1000000 || comma == std::string::npos || line.find(',', comma + 1) != std::string::npos)
            throw error("expected one timestamp and one value, maximum 1000000 records");
        std::uint64_t source_ns = 0;
        const auto time = std::from_chars(line.data(), line.data() + comma, source_ns);
        if (time.ec != std::errc{} || time.ptr != line.data() + comma)
            throw error("expected unsigned source_ns");
        if (count > 1 && source_ns <= previous)
            throw error("nonmonotonic source_ns. Expected a timestamp greater than the previous row");
        const auto field = line.substr(comma + 1);
        Payload bytes{};
        double value = 0;
        if (app.scalar()) {
            std::istringstream number(field);
            number.imbue(std::locale::classic());
            if (!(number >> std::noskipws >> value) || !number.eof() || !std::isfinite(value))
                throw error("expected a finite scalar");
        } else {
            if (field.size() != 2 * app.input_size()) throw error("wrong payload size");
            for (unsigned i = 0; i < app.input_size(); ++i) {
                const int high = nibble(field[2 * i]), low = nibble(field[2 * i + 1]);
                if (high < 0 || low < 0) throw error("invalid payload hex");
                bytes[i] = static_cast<std::uint8_t>(16 * high + low);
            }
        }
        if (count == 1) {
            first = source_ns;
            if (ready_path) { await_broker(ready_path); origin = monotonic_ns(); }
        }
        previous = source_ns;
        const auto offset = source_ns - first;
        if (offset > static_cast<std::uint64_t>(std::numeric_limits<std::int64_t>::max()) ||
            offset > std::numeric_limits<std::uint64_t>::max() - origin)
            throw error("source interval out of range");
        if (!ready_path) continue;
        const auto acquired = origin + offset;
        ReplayTiming* measurement = nullptr;
        if (timing && count <= input_timing_capacity) {
            timings.rows.push_back({source_ns, acquired});
            measurement = &timings.rows.back();
        }
        wait_for_acquisition(acquired);
        if (timing && replay_stopped) {
            if (measurement) measurement->result = "stopped_before_wake";
            break;
        }
        const auto wake = monotonic_ns();
        if (measurement) measurement->wake_ns = wake;
        const auto age_ns = wake - acquired;
        if (!timing && age_ns >= config.contract.deadline_ns * 3 / 4)
            std::cerr << "replay wake after IPC cutoff: sequence=" << count << " age_ns=" << age_ns << '\n';
        bool written;
        if (app.scalar()) {
            char record[192];
            const int length = std::snprintf(record, sizeof(record), "scalar %s %u %llu %.17g\n",
                app.id.c_str(), count, static_cast<unsigned long long>(acquired), value);
            if (length < 0 || static_cast<std::size_t>(length) >= sizeof(record))
                throw error("scalar pipe record too large");
            if (measurement) measurement->write_begin_ns = monotonic_ns();
            written = write_exact(STDOUT_FILENO, record, static_cast<std::size_t>(length));
        } else {
            if (measurement) measurement->write_begin_ns = monotonic_ns();
            written = shadow_application_write(STDOUT_FILENO, app.id.c_str(), count, acquired,
                                               bytes.data(), app.input_size()) == 0;
        }
        if (measurement) {
            measurement->write_errno = written ? 0 : errno;
            measurement->write_end_ns = monotonic_ns();
            measurement->result = written ? "written" : "write_failed";
        }
        if (!written) throw error(app.scalar() ? "scalar pipe write failed" : "native pipe write failed");
    }
    if (timing && replay_stopped) return 130;
    if (input.bad() || !count) throw std::invalid_argument("empty or unreadable CSV recording");
    if (!ready_path) std::cout << count << '\n';
    return 0;
}
} // namespace shadow
