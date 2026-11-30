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
#include <thread>
#include <unistd.h>

namespace shadow {
namespace {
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

int replay_trace(const char* profile, const char* path, const char* ready_path) {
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
    std::uint64_t first = 0, previous = 0, origin = 0;
    unsigned count = 0;
    while (read_line()) {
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
        wait_monotonic_until(acquired);
        const auto age_ns = monotonic_ns() - acquired;
        if (age_ns >= config.contract.deadline_ns * 3 / 4)
            std::cerr << "replay wake after IPC cutoff: sequence=" << count << " age_ns=" << age_ns << '\n';
        if (app.scalar()) {
            char record[192];
            const int length = std::snprintf(record, sizeof(record), "scalar %s %u %llu %.17g\n",
                app.id.c_str(), count, static_cast<unsigned long long>(acquired), value);
            if (length < 0 || static_cast<std::size_t>(length) >= sizeof(record) ||
                !write_exact(STDOUT_FILENO, record, static_cast<std::size_t>(length)))
                throw error("scalar pipe write failed");
        } else if (shadow_application_write(STDOUT_FILENO, app.id.c_str(), count, acquired,
                                            bytes.data(), app.input_size()) != 0) {
            throw error("native pipe write failed");
        }
    }
    if (input.bad() || !count) throw std::invalid_argument("empty or unreadable CSV recording");
    if (!ready_path) std::cout << count << '\n';
    return 0;
}
} // namespace shadow
