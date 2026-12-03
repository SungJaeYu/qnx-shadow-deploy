#include "shadow/config.hpp"
#include "shadow/continuity.hpp"
#include "shadow/control.hpp"
#include "shadow/deployment_state.hpp"
#include "shadow/io.hpp"
#include "shadow/live_range.hpp"
#include "shadow/live_application.hpp"
#include "shadow/policy.hpp"
#include "shadow/process.hpp"
#include "shadow/schedule.hpp"
#include "shadow/staging.hpp"
#include "shadow/trace_replay.hpp"
#include <algorithm>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cmath>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <fcntl.h>
#include <future>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <optional>
#include <poll.h>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <sys/stat.h>
#include <system_error>
#include <thread>
#include <unistd.h>
#include <vector>
#ifdef __APPLE__
#include <libproc.h>
#endif

#ifdef SHADOW_APPLICATION_FIELD_RULES
extern "C" const char* shadow_application_field_rules_json();
#endif

namespace {
volatile std::sig_atomic_t interrupted = 0;
void stop(int) { interrupted = 1; }
unsigned number(const std::string& text) {
    std::size_t used = 0;
    const auto value = std::stoul(text, &used);
    if (used != text.size() || text.empty() || text[0] == '-' || value > 1000000)
        throw std::invalid_argument("Invalid numeric argument");
    return static_cast<unsigned>(value);
}
std::vector<double> load_sensor_trace(const std::string& path, unsigned samples) {
    constexpr unsigned max_samples = 100000;
    constexpr unsigned max_line_bytes = 16;
    constexpr int max_position_mm = 1000000;
    if (samples > max_samples) throw std::invalid_argument("sensor trace supports at most 100000 samples");

    const int fd = ::open(path.c_str(), O_RDONLY | O_NONBLOCK);
    if (fd == -1) throw std::invalid_argument("cannot open sensor trace");
    struct stat info{};
    if (::fstat(fd, &info) == -1 || !S_ISREG(info.st_mode)) {
        ::close(fd);
        throw std::invalid_argument("sensor trace must be a regular file");
    }
    const auto close_file = [](std::FILE* file) { std::fclose(file); };
    std::unique_ptr<std::FILE, decltype(close_file)> stream(::fdopen(fd, "rb"), close_file);
    if (!stream) {
        ::close(fd);
        throw std::invalid_argument("cannot read sensor trace");
    }

    std::vector<double> positions;
    positions.reserve(samples);
    for (unsigned i = 1; i <= samples; ++i) {
        char line[max_line_bytes];
        unsigned length = 0;
        int ch = std::fgetc(stream.get());
        while (ch != '\n' && ch != EOF && length < sizeof(line)) {
            line[length++] = static_cast<char>(ch);
            ch = std::fgetc(stream.get());
        }
        int position_mm = 0;
        const auto parsed = std::from_chars(line, line + length, position_mm);
        if (ch != '\n' || parsed.ec != std::errc{} || parsed.ptr != line + length ||
            position_mm < -max_position_mm || position_mm > max_position_mm)
            throw std::invalid_argument("invalid sensor trace sample at line " + std::to_string(i));
        positions.push_back(position_mm / 1000.0);
    }
    if (std::fgetc(stream.get()) != EOF || std::ferror(stream.get()))
        throw std::invalid_argument("sensor trace read failed or contains more than --samples rows");
    return positions;
}
bool same_pipe(int first, int second) {
    struct stat a{}, b{};
    return ::fstat(first, &a) == 0 && S_ISFIFO(a.st_mode) &&
           ::fstat(second, &b) == 0 && S_ISFIFO(b.st_mode) &&
           a.st_dev == b.st_dev && a.st_ino == b.st_ino;
}

bool aliases_range_pipe(int reader, int other) {
    if (reader == other || same_pipe(reader, other)) return true;
#ifdef __APPLE__
    // Darwin assigns different stat identities to the ends of an anonymous pipe.
    pipe_fdinfo input{}, endpoint{};
    return ::proc_pidfdinfo(::getpid(), reader, PROC_PIDFDPIPEINFO, &input, sizeof(input)) == sizeof(input) &&
           ::proc_pidfdinfo(::getpid(), other, PROC_PIDFDPIPEINFO, &endpoint, sizeof(endpoint)) == sizeof(endpoint) &&
           input.pipeinfo.pipe_peerhandle != 0 &&
           input.pipeinfo.pipe_peerhandle == endpoint.pipeinfo.pipe_handle;
#else
    return false;
#endif
}

struct PipeAliases {
    bool stdout_pipe = false;
    bool stderr_pipe = false;
};

PipeAliases pipe_aliases(int argc, char** argv, std::string_view option) {
    PipeAliases aliases;
    const bool range_input = option != "--output-fd";
    for (int i = 1; i + 1 < argc; ++i) {
        if (std::string_view(argv[i]) != option) continue;
        // Check every occurrence before parsing can print help or an error. The
        // decimal prefix protects the pipe even when the actual value is invalid.
        char* end = nullptr;
        const long value = std::strtol(argv[i + 1], &end, 10);
        if (end == argv[i + 1] || value < 0 || value > std::numeric_limits<int>::max()) continue;
        const int fd = static_cast<int>(value);
        if (range_input) {
            aliases.stdout_pipe |= aliases_range_pipe(fd, STDOUT_FILENO);
            aliases.stderr_pipe |= aliases_range_pipe(fd, STDERR_FILENO);
        } else {
            aliases.stdout_pipe |= fd == STDOUT_FILENO || same_pipe(fd, STDOUT_FILENO);
            aliases.stderr_pipe |= fd == STDERR_FILENO || same_pipe(fd, STDERR_FILENO);
        }
    }
    return aliases;
}

constexpr std::uint64_t telemetry_shutdown_grace_ns = 20'000'000;

struct AuthorityWriteTiming {
    std::uint64_t start_ns = 0;
    std::uint64_t end_ns = 0;
    const char* outcome = nullptr;
};

struct AtomicPipe {
    int fd;
    std::size_t record_limit;

    static AtomicPipe prepare(int fd) {
        struct stat info{};
        const int flags = ::fcntl(fd, F_GETFL);
        if (flags == -1 || (flags & O_ACCMODE) != O_WRONLY ||
            ::fstat(fd, &info) == -1 || !S_ISFIFO(info.st_mode))
            return {fd, 0};
        const auto limit = ::fpathconf(fd, _PC_PIPE_BUF);
        if (limit <= 0 || ::fcntl(fd, F_SETFL, flags | O_NONBLOCK) == -1) return {fd, 0};
        return {fd, static_cast<std::size_t>(limit)};
    }

    const char* write_record(const std::string& record, AuthorityWriteTiming* timing) const {
        if (record.size() > record_limit) return "output_record_too_large";
        if (timing) timing->start_ns = shadow::monotonic_ns();
        const auto count = ::write(fd, record.data(), record.size());
        const int error = count < 0 ? errno : 0;
        if (timing) {
            timing->end_ns = shadow::monotonic_ns();
            timing->outcome = count == static_cast<ssize_t>(record.size()) ? "accepted" : "rejected";
        }
        if (count == static_cast<ssize_t>(record.size())) return nullptr;
        if (error == EAGAIN || error == EWOULDBLOCK) return "output_pipe_full";
        if (error == EPIPE) return "output_reader_disconnected";
        if (error == EINTR) return "output_write_interrupted";
        return "output_write_failed";
    }
};

class Telemetry {
public:
    Telemetry(bool split, bool disabled)
        : stream(split ? static_cast<std::ostream&>(record_) : std::cout),
          split_(split), disabled_(disabled) {}

    void emit() {
        if (!split_) {
            stream.flush();
            return;
        }
        if (!disabled_) {
            resume_pending();
            if (pipe_failed_ || !pending_.empty()) {
                ++dropped;
            } else {
                pending_ = record_.str();
                resume_pending();
                // If no bytes were sent, dropping the entire row leaves nothing to finish.
                if (!pending_.empty() && pending_offset_ == 0) {
                    ++dropped;
                    pending_.clear();
                }
            }
        }
        record_.str({});
    }

    void drain(std::uint64_t deadline_ns) {
        while (!pending_.empty()) {
            const auto now = shadow::monotonic_ns();
            if (now >= deadline_ns) break;
            const auto wait_ms = static_cast<int>((deadline_ns - now + 999'999) / 1'000'000);
            pollfd fd{STDOUT_FILENO, POLLOUT, 0};
            if (::poll(&fd, 1, wait_ms) <= 0 || !(fd.revents & POLLOUT)) break;
            resume_pending();
        }
        if (!pending_.empty()) abandon_pending();
    }

private:
    void resume_pending() {
        if (pending_.empty()) return;
        const auto count = ::write(STDOUT_FILENO, pending_.data() + pending_offset_,
                                   pending_.size() - pending_offset_);
        if (count > 0) {
            pending_offset_ += static_cast<std::size_t>(count);
            if (pending_offset_ == pending_.size()) {
                pending_.clear();
                pending_offset_ = 0;
            }
        } else if (count == 0 || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
            abandon_pending();
        }
    }

    void abandon_pending() {
        ++dropped;
        pending_.clear();
        pending_offset_ = 0;
        // A partial row may be visible. Never append another row to its prefix.
        pipe_failed_ = true;
    }

    std::ostringstream record_;
public:
    std::ostream& stream;
    std::uint64_t dropped = 0;
private:
    bool split_;
    bool disabled_;
    bool pipe_failed_ = false;
    std::string pending_;
    std::size_t pending_offset_ = 0;
};

void value(std::ostream& out, double x) {
    if (std::isfinite(x)) out << x;
    else out << "null";
}
void milliseconds(std::ostream& out, std::optional<std::uint64_t> ns) {
    if (ns) out << static_cast<double>(*ns) / 1e6;
    else out << "null";
}
constexpr unsigned phase_timing_capacity = 4096;
struct WorkerPhaseTiming {
    shadow::WorkerExchangeTiming exchange;
    shadow::WorkerPromiseTiming promise;
    std::uint64_t future_wait_ns = 0;
    std::uint64_t future_return_ns = 0;
    std::uint64_t retirement_start_ns = 0;
    std::uint64_t retirement_end_ns = 0;
};
struct ApplicationInputTiming {
    std::uint64_t scheduled_release_ns = 0;
    std::uint64_t receive_start_ns = 0;
    std::uint64_t receive_deadline_ns = 0;
    std::uint64_t frame_completed_ns = 0;
    std::uint64_t admission_ns = 0;
    std::uint64_t receive_return_ns = 0;
    std::uint64_t acquired_ns = 0;
    const char* error = nullptr;
};
struct PhaseTiming {
    ApplicationInputTiming input;
    std::uint64_t acquired_ns = 0;
    std::uint64_t ipc_deadline_ns = 0;
    std::uint64_t selected_ns = 0;
    AuthorityWriteTiming authority_write;
    std::uint64_t flush_start_ns = 0;
    std::uint64_t flush_end_ns = 0;
    WorkerPhaseTiming baseline;
    WorkerPhaseTiming candidate;
};
void timestamp(const char* key, std::uint64_t ns) {
    std::clog << ",\"" << key << "\":";
    if (ns) std::clog << ns;
    else std::clog << "null";
}
void emit_application_input_timing(const ApplicationInputTiming& timing, unsigned sequence) {
    std::clog << "{\"type\":\"application_input_timing\",\"sequence\":" << sequence;
    timestamp("scheduled_release_ns", timing.scheduled_release_ns);
    timestamp("receive_start_ns", timing.receive_start_ns);
    timestamp("receive_deadline_ns", timing.receive_deadline_ns);
    timestamp("frame_completed_ns", timing.frame_completed_ns);
    timestamp("admission_ns", timing.admission_ns);
    timestamp("receive_return_ns", timing.receive_return_ns);
    timestamp("acquired_ns", timing.acquired_ns);
    std::clog << ",\"error\":";
    if (timing.error) std::clog << '"' << timing.error << '"';
    else std::clog << "null";
    std::clog << "}\n";
}
void worker_phase_timing(const WorkerPhaseTiming& timing) {
    const auto& exchange = timing.exchange;
    if (!exchange.submit_ns && !exchange.direct_start_ns) { std::clog << "null"; return; }
    std::clog << "{\"submit_ns\":";
    if (exchange.submit_ns) std::clog << exchange.submit_ns;
    else std::clog << "null";
    timestamp("dispatch_ns", exchange.dispatch_ns);
    timestamp("direct_start_ns", exchange.direct_start_ns);
    timestamp("ipc_start_ns", exchange.ipc_start_ns);
    timestamp("ipc_end_ns", exchange.ipc_end_ns);
    timestamp("pre_expiry_ns", exchange.pre_expiry_ns);
    timestamp("completed_ns", exchange.completed_ns);
    timestamp("promise_publish_start_ns", timing.promise.publish_start_ns);
    timestamp("promise_publish_end_ns", timing.promise.publish_end_ns.load(std::memory_order_relaxed));
    timestamp("future_wait_ns", timing.future_wait_ns);
    timestamp("future_return_ns", timing.future_return_ns);
    timestamp("retirement_start_ns", timing.retirement_start_ns);
    timestamp("retirement_end_ns", timing.retirement_end_ns);
    std::clog << "}";
}
void emit_phase_timing(const PhaseTiming& timing, unsigned sequence) {
    std::clog << "{\"type\":\"phase_timing\",\"sequence\":" << sequence;
    timestamp("acquired_ns", timing.acquired_ns);
    timestamp("ipc_deadline_ns", timing.ipc_deadline_ns);
    timestamp("selected_ns", timing.selected_ns);
    timestamp("authority_write_start_ns", timing.authority_write.start_ns);
    timestamp("authority_write_end_ns", timing.authority_write.end_ns);
    std::clog << ",\"authority_write_outcome\":";
    if (timing.authority_write.outcome) std::clog << '"' << timing.authority_write.outcome << '"';
    else std::clog << "null";
    timestamp("flush_start_ns", timing.flush_start_ns);
    timestamp("flush_end_ns", timing.flush_end_ns);
    std::clog << ",\"baseline\":";
    worker_phase_timing(timing.baseline);
    std::clog << ",\"candidate\":";
    worker_phase_timing(timing.candidate);
    std::clog << "}\n";
}
shadow::Observation collect(std::future<shadow::Observation>& future, WorkerPhaseTiming* timing) {
    if (timing) timing->future_wait_ns = shadow::monotonic_ns();
    const auto observation = future.get();
    if (timing) timing->future_return_ns = shadow::monotonic_ns();
    return observation;
}
void retire(std::unique_ptr<shadow::WorkerProcess>& worker, WorkerPhaseTiming* timing) {
    if (timing) timing->retirement_start_ns = shadow::monotonic_ns();
    worker.reset();
    if (timing) timing->retirement_end_ns = shadow::monotonic_ns();
}
void payload_hex(std::ostream& out, const shadow::Payload& payload, std::size_t size) {
    constexpr char hex[] = "0123456789abcdef";
    out << '"';
    for (std::size_t i = 0; i < size; ++i) out << hex[payload[i] >> 4] << hex[payload[i] & 15];
    out << '"';
}

void application_output(std::ostream& out, const shadow::ServiceEstimate& estimate,
                        const shadow::ApplicationContract& app) {
    if (app.native) {
        out << "\"payload_hex\":";
        payload_hex(out, estimate.payload, app.output_size());
    } else {
        shadow::ScalarOutput output{};
        std::memcpy(&output, estimate.payload.data(), sizeof(output));
        const auto precision = out.precision();
        out << std::setprecision(std::numeric_limits<double>::max_digits10) << "\"value\":";
        value(out, output.value);
        out << ",\"rate_per_s\":";
        value(out, output.rate_per_s);
        out.precision(precision);
    }
}

void observation(std::ostream& out, const shadow::Observation& o, const shadow::ServiceSample& sample,
                 const shadow::ApplicationContract& app) {
    if (o.status == shadow::TransportStatus::unavailable) { out << "null"; return; }
    out << "{";
    if (app.id.empty()) {
        out << "\"position\":";
        if (o.status == shadow::TransportStatus::ok) value(out, o.estimate.position_m);
        else out << "null";
        out << ',';
    } else if (o.status == shadow::TransportStatus::ok) {
        application_output(out, o.estimate, app);
        out << ',';
    }
    out << "\"latency_ms\":";
    value(out, o.completed_ns >= sample.acquired_ns ? static_cast<double>(o.completed_ns - sample.acquired_ns) / 1e6 : 0);
    out << "}";
}
void json_string(std::ostream& out, const std::string& text) {
    out << '"';
    for (unsigned char ch : text) {
        if (ch == '"' || ch == '\\') out << '\\' << ch;
        else if (ch < 32) out << "\\u00" << std::hex << std::setw(2) << std::setfill('0')
                                 << static_cast<unsigned>(ch) << std::dec << std::setfill(' ');
        else out << ch;
    }
    out << '"';
}
void artifact_json(std::ostream& out, const shadow::ArtifactIdentity* identity) {
    if (!identity || identity->object.empty()) {
        out << "null";
        return;
    }
    out << "{\"generation\":" << identity->generation << ",\"label\":";
    json_string(out, identity->label);
    out << ",\"object\":";
    json_string(out, identity->object);
    out << '}';
}
struct SampleTelemetry {
    const shadow::ServiceSample& sample;
    const shadow::Observation& baseline;
    const shadow::Observation& candidate;
    const shadow::Decision& decision;
    const shadow::AcquisitionTiming& timing;
    const shadow::ApplicationContract& app;
    const std::vector<shadow::ReleaseRule>& rules;
    double seconds;
    std::optional<double> truth;
    shadow::Phase phase;
    shadow::Source authority_source;
    unsigned generation;
    int baseline_pid;
    int candidate_pid;
    std::uint64_t start_ns;
    std::uint64_t scheduled_release_ns;
    std::uint64_t selected_ns;
    std::uint64_t previous_work_completed_ns;
    bool publication_miss;
    bool live_input;
    bool split_output;
    bool shadow_qualification_omitted;
    bool output_delivered;
    const char* delivery_error;
    const shadow::ArtifactIdentity* incumbent = nullptr;
    const shadow::ArtifactIdentity* staged = nullptr;
};
void serialize_sample(std::ostream& out, const SampleTelemetry& record) {
    using shadow::name;
    const auto& sample = record.sample;
    const auto& decision = record.decision;
    const auto& timing = record.timing;
    out << "{\"type\":\"sample\",\"sequence\":" << record.sample.sequence << ",\"time_s\":" << record.seconds
              << ",\"truth\":";
    if (record.truth) {
        value(out, *record.truth);
    } else {
        out << "null";
    }
    if (record.live_input) {
        out << ",\"acquired_ns\":" << sample.acquired_ns;
    }
    out << ",\"input\":";
    if (record.app.native) {
        payload_hex(out, sample.payload, record.app.input_size());
    } else if (record.app.scalar()) {
        double input = 0;
        std::memcpy(&input, sample.payload.data(), sizeof(input));
        value(out, input);
    } else {
        value(out, sample.position_m);
    }
    out << ",\"baseline\":";
    observation(out, record.baseline, sample, record.app);
    out << ",\"candidate\":";
    observation(out, record.candidate, sample, record.app);
    out << ",\"phase\":\"" << name(record.phase) << "\",\"source\":\"" << name(decision.source)
              << "\",\"output\":";
    if (decision.output) {
        if (record.app.id.empty()) {
            value(out, decision.output->position_m);
        } else {
            out << '{';
            application_output(out, *decision.output, record.app);
            out << '}';
        }
    } else {
        out << "null";
    }
    out << ",\"generation\":" << record.generation << ",\"baseline_pid\":" << record.baseline_pid
              << ",\"candidate_pid\":" << record.candidate_pid
              << ",\"event\":";
    json_string(out, decision.event);
    out << ",\"reason\":";
    json_string(out, decision.reason);
    bool wrote_annotation = false;
    for (std::size_t i = 0; i < record.rules.size(); ++i) {
        const unsigned count = decision.recorded_counts[i];
        if (!count) continue;
        const auto& rule = record.rules[i];
        out << (wrote_annotation ? "," : R"(,"recorded_rules":[)") << R"({"name":)";
        wrote_annotation = true;
        json_string(out, rule.name);
        out << R"(,"observed":)"; value(out, rule.actual.read(record.candidate.estimate.payload));
        out << R"(,"reference":)"; value(out, rule.reference.read(rule.reference_is_input ? sample.payload : record.baseline.estimate.payload));
        out << R"(,"reference_source":)" << (rule.reference_is_input ? R"("input")" : R"("baseline")");
        out << R"(,"limit":)"; value(out, rule.limit);
        out << R"(,"unit":)"; json_string(out, rule.unit);
        out << R"(,"window":)" << rule.window << R"(,"count":)" << count << R"(,"required":)" << rule.violations << '}';
    }
    if (wrote_annotation) out << ']';
    if (decision.rule && (decision.event == "promotion_held" || decision.event == "candidate_rejected")) {
        const auto& rule = *decision.rule;
        out << R"(,"release_rule":{"observed":)"; value(out, rule.actual);
        out << R"(,"measured":)"; value(out, rule.reference);
        out << R"(,"limit":)"; value(out, rule.limit);
        out << R"(,"unit":)"; json_string(out, rule.unit);
        out << R"(,"window":)" << rule.window << R"(,"count":)" << rule.count
            << R"(,"required":)" << rule.required << '}';
    }
    out << ",\"baseline_check\":\"" << decision.baseline_check
              << "\",\"candidate_check\":\"" << decision.candidate_check
              << "\",\"decision_latency_ms\":" << static_cast<double>(record.selected_ns - sample.acquired_ns) / 1e6
              << ",\"publication_miss\":" << (record.publication_miss ? "true" : "false")
              << ",\"nominal_slot\":" << timing.nominal_slot
              << ",\"skipped_nominal_slots\":" << timing.skipped_slots
              << ",\"acquired_offset_ns\":" << sample.acquired_ns - record.start_ns
              << ",\"scheduled_release_offset_ns\":" << record.scheduled_release_ns - record.start_ns
              << ",\"decision_offset_ns\":" << record.selected_ns - record.start_ns;
    if (record.incumbent) {
        out << ",\"incumbent\":";
        artifact_json(out, record.incumbent);
        out << ",\"staged_artifact\":";
        artifact_json(out, record.staged);
        out << ",\"output_artifact\":";
        artifact_json(out, decision.source == shadow::Source::candidate ? record.staged :
                           decision.source == shadow::Source::baseline ? record.incumbent : nullptr);
    }
    if (!record.live_input) {
        out << ",\"previous_work_completed_offset_ns\":";
        if (sample.sequence == 1) {
            out << "null";
        } else {
            out << record.previous_work_completed_ns - record.start_ns;
        }
    }
    out << ",\"release_lateness_ms\":";
    milliseconds(out, timing.scheduling_lateness_ns);
    out << ",\"nominal_slot_lateness_ms\":";
    milliseconds(out, timing.nominal_lateness_ns);
    out << ",\"nominal_grid_lateness_ms\":";
    milliseconds(out, timing.nominal_grid_lateness_ns);
    out << ",\"acquisition_interval_ms\":";
    milliseconds(out, timing.acquisition_interval_ns);
    if (record.split_output) {
        out << ",\"authority_source\":\"" << name(record.authority_source) << '"';
        if (record.delivery_error) out << ",\"authority_event\":\"output_stopped\"";
        out << ",\"shadow_qualification_omitted\":" << (record.shadow_qualification_omitted ? "true" : "false");
        out << ",\"output_delivered\":" << (record.output_delivered ? "true" : "false")
            << ",\"output_delivery_error\":";
        if (record.delivery_error) {
            json_string(out, record.delivery_error);
        } else {
            out << "null";
        }
    }
}
std::string control_result(const char* outcome, unsigned generation, const std::string& reason,
                           shadow::Source owner, const shadow::ArtifactIdentity* incumbent = nullptr,
                           const shadow::ArtifactIdentity* staged = nullptr, const std::string& run_id = {}) {
    std::ostringstream out;
    out << "{\"outcome\":\"" << outcome << "\",\"generation\":";
    if (generation || std::string_view(outcome) == "current") out << generation;
    else out << "null";
    out << ",\"reason\":";
    json_string(out, reason);
    out << ",\"active_owner\":";
    if (owner == shadow::Source::none) out << "null";
    else out << '"' << shadow::name(owner) << '"';
    if (incumbent) {
        out << ",\"incumbent\":";
        artifact_json(out, incumbent);
        out << ",\"staged_artifact\":";
        artifact_json(out, staged);
        out << ",\"producer_run_id\":";
        json_string(out, run_id);
    }
    out << '}';

    return out.str();
}
void control_event(Telemetry& telemetry, unsigned generation, std::uint64_t after, const std::string& event,
                   const std::string& reason, const shadow::StagingStatus& status = {}) {
    auto& out = telemetry.stream;
    out << "{\"type\":\"deployment\",\"generation\":" << generation << ",\"after_sequence\":" << after
              << ",\"event\":"; json_string(out, event);
    out << ",\"reason\":"; json_string(out, reason);
    out << ",\"artifact\":"; json_string(out, status.artifact);
    out << ",\"candidate_pid\":" << status.pid << ",\"replayed\":" << status.replayed
              << ",\"through_sequence\":" << status.through_sequence << "}\n";
    telemetry.emit();
}
class Commands {
public:
    std::optional<std::string> poll_line() {
        if (pending_.find('\n') == std::string::npos && !closed_) {
            pollfd fd{STDIN_FILENO, POLLIN, 0};
            if (::poll(&fd, 1, 0) > 0 && (fd.revents & (POLLIN | POLLHUP))) {
                char buffer[512]; const auto count = read(STDIN_FILENO, buffer, sizeof(buffer));
                if (count > 0) pending_.append(buffer, static_cast<std::size_t>(count));
                else if (!count) closed_ = true;
            }
        }
        if (pending_.size() > 4096) { pending_.clear(); closed_ = true; return "invalid_command_too_long"; }
        const auto end = pending_.find('\n');
        if (end == std::string::npos) return {};
        auto line = pending_.substr(0, end); pending_.erase(0, end + 1);
        if (!line.empty() && line.back() == '\r') line.pop_back();
        return line;
    }
private:
    std::string pending_;
    bool closed_ = false;
};
} // namespace
int main(int argc, char** argv) {
    using namespace shadow;
    for (const auto* option : {"--output-fd", "--live-range-fd", "--application-fd"}) {
        const auto aliases = pipe_aliases(argc, argv, option);
        if (aliases.stderr_pipe) return 2;
        if (aliases.stdout_pipe) {
            std::cerr << "shadow-demo: " << option << " must be separate from stdout\n";
            return 2;
        }
    }
    try {
        if (argc == 2 && std::string_view(argv[1]) == "--trial-platform") {
            std::cout << native_os() << '/' << native_architecture() << '\n';
            return 0;
        }
        if (argc == 5 && std::string_view(argv[1]) == "--check-comparison-workers") {
            const auto config = read_service_config(argv[2]);
            const auto& app = config.contract.application;
            if (config.deployment != DeploymentMode::observe || app.id.empty())
                throw std::invalid_argument("worker preflight requires deployment=observe and an application contract");
            const auto candidate = read_manifest(argv[4], app);
            const auto check_worker = [&](const char* role, const std::string& executable, const WorkerArguments& arguments) {
                try {
                    const WorkerProcess worker(executable, "", 0, WorkerLaunch::standard, app.peer(), arguments);
                } catch (const std::exception& error) {
                    throw std::invalid_argument(std::string(role) + " worker preflight failed: " + executable +
                        ": " + error.what() + ". Check the worker ABI, executable architecture and SDK runtime.");
                }
            };
            check_worker("Incumbent", argv[3], config.worker_arguments);
            check_worker("Candidate", candidate.executable, candidate.arguments);
            return 0;
        }
        if (argc == 4 && std::string_view(argv[1]) == "--inspect-trace")
            return replay_trace(argv[2], argv[3], nullptr);
        if (argc == 4 && std::string_view(argv[1]) == "--inspect-candidate") {
            const auto config = read_service_config(argv[2]);
            const auto& app = config.contract.application;
            if (config.deployment != DeploymentMode::observe || app.id.empty())
                throw std::invalid_argument("candidate inspection requires deployment=observe and an application contract");
            try {
                std::cout << read_manifest(argv[3], app).replay_samples << '\n';
            } catch (const std::runtime_error& error) {
                const std::string reason = error.what();
                const auto expected = reason == "manifest_contract_mismatch" ? " (expected contract=" + app.stamp() + ")" : "";
                throw std::invalid_argument(std::string(argv[3]) + ": " + reason + expected);
            }
            return 0;
        }
        if ((argc == 5 || (argc == 6 && std::string_view(argv[5]) == "--input-timing")) &&
            std::string_view(argv[1]) == "--replay-trace")
            return replay_trace(argv[2], argv[3], argv[4], argc == 6);
#if defined(__QNXNTO__) && defined(__x86_64__)
        if (argc > 1 && std::string_view(argv[1]) == qnx_candidate_exec_option) {
            if (argc != 5) throw std::invalid_argument("Invalid QNX candidate launcher arguments");
            exec_qnx_guest_candidate(argv + 2);
        }
#endif
        std::string worker = "./build/shadow-worker", scenario = "rollback";
        std::string manifest, trace_path, control_socket, config_path;
        bool input_timing = false;
        bool control_stdin = false, scenario_set = false, phase_timing = false;
        bool no_telemetry = false, qnx_guest_profile = false, initialize_state = false;
        int output_fd = -1, live_range_fd = -1, application_fd = -1;
        unsigned stage_at = 20;
        unsigned samples = 180;
        bool samples_set = false, until_stopped = false;
        std::optional<unsigned> period_override, deadline_override, qualify_override, probation_override;
        for (int i = 1; i < argc; ++i) {
            const std::string option = argv[i];
            if (option == "--help") {
                std::cout << "Usage: shadow-demo [--worker PATH] [--scenario NAME] [--samples N | --until-stopped]\n"
                             "  --inspect-trace PROFILE CSV | --replay-trace PROFILE CSV READY_FILE\n"
                             "  --inspect-candidate PROFILE MANIFEST\n"
                             "  --trial-platform | --check-comparison-workers PROFILE INCUMBENT MANIFEST\n"
                             "  [--config PATH] (load service settings before CLI overrides)\n"
                             "  [--initialize-state] (durable mode, create a new state directory)\n"
                             "  [--period-ms N] [--deadline-ms N] [--qualify N] [--probation N]\n"
                             "  [--candidate-manifest PATH --stage-at N] [--control-stdin] [--control-socket PATH]\n"
                             "  [--output-fd FD [--no-telemetry]] (dedicated pipe writer)\n"
                             "  [--qnx-guest-profile] (16 MiB virtual address space per candidate)\n"
                             "  [--input-timing] (observation input waits, up to 4096 attempts on stderr)\n"
                             "  [--phase-timing] (up to 4096 samples on stderr after the run)\n"
                             "  [--sensor-trace PATH] (one integer millimetre value per sample)\n"
                             "  [--live-range-fd FD] (dedicated pipe reader for live millimetre records)\n"
                             "  [--application-fd FD] (dedicated application input pipe)\n"
                             "Live deployment mode starts baseline only. Stage after N completed inputs or send\n"
                             "  stage PATH / cancel commands on stdin, or submit using shadowctl.\n"
                             "Scenarios: promote, reject-units, reject-delay, reject-nan, reject-stale,\n"
                             "  reject-protocol, reject-switch, rollback, baseline-failure, no-fallback,\n"
                             "  post-commit-failure, semantic-bias, semantic-freeze\n"
                             "JSON Lines are written to stdout; diagnostics go to stderr.\n";
                return 0;
            }
            if (option == "--initialize-state") { initialize_state = true; continue; }
            if (option == "--qnx-guest-profile") { qnx_guest_profile = true; continue; }
            if (option == "--no-telemetry") { no_telemetry = true; continue; }
            if (option == "--until-stopped") { until_stopped = true; continue; }
            if (option == "--input-timing") { input_timing = true; continue; }
            if (option == "--phase-timing") { phase_timing = true; continue; }
            if (option == "--control-stdin") { control_stdin = true; continue; }
            if (i + 1 >= argc) throw std::invalid_argument("Missing option value");
            const std::string argument = argv[++i];
            if (option == "--worker") worker = argument;
            else if (option == "--config") {
                if (!config_path.empty() || argument.empty())
                    throw std::invalid_argument("--config requires one nonempty path");
                config_path = argument;
            } else if (option == "--scenario") { scenario = argument; scenario_set = true; }
            else if (option == "--candidate-manifest") manifest = argument;
            else if (option == "--control-socket") {
                if (argument.empty()) throw std::invalid_argument("control socket path is empty");
                control_socket = argument;
            } else if (option == "--sensor-trace") {
                if (argument.empty()) throw std::invalid_argument("sensor trace path is empty");
                trace_path = argument;
            } else if (option == "--stage-at") stage_at = number(argument);
            else if (option == "--output-fd") {
                if (output_fd != -1) throw std::invalid_argument("--output-fd must appear only once");
                const auto* end = argument.data() + argument.size();
                const auto parsed = std::from_chars(argument.data(), end, output_fd);
                if (parsed.ec != std::errc{} || parsed.ptr != end || output_fd < 0)
                    throw std::invalid_argument("--output-fd requires an integer descriptor above 2");
            } else if (option == "--live-range-fd") {
                if (live_range_fd != -1) throw std::invalid_argument("--live-range-fd must appear only once");
                live_range_fd = static_cast<int>(number(argument));
                if (live_range_fd <= STDERR_FILENO)
                    throw std::invalid_argument("--live-range-fd requires an integer descriptor above 2");
            } else if (option == "--application-fd") {
                if (application_fd != -1) throw std::invalid_argument("--application-fd must appear only once");
                application_fd = static_cast<int>(number(argument));
                if (application_fd <= STDERR_FILENO)
                    throw std::invalid_argument("--application-fd requires an integer descriptor above 2");
            } else if (option == "--samples") {
                samples = number(argument); samples_set = true;
            }
            else if (option == "--period-ms") period_override = number(argument);
            else if (option == "--deadline-ms") deadline_override = number(argument);
            else if (option == "--qualify") qualify_override = number(argument);
            else if (option == "--probation") probation_override = number(argument);
            else throw std::invalid_argument("Unknown option: " + option);
        }
        if (qnx_guest_profile) validate_qnx_guest_profile();
        const auto candidate_launch = qnx_guest_profile ? WorkerLaunch::qnx_guest_candidate : WorkerLaunch::standard;
        if (until_stopped && (samples_set || !trace_path.empty()))
            throw std::invalid_argument("--until-stopped conflicts with --samples and finite --sensor-trace");
        const auto requested_json = until_stopped ? std::string("null") : std::to_string(samples);
        const bool split_output = output_fd != -1;
        if (split_output) {
            std::signal(SIGPIPE, SIG_IGN);
            AtomicPipe::prepare(STDERR_FILENO);
        }
        const auto config = config_path.empty() ? ServiceConfig{} : read_service_config(config_path);
        const bool rolling = config.deployment != DeploymentMode::single;
        const bool durable = config.deployment == DeploymentMode::durable;
        const bool observe = config.deployment == DeploymentMode::observe;
        if (observe && (!split_output || !control_socket.empty() || (manifest.empty() && !control_stdin)))
            throw std::invalid_argument("observe requires --output-fd and --candidate-manifest or --control-stdin; omit --control-socket");
        if (rolling && !observe && control_socket.empty()) throw std::invalid_argument("rolling deployment requires --control-socket");
        if (initialize_state && !durable) throw std::invalid_argument("--initialize-state requires durable deployment");
        Contract contract = config.contract;
        const auto& app = contract.application;
        if (app.id.empty() != (application_fd == -1))
            throw std::invalid_argument("--application-fd and an application profile are required together");
        if (!app.id.empty() && (!split_output || !rolling || qnx_guest_profile ||
                               live_range_fd != -1 || !trace_path.empty()))
            throw std::invalid_argument("application profiles require rolling deployment, --output-fd and application input");
        if (input_timing && (!observe || application_fd == -1))
            throw std::invalid_argument("--input-timing requires observation-mode application input");
        const unsigned period_ms = period_override.value_or(contract.period_ns / 1000000);
        const unsigned deadline_ms = deadline_override.value_or(contract.deadline_ns / 1000000);
        const unsigned qualify = qualify_override.value_or(contract.qualification_samples);
        const unsigned probation = probation_override.value_or(contract.probation_samples);
        if (!samples || !period_ms || !deadline_ms || deadline_ms >= period_ms || period_ms > 1000)
            throw std::invalid_argument("Require samples > 0 and 0 < deadline-ms < period-ms <= 1000");
        contract.deadline_ns = static_cast<std::uint64_t>(deadline_ms) * 1000000;
        contract.period_ns = static_cast<std::uint64_t>(period_ms) * 1000000;
        contract.qualification_samples = qualify; contract.probation_samples = probation;
        const std::uint64_t observation_wait_ns = config.observation_input_wait_ms
            ? static_cast<std::uint64_t>(config.observation_input_wait_ms) * 1000000 : contract.period_ns;
        std::vector<ApplicationInputTiming> input_records(input_timing && !phase_timing ?
            (until_stopped ? input_timing_capacity : std::min(samples, input_timing_capacity)) : 0);
        const bool live = control_stdin || !manifest.empty() || !control_socket.empty();
        if (live && scenario_set) throw std::invalid_argument("Live deployment and scenario modes are separate");
        if (!manifest.empty() && (!stage_at || (!until_stopped && stage_at >= samples)))
            throw std::invalid_argument("Require 0 < stage-at < samples");
        Supervisor supervisor(contract, !live, durable);
        std::string candidate_mode = "good", baseline_mode = "baseline";
        unsigned fault_after = 2;
        if (live) { scenario = "live-deployment"; }
        else if (scenario == "promote") {}
        else if (scenario == "reject-units") candidate_mode = "bad-units";
        else if (scenario == "reject-delay") candidate_mode = "delay";
        else if (scenario == "reject-nan") candidate_mode = "nan";
        else if (scenario == "reject-stale") candidate_mode = "stale";
        else if (scenario == "reject-protocol") candidate_mode = "bad-header";
        else if (scenario == "reject-switch") {
            candidate_mode = "switch-offset"; fault_after = qualify;
        } else if (scenario == "semantic-bias" || scenario == "semantic-freeze") {
            candidate_mode = scenario; fault_after = qualify + 2;
        } else if (scenario == "rollback" || scenario == "no-fallback") {
            if (probation < 2) throw std::invalid_argument("Rollback scenarios require probation >= 2");
            candidate_mode = "crash"; fault_after = qualify + 1 + probation / 2;
            if (scenario == "no-fallback") baseline_mode = "crash";
        } else if (scenario == "baseline-failure") baseline_mode = "crash";
        else if (scenario == "post-commit-failure") { candidate_mode = "crash"; fault_after = qualify + probation + 2; }
        else throw std::invalid_argument("Unknown scenario");
        if (no_telemetry && output_fd == -1)
            throw std::invalid_argument("--no-telemetry requires --output-fd");
        AtomicPipe authority{output_fd, 0};
        if (split_output) {
            if (output_fd <= STDERR_FILENO || same_pipe(output_fd, STDIN_FILENO) ||
                same_pipe(output_fd, STDOUT_FILENO))
                throw std::invalid_argument("--output-fd requires a dedicated descriptor above 2");
            authority = AtomicPipe::prepare(output_fd);
            const int fd_flags = ::fcntl(output_fd, F_GETFD);
            if (!authority.record_limit || fd_flags == -1 ||
                ::fcntl(output_fd, F_SETFD, fd_flags | FD_CLOEXEC) == -1)
                throw std::invalid_argument("--output-fd must be a writable pipe or FIFO");
            if (!no_telemetry) {
                if (same_pipe(STDOUT_FILENO, STDERR_FILENO))
                    throw std::invalid_argument("split output requires separate stdout and stderr, or --no-telemetry");
                if (!AtomicPipe::prepare(STDOUT_FILENO).record_limit)
                    throw std::invalid_argument("split output requires a writable stdout pipe or --no-telemetry");
            }
        }
        std::optional<LiveRangeInput> range_input;
        if (live_range_fd != -1) {
            if (!trace_path.empty())
                throw std::invalid_argument("--live-range-fd and --sensor-trace are mutually exclusive");
            if (aliases_range_pipe(live_range_fd, output_fd) || aliases_range_pipe(live_range_fd, STDIN_FILENO))
                throw std::invalid_argument("--live-range-fd requires a separate input pipe");
            range_input.emplace(live_range_fd);
        }
        std::optional<LiveApplicationInput> application_input;
        if (application_fd != -1) {
            if (aliases_range_pipe(application_fd, output_fd) || aliases_range_pipe(application_fd, STDIN_FILENO))
                throw std::invalid_argument("--application-fd requires a separate input pipe");
            application_input.emplace(application_fd, contract);
            if (authority.record_limit < 512)
                throw std::invalid_argument("application authority pipe requires PIPE_BUF of at least 512 bytes");
        }
        const bool external_input = range_input || application_input;
        const bool bounded_telemetry = split_output ||
            (!control_socket.empty() && AtomicPipe::prepare(STDOUT_FILENO).record_limit);
        Telemetry telemetry(bounded_telemetry, no_telemetry);
        auto& out = telemetry.stream;
        const auto trace = trace_path.empty() ? std::vector<double>{} : load_sensor_trace(trace_path, samples);
        std::signal(SIGPIPE, SIG_IGN);
        std::signal(SIGINT, stop); std::signal(SIGTERM, stop);
        // Keep records alive until both dispatch threads have joined, including on exceptions.
        std::vector<PhaseTiming> phase_records(phase_timing ? (until_stopped ? phase_timing_capacity : std::min(samples, phase_timing_capacity)) : 0);
        StoredArtifact incumbent{{0, "baseline", "generation-0"}, worker, baseline_mode, {},
                                 app.id.empty() ? fault_after : 0, WorkerLaunch::standard, app.stamp()};
        if (!app.id.empty()) {
            incumbent.input_size = app.input_size();
            incumbent.output_size = app.output_size();
            incumbent.adapter_abi = app.adapter_abi();
            incumbent.arguments = config.worker_arguments;
        }
        std::optional<DeploymentState> store;
        if (durable) {
            store.emplace(config.state_directory, initialize_state);
            incumbent = initialize_state ? store->pin(std::move(incumbent)) : store->read_current();
        }
        if (incumbent.contract_stamp != app.stamp() || (!app.id.empty() &&
            (incumbent.input_size != app.input_size() || incumbent.output_size != app.output_size() ||
             incumbent.adapter_abi != app.adapter_abi())))
            throw std::invalid_argument("durable incumbent contract does not match the configured application");
        auto baseline = std::make_unique<WorkerProcess>(incumbent.executable, incumbent.mode,
                                                       incumbent.fault_after, incumbent.launch, app.peer(),
                                                       incumbent.arguments);
        if (initialize_state) store->seed(incumbent);
        else if (store) store->reconcile_objects(incumbent.identity);
        StoredArtifact staging_artifact;
        std::unique_ptr<CommitWriter> writer;
        constexpr std::uint64_t storage_timeout_ns = 5000000000ULL;
        bool commit_authorized = false, persistence_start_failed = false;
        std::uint64_t stage_deadline_ns = 0, writer_deadline_ns = 0;
        std::future<void> retiring;
        const auto retire_rolling = [&](std::unique_ptr<WorkerProcess> previous, std::string object) {
            return std::async(std::launch::async, [&store, previous = std::move(previous),
                                                 object = std::move(object)]() mutable {
                previous.reset();
                if (store) store->discard_object(object);
            });
        };
        std::unique_ptr<WorkerProcess> candidate;
        if (!live) candidate = std::make_unique<WorkerProcess>(worker, candidate_mode, fault_after, candidate_launch);
        // Keep the executor alive until the stager has cancelled and drained.
        std::unique_ptr<StagingExecutor> staging_executor;
#ifdef __QNXNTO__
        std::uint64_t staging_prestart_ns = 0;
        if (live) {
            const auto prestart_ns = monotonic_ns();
            staging_executor = StagingExecutor::try_start();
            staging_prestart_ns = monotonic_ns() - prestart_ns;
        }
#endif
        std::unique_ptr<CandidateStager> stager;
        std::deque<ServiceSample> history;
        Commands commands;
        unsigned generation = incumbent.identity.generation;
        StagingStatus staging_status;
        std::optional<DeploymentControl> control;
        if (!control_socket.empty()) control.emplace(control_socket, rolling);
        Source active_owner = Source::none;
        unsigned hook_exit_code = 0;
        std::string hook_result;
        bool admitted_this_sample = false;
        const auto begin_stage = [&](const std::string& path, std::uint64_t after_sequence) {
            // An asynchronous preparation failure can reach rejected before step()
            // reports the terminal decision. Reserve the generation until that reply.
            if (admitted_this_sample || (control && control->awaiting_result()) || stager || candidate || writer || retiring.valid() ||
                generation == std::numeric_limits<unsigned>::max() || !supervisor.begin_staging())
                return false;
            admitted_this_sample = true;
            ++generation;
            staging_status = {};
            staging_artifact = {};
            persistence_start_failed = false;
            stage_deadline_ns = monotonic_ns() + storage_timeout_ns;
            control_event(telemetry, generation, after_sequence, "stage_requested", "manifest_validation_pending");
            try {
                stager = std::make_unique<CandidateStager>(path,
                    std::vector<ServiceSample>(history.begin(), history.end()), contract, candidate_launch, generation,
                    store ? &*store : nullptr, staging_executor.get());
            } catch (const std::system_error&) {
                supervisor.reject_staging("staging_thread_unavailable");
                return true;  // The admitted generation receives a normal rejection on this sample.
            } catch (const std::bad_alloc&) {
                supervisor.reject_staging("staging_memory_unavailable");
                return true;
            }
            return true;
        };
        // Cleanup still owns the slot after a known outcome is reported.
        const auto cleanup_pending = [&]() {
            const auto phase = supervisor.phase();
            return rolling && (phase == Phase::idle || phase == Phase::rejected || phase == Phase::rolled_back) &&
                (stager || writer || retiring.valid());
        };
        const auto finish_hook = [&]() {
            if (!hook_result.empty() && (rolling || !stager)) {
                control->finish(hook_exit_code, hook_result);
                hook_result.clear();
            }
        };
        const auto producer_run_id = std::to_string(baseline->pid()) + "-" + std::to_string(monotonic_ns());
        const auto reply = [&](const char* outcome, unsigned number, const std::string& reason,
                               const ArtifactIdentity* next = nullptr) {
            return control_result(outcome, number, reason, active_owner,
                                  rolling ? (next ? next : &incumbent.identity) : nullptr,
                                  rolling ? &staging_artifact.identity : nullptr, producer_run_id);
        };
        const char* delivery_error = nullptr;
        std::uint64_t delivered_outputs = 0;
        std::uint64_t shadow_qualification_omissions = 0;
        std::uint64_t last_selected_sequence = 0;
        std::uint64_t last_delivered_sequence = 0;
        out << std::setprecision(10);
        out << "{\"type\":\"meta\",\"schema\":" << (app.id.empty() ? (live ? 2 : 1) : 3) << ",\"backend\":\"" << WorkerProcess::backend()
                  << "\",\"scenario\":\"" << scenario << "\",\"baseline_pid\":" << baseline->pid()
                  << ",\"candidate_pid\":" << (candidate ? candidate->pid() : -1) << ",\"period_ms\":" << period_ms
                  << ",\"deadline_ms\":" << deadline_ms << ",\"ipc_budget_ms\":" << deadline_ms * 0.75
                  << ",\"qualification_samples\":" << qualify
                  << ",\"probation_samples\":" << probation;
        if (app.id.empty()) {
            out << ",\"position_unit\":\"m\"" << ",\"residual_allowance_m\":"
                << std::setprecision(std::numeric_limits<double>::max_digits10) << contract.residual_allowance_m
                << std::setprecision(10) << ",\"residual_excess_samples\":" << contract.residual_excess_samples
                << ",\"residual_demo_lag\":" << (contract.residual_demo_lag ? "true" : "false");
        } else {
            out << ",\"contract_id\":\"" << app.id << "\",\"application\":\""
                << (app.native ? "native-v1" : "scalar-v1") << '"';
            if (app.native) out << ",\"input_size\":" << app.input_size()
                                << ",\"output_size\":" << app.output_size();
#ifdef SHADOW_APPLICATION_FIELD_RULES
            if (app.native) out << ",\"field_rules\":" << shadow_application_field_rules_json();
#endif
            if (app.scalar()) out << ",\"quantity\":\"" << app.quantity << "\",\"unit\":\"" << app.unit << '"'
                << ",\"minimum_value\":" << app.minimum << ",\"maximum_value\":" << app.maximum
                << ",\"maximum_rate_per_s\":" << app.max_rate << ",\"maximum_step\":" << app.max_step
                << ",\"rollback_slew_per_s\":" << app.rollback_slew << ",\"residual_allowance\":" << app.residual
                << ",\"residual_excess_samples\":" << contract.residual_excess_samples;
        }
        out << ",\"producer_run_id\":\"" << producer_run_id << "\"";
        if (observe && application_input) {
            out << ",\"input_wait_ms\":" << observation_wait_ns / 1000000
                << ",\"first_input_wait_ms\":1000";
        }
        if (until_stopped) out << ",\"run_until_stopped\":true";
        out << ",\"requested_inputs\":" << requested_json
            << ",\"release_policy\":\"" << (external_input ? "acquisition-relative" : "guarded-fixed-grid") << '\"';
        if (!external_input) {
            out << ",\"guarded_release_proof\":1";
        }
        if (rolling) {
            out << ",\"deployment\":\"" << (observe ? "observe" : durable ? "durable" : "continuous") << "\",\"incumbent\":";
            artifact_json(out, &incumbent.identity);
        }
        if (qnx_guest_profile) out << ",\"candidate_launch_profile\":\"qnx-guest-16-mib\"";
#ifdef __QNXNTO__
        if (live) {
            out << ",\"staging_execution\":\"" << (staging_executor ? "prestarted" : "on-demand-fallback") << '"'
                << ",\"staging_prestart_ns\":" << staging_prestart_ns;
        }
#endif
        if (!trace.empty()) out << ",\"input_source\":\"sensor-trace-mm\"";
        if (range_input) out << ",\"input_source\":\"live-range-mm\"";
        if (application_input) out << ",\"input_source\":\"application-pipe\"";
        out << "}\n";
        telemetry.emit();
        const char* input_error = nullptr;
        auto start = monotonic_ns();
        auto next_release = start;
        auto previous_work_completed_ns = start;
        ServiceContinuity continuity(start, contract.period_ns);
        std::uint64_t worker_retirement_samples = 0;
        std::uint64_t max_worker_retirement_ns = 0;
        for (std::uint64_t i = 1; !interrupted && (until_stopped || i <= samples); ++i) {
            admitted_this_sample = false;
#ifdef __APPLE__
            auto now = monotonic_ns();
            while (application_input && !observe && now < next_release && !interrupted) {
                // Readiness is a timer hint. Consume and classify input only after release.
                pollfd input{application_fd, POLLIN, 0};
                const auto timeout_ms = static_cast<int>((next_release - now + 999999) / 1000000);
                const auto ready = ::poll(&input, 1, timeout_ms);
                const auto poll_error = errno;
                now = monotonic_ns();
                if (ready >= 0 || poll_error != EINTR) break;
            }
            if (interrupted) break;
#else
            const auto now = monotonic_ns();
#endif
            if (now < next_release) {
                if (observe && application_input) wait_monotonic_until(next_release);
                else std::this_thread::sleep_for(std::chrono::nanoseconds(next_release - now));
            }
            if (interrupted) break;
            if (retiring.valid() && retiring.wait_for(std::chrono::nanoseconds::zero()) == std::future_status::ready)
                retiring.get();
            if (writer && supervisor.phase() != Phase::finalizing && writer->done()) {
                writer.reset();
                commit_authorized = false;
            }
            // Observe completed preparation and transfer ownership only at an input boundary.
            if (stager && (!staging_executor || stager->try_status(staging_status))) {
                if (!staging_executor) staging_status = stager->status();
                if (supervisor.phase() == Phase::warming) {
                    if (durable && staging_status.error.empty() && monotonic_ns() >= stage_deadline_ns) {
                        staging_status.error = "state_preparation_timeout";
                    }
                    if (!staging_status.error.empty()) {
                        supervisor.reject_staging(staging_status.error);
                        control_event(telemetry, generation, i - 1, "preparation_failed", staging_status.error, staging_status);
                        stager->cancel();
                    } else {
                        auto prepared = stager->take_if_ready(i - 1);
                        if (prepared.worker) {
                            staging_status = stager->status();
                            candidate = std::move(prepared.worker);
                            staging_artifact = std::move(prepared.artifact);
                            supervisor.begin_shadowing(prepared.last_replayed, prepared.replay_monitor);
                            control_event(telemetry, generation, i - 1, "replay_complete", "live_qualification_required", staging_status);
                        }
                    }
                }
                if (staging_status.done) stager.reset();
            }
            finish_hook();
            std::optional<std::string> command;
            if (!manifest.empty() && i == stage_at + 1) command = "stage " + manifest;
            else if (control_stdin) command = commands.poll_line();
            if (command) {
                if (command->rfind("stage ", 0) == 0 && command->size() > 6) {
                    if (!begin_stage(command->substr(6), i - 1))
                        control_event(telemetry, generation, i - 1, "command_rejected",
                                      cleanup_pending() ? "deployment_cleanup_pending" : "deployment_busy_or_committed");
                } else if (*command == "cancel" && !commit_authorized && supervisor.request_cancel()) {
                    if (stager) stager->cancel();
                    control_event(telemetry, generation, i - 1, "cancel_requested", "operator_cancelled");
                } else {
                    const bool too_late = *command == "cancel" && commit_authorized;
                    control_event(telemetry, generation, i - 1, "command_rejected",
                                  too_late ? "durable_commit_already_authorized" : "invalid_command_or_phase");
                }
            }
            if (control) {
                const auto request = control->request();
                if (request) {
                    if (*request == "current") {
                        if (rolling) control->reply(0, reply("current", incumbent.identity.generation, "incumbent_identity"));
                        else control->refuse(reply("refused", 0, "current_requires_rolling_deployment"));
                    } else if (supervisor.phase() == Phase::committed) {
                        control->refuse(reply("refused", 0, "deployment_already_committed"));
                    } else if (begin_stage(*request, i - 1)) {
                        control->accept(generation);
                    } else {
                        control->refuse(reply("refused", 0, cleanup_pending() ? "deployment_cleanup_pending" : "deployment_busy"));
                    }
                }
            }
            ServiceSample sample{};
            const auto ipc_budget_ns = contract.deadline_ns * 3 / 4;
            auto* const phase = i <= phase_records.size() ? &phase_records[i - 1] : nullptr;
            if (external_input) {
                const auto wait_ns = application_input && i == 1 ? std::uint64_t{1'000'000'000} : observation_wait_ns;
                const auto receive_start = monotonic_ns();
                const auto wait_deadline = receive_start + wait_ns;
                auto* timing = phase && application_input ? &phase->input : nullptr;
                if (i <= input_records.size()) timing = &input_records[i - 1];
                if (timing) {
                    timing->scheduled_release_ns = next_release;
                    timing->receive_start_ns = receive_start;
                    timing->receive_deadline_ns = wait_deadline;
                }
                input_error = range_input ? range_input->receive(i, wait_deadline, ipc_budget_ns, sample) :
                    application_input->receive(i, wait_deadline, ipc_budget_ns, sample,
                                               timing ? &timing->frame_completed_ns : nullptr,
                                               timing ? &timing->admission_ns : nullptr);
                if (timing) {
                    timing->receive_return_ns = monotonic_ns();
                    timing->acquired_ns = sample.acquired_ns;
                    timing->error = input_error;
                }
                if (interrupted) { input_error = nullptr; break; }
                if (input_error) {
                    supervisor.stop_output(input_error);
                    active_owner = Source::none;
                    if (control && control->awaiting_result() && hook_result.empty()) {
                        hook_exit_code = 6;
                        hook_result = reply(commit_authorized ? "indeterminate" : "failed", generation, input_error);
                    }
                    break;
                }
                if (i == 1 && sample.acquired_ns < start) {
                    start = sample.acquired_ns;
                    continuity = ServiceContinuity(start, contract.period_ns);
                }
            } else {
                sample.sequence = i;
                sample.acquired_ns = monotonic_ns();
            }
            const double seconds = static_cast<double>(sample.acquired_ns - start) / 1e9;
            double truth = 0;
            if (!trace.empty()) {
                sample.position_m = trace[i - 1];
            } else if (!external_input) {
                truth = 10 + 0.5 * seconds + std::sin(seconds * 0.6);
                sample.position_m = truth + 0.08 * std::sin(static_cast<double>(i) * 1.7);
            }
            history.push_back(sample);
            if (history.size() > history_capacity) history.pop_front();
            if (stager && supervisor.phase() == Phase::warming) stager->enqueue(sample);
            const auto deadline = sample.acquired_ns + contract.deadline_ns;
            // Reserve a quarter of the decision budget for validation and selection.
            const auto ipc_deadline = sample.acquired_ns + ipc_budget_ns;
            auto* const baseline_timing = phase ? &phase->baseline : nullptr;
            auto* const candidate_timing = phase ? &phase->candidate : nullptr;
            if (phase) {
                phase->acquired_ns = sample.acquired_ns;
                phase->ipc_deadline_ns = ipc_deadline;
            }
            std::future<Observation> bf, cf;
            Observation b, c;
#ifdef __QNXNTO__
            if (baseline && !candidate) {
                b = baseline->exchange_direct(sample, ipc_deadline,
                                              baseline_timing ? &baseline_timing->exchange : nullptr);
            } else if (candidate && !baseline) {
                c = candidate->exchange_direct(sample, ipc_deadline,
                                               candidate_timing ? &candidate_timing->exchange : nullptr);
            } else
#endif
            {
                if (baseline) bf = baseline->submit_with_promise_timing(
                    sample, ipc_deadline, baseline_timing ? &baseline_timing->exchange : nullptr,
                    baseline_timing ? &baseline_timing->promise : nullptr);
                if (candidate) cf = candidate->submit_with_promise_timing(
                    sample, ipc_deadline, candidate_timing ? &candidate_timing->exchange : nullptr,
                    candidate_timing ? &candidate_timing->promise : nullptr);
            }
            if (bf.valid()) b = collect(bf, baseline_timing);
            const bool candidate_pending = split_output && supervisor.phase() == Phase::shadowing && cf.valid()
                && (observe || (!supervisor.application_promotion_ready() &&
                    cf.wait_for(std::chrono::nanoseconds::zero()) == std::future_status::timeout));
            if (cf.valid() && !candidate_pending) c = collect(cf, candidate_timing);
            DurableCommit durable_commit = commit_authorized ? DurableCommit::authorized : DurableCommit::waiting;
            const char* persistence_reason = nullptr;
            if (writer && supervisor.phase() == Phase::finalizing) {
                switch (writer->status()) {
                case CommitStatus::committed: durable_commit = DurableCommit::confirmed; break;
                case CommitStatus::before_rename_failed:
                    durable_commit = DurableCommit::retryable_failure; persistence_reason = writer->reason(); break;
                case CommitStatus::after_rename_failed:
                    durable_commit = DurableCommit::indeterminate; persistence_reason = writer->reason(); break;
                case CommitStatus::writing:
                case CommitStatus::prepared:
                    if (monotonic_ns() >= writer_deadline_ns) {
                        durable_commit = commit_authorized ? DurableCommit::indeterminate :
                                                             DurableCommit::retryable_failure;
                        persistence_reason = commit_authorized ? "state_pointer_publication_timeout" :
                                                                 "state_pointer_prepare_timeout";
                    }
                    break;
                }
            }
            if (persistence_start_failed) {
                durable_commit = DurableCommit::retryable_failure;
                persistence_reason = "state_writer_start_failed";
            }
            auto decision = supervisor.step(sample, b, c, candidate_pending, durable_commit, persistence_reason);
            // A result received before the deadline may still be published too late.
            // Do not describe receipt latency as end-to-end output latency.
            const auto selected_ns = monotonic_ns();
            if (phase) phase->selected_ns = selected_ns;
            const bool publication_miss = selected_ns > deadline;
            const auto timing = continuity.acquire(sample.acquired_ns, next_release);
            if (publication_miss) {
                auto stopped = supervisor.stop_output("decision_deadline_exceeded");
                stopped.baseline_check = decision.baseline_check;
                stopped.candidate_check = decision.candidate_check;
                decision = std::move(stopped);
            }
            continuity.decide(selected_ns, decision.output.has_value(), publication_miss);
            bool output_delivered = false;
            if (split_output && decision.output) {
                last_selected_sequence = i;
                std::ostringstream record;
                record << std::setprecision(10)
                       << "{\"type\":\"authoritative_output\",\"schema\":" << (app.id.empty() ? 1 : 2)
                       << ",\"producer_run_id\":\"" << producer_run_id
                       << "\",\"sequence\":" << i << ",\"source\":\"" << name(decision.source) << '"';
                if (app.id.empty()) {
                    record << ",\"position_m\":" << decision.output->position_m;
                } else {
                    record << ",\"contract_id\":\"" << app.id << '"';
                    if (app.scalar()) record << ",\"unit\":\"" << app.unit << '"';
                    record << ',' << std::setprecision(std::numeric_limits<double>::max_digits10);
                    application_output(record, *decision.output, app);
                }
                record << ",\"deadline_ns\":" << deadline;
                if (rolling) {
                    record << ",\"output_artifact\":";
                    const auto& identity = decision.source == Source::candidate ?
                        staging_artifact.identity : incumbent.identity;
                    if (app.id.empty()) artifact_json(record, &identity);
                    else {
                        json_string(record, identity.label);
                        record << ",\"output_generation\":" << identity.generation;
                    }
                }
                record << "}\n";
                const auto bytes = record.str();
                if (monotonic_ns() > deadline) {
                    delivery_error = "output_write_deadline_exceeded";
                } else {
                    delivery_error = authority.write_record(bytes, phase ? &phase->authority_write : nullptr);
                    if (!delivery_error) {
                        output_delivered = true;
                        last_delivered_sequence = i;
                        ++delivered_outputs;
                        const auto write_end_ns = phase ? phase->authority_write.end_ns : monotonic_ns();
                        if (write_end_ns > deadline) {
                            delivery_error = "output_write_returned_after_deadline";
                            if (phase) phase->authority_write.outcome = "accepted_late";
                        }
                    }
                }
                if (delivery_error) {
                    auto stopped = supervisor.stop_output(delivery_error);
                    if (rolling) {
                        decision.event = std::move(stopped.event);
                        decision.reason = std::move(stopped.reason);
                    }
                }
            }
            bool shadow_qualification_omitted = false;
            if (candidate_pending) {
                c = collect(cf, candidate_timing);
                const bool checked = supervisor.finish_pending_candidate(sample, c, decision);
                shadow_qualification_omitted = checked && app.id.empty() && !observe;
                if (shadow_qualification_omitted) ++shadow_qualification_omissions;
            }
            if (supervisor.phase() == Phase::finalizing) {
                if (!writer) {
                    try {
                        writer_deadline_ns = monotonic_ns() + storage_timeout_ns;
                        writer = std::make_unique<CommitWriter>(*store, staging_artifact);
                    } catch (const std::exception&) {
                        // No rename was authorized. On the next sample roll back with a fresh incumbent estimate.
                        persistence_start_failed = true;
                    }
                } else if (!commit_authorized && writer->status() == CommitStatus::prepared) {
                    writer->authorize();
                    commit_authorized = true;
                    writer_deadline_ns = monotonic_ns() + storage_timeout_ns;
                }
            } else if (writer && !commit_authorized) {
                writer->discard();
            }
            active_owner = supervisor.phase() == Phase::failed ? Source::none : decision.source;
            if (control) {
                if (control->awaiting_result() && hook_result.empty()) {
                    const auto state = supervisor.phase();
                    const auto* reason = delivery_error ? delivery_error : decision.reason.c_str();
                    if (state == Phase::committed || state == Phase::rejected ||
                        state == Phase::rolled_back || state == Phase::failed) {
                        hook_exit_code = state == Phase::committed ? 0 :
                            state == Phase::rejected ? 2 : state == Phase::rolled_back ? 3 : 6;
                        const bool needs_reconciliation = state == Phase::failed && commit_authorized &&
                            durable_commit != DurableCommit::retryable_failure;
                        hook_result = reply(needs_reconciliation ? "indeterminate" : name(state), generation, reason,
                                            state == Phase::committed ? &staging_artifact.identity : nullptr);
                    }
                }
            }
            if (!no_telemetry) {
                const SampleTelemetry record{
                    sample, b, c, decision, timing, app, contract.release_rules,
                    seconds, trace.empty() && !external_input ? std::optional<double>{truth} : std::nullopt,
                    supervisor.phase(), active_owner, generation,
                    baseline ? baseline->pid() : -1, candidate ? candidate->pid() : -1,
                    start, next_release, selected_ns, previous_work_completed_ns, publication_miss,
                    external_input, split_output, shadow_qualification_omitted, output_delivered,
                    delivery_error, rolling ? &incumbent.identity : nullptr,
                    rolling ? &staging_artifact.identity : nullptr,
                };
                serialize_sample(out, record);
                if (phase) phase->flush_start_ns = monotonic_ns();
                out << "}\n";
                telemetry.emit();
                if (phase) phase->flush_end_ns = monotonic_ns();
            }
            // Retire children after the decision. They cannot publish directly.
            if (rolling && supervisor.phase() == Phase::committed) {
                retiring = retire_rolling(std::move(baseline), std::move(incumbent.identity.object));
                baseline = std::move(candidate);
                supervisor.adopt_committed();
                incumbent = std::move(staging_artifact);
                staging_artifact = {};
                active_owner = Source::baseline;
            }
            const bool retire_candidate = candidate && !supervisor.needs_candidate();
            const bool retire_baseline = baseline && !supervisor.needs_baseline();
            if (retire_candidate || retire_baseline) {
                const auto retirement_start_ns = monotonic_ns();
                if (retire_candidate && rolling && !retiring.valid())
                    retiring = retire_rolling(std::move(candidate), supervisor.phase() == Phase::failed ?
                                              std::string{} : staging_artifact.identity.object);
                else if (retire_candidate) retire(candidate, candidate_timing);
                if (retire_baseline) retire(baseline, baseline_timing);
                const auto retirement_ns = monotonic_ns() - retirement_start_ns;
                ++worker_retirement_samples;
                max_worker_retirement_ns = std::max(max_worker_retirement_ns, retirement_ns);
            }
            finish_hook();
            if (supervisor.phase() == Phase::failed) break;
            previous_work_completed_ns = monotonic_ns();
            next_release = external_input
                ? next_live_read_ns(sample.acquired_ns, previous_work_completed_ns, contract.period_ns)
                : next_grid_release_ns(start, sample.acquired_ns, previous_work_completed_ns, contract.period_ns);
        }
        if (split_output) ::close(output_fd);
        if (control) {
            finish_hook();
            stager.reset();
            finish_hook();
            writer.reset();
            if (retiring.valid()) retiring.get();
            finish_hook();
            control.reset();
        }
        std::uint64_t telemetry_deadline_ns = 0;
        if (bounded_telemetry) {
            telemetry_deadline_ns = monotonic_ns() + telemetry_shutdown_grace_ns;
            telemetry.drain(telemetry_deadline_ns);
        }
        const auto missing = continuity.acquired - continuity.selected;
        out << "{\"type\":\"summary\",\"phase\":\"" << name(supervisor.phase())
                  << "\",\"samples\":" << continuity.acquired << ",\"outputs\":" << continuity.selected
                  << ",\"missing_outputs\":" << missing
                  << ",\"publication_misses\":" << continuity.decision_deadline_misses
                  << ",\"interrupted\":" << (interrupted ? "true" : "false")
                  << ",\"requested_inputs\":" << requested_json
                  << ",\"acquired_inputs\":" << continuity.acquired
                  << ",\"selected_outputs\":" << continuity.selected
                  << ",\"missing_selected_outputs\":" << missing
                  << ",\"unprocessed_inputs\":" << (until_stopped ? "null" : std::to_string(samples - continuity.acquired))
                  << ",\"decision_deadline_misses\":" << continuity.decision_deadline_misses
                  << ",\"initial_unoccupied_slots\":" << continuity.initial_unoccupied_slots
                  << ",\"skipped_nominal_slots\":" << continuity.skipped_slots
                  << ",\"last_nominal_slot\":";
        if (continuity.last_nominal_slot) out << *continuity.last_nominal_slot;
        else out << "null";
        out << ",\"max_scheduling_lateness_ms\":";
        milliseconds(out, continuity.max_scheduling_lateness_ns);
        out << ",\"max_nominal_slot_lateness_ms\":";
        milliseconds(out, continuity.max_nominal_slot_lateness_ns);
        out << ",\"max_nominal_grid_lateness_ms\":";
        milliseconds(out, continuity.max_nominal_grid_lateness_ns);
        out << ",\"max_acquisition_interval_ms\":";
        milliseconds(out, continuity.max_acquisition_interval_ns);
        out << ",\"max_selected_interval_ms\":";
        milliseconds(out, continuity.max_selected_interval_ns);
        out << ",\"effective_selected_rate_hz\":";
        if (continuity.selected_span_ns)
            out << (continuity.selected - 1) * 1e9 / static_cast<double>(continuity.selected_span_ns);
        else out << "null";
        out << ",\"worker_retirement_samples\":" << worker_retirement_samples
                  << ",\"max_worker_retirement_ns\":";
        if (worker_retirement_samples) out << max_worker_retirement_ns;
        else out << "null";
        if (split_output) {
            out << ",\"authority_source\":\"" << name(active_owner) << '"';
            out << ",\"shadow_qualification_omissions\":" << shadow_qualification_omissions;
            out << ",\"delivered_outputs\":" << delivered_outputs
                << ",\"last_selected_sequence\":" << last_selected_sequence
                << ",\"last_delivered_sequence\":" << last_delivered_sequence
                << ",\"output_delivery_error\":";
            if (delivery_error) json_string(out, delivery_error);
            else out << "null";
        }
        if (rolling) {
            out << ",\"incumbent\":";
            artifact_json(out, &incumbent.identity);
        }
        if (observe) {
            const char* verdict = supervisor.phase() == Phase::failed || (interrupted && !until_stopped) ? "incomplete" :
                supervisor.phase() == Phase::rejected ? "rejected" :
                supervisor.comparison_eligible() ? "eligible" : "insufficient_evidence";
            out << ",\"comparison_verdict\":\"" << verdict << '"';
        }
        if (until_stopped) out << ",\"run_until_stopped\":true";
        if (external_input) {
            out << ",\"input_error\":";
            if (input_error) json_string(out, input_error); else out << "null";
        }
        if (bounded_telemetry) out << ",\"telemetry_records_dropped\":" << telemetry.dropped;
        out << ",\"timing_origin_ns\":" << start;
        out << ",\"external_delivery\":\"unmeasured\"}\n";
        telemetry.emit();
        if (bounded_telemetry) telemetry.drain(telemetry_deadline_ns);
        if (delivery_error) {
            std::ostringstream error;
            error << "shadow-demo: " << delivery_error
                  << " last_selected_sequence=" << last_selected_sequence
                  << " last_delivered_sequence=" << last_delivered_sequence << '\n';
            std::cerr << error.str();
        }
        if (telemetry.dropped) std::cerr << "shadow-demo: telemetry_records_dropped=" +
                                            std::to_string(telemetry.dropped) + "\n";
        for (unsigned i = 0; i < phase_records.size(); ++i) {
            const auto& phase = phase_records[i];
            if (phase.input.receive_start_ns) emit_application_input_timing(phase.input, i + 1);
            if (i < continuity.acquired) emit_phase_timing(phase, i + 1);
        }
        for (unsigned i = 0; i < input_records.size() && input_records[i].receive_start_ns; ++i)
            emit_application_input_timing(input_records[i], i + 1);
        if (phase_timing || input_timing) std::clog.flush();
        if (delivery_error) return 4;
        if (input_error) {
            std::cerr << "shadow-demo: " << input_error << " expected_sequence=" << continuity.acquired + 1 << '\n';
            return 5;
        }
        if (rolling && supervisor.phase() == Phase::failed)
            std::cerr << "shadow-demo: rolling service stopped; query current after recovery\n";
        return interrupted ? 130 : (supervisor.phase() == Phase::failed ? 3 : 0);
    } catch (const std::exception& error) {
        std::cerr << "shadow-demo: " << error.what() << '\n'; return 2;
    }
}
