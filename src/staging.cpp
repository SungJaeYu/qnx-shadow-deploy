#include "shadow/staging.hpp"
#include "shadow/deployment_state.hpp"
#include <algorithm>
#include <atomic>
#include "shadow/io.hpp"
#include <cerrno>
#include <condition_variable>
#include <deque>
#include <fcntl.h>
#include <map>
#include <mutex>
#include <sstream>
#include <stdexcept>
#include <sys/stat.h>
#include <system_error>
#include <thread>
#include <unistd.h>

namespace shadow {
const char* native_architecture() {
#if defined(__aarch64__) || defined(__arm64__)
    return "aarch64";
#elif defined(__x86_64__)
    return "x86_64";
#else
    return "unsupported";
#endif
}
const char* native_os() {
#ifdef __QNXNTO__
    return "qnx";
#elif defined(__APPLE__)
    return "darwin";
#elif defined(__linux__)
    return "linux";
#else
    return "unsupported";
#endif
}
bool valid_artifact_label(const std::string& label) {
    return !label.empty() && label.size() <= 64 && label.find_first_not_of(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.") == std::string::npos;
}
bool valid_worker_mode(const std::string& mode) {
    const std::vector<std::string> modes{"good", "baseline", "bad-units", "delay", "crash", "nan",
                                         "stale", "bad-header", "offset"};
    return std::find(modes.begin(), modes.end(), mode) != modes.end();
}
CandidateManifest read_manifest(const std::string& path, const ApplicationContract& application) {
    // Do not open a FIFO or wait on a device masquerading as a local manifest.
    const int fd = open(path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) throw std::runtime_error("manifest_open_failed");
    struct Close { int fd; ~Close() { close(fd); } } guard{fd};
    struct stat info{};
    if (fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_size <= 0 || info.st_size > 4096)
        throw std::runtime_error("manifest_not_bounded_regular_file");
    std::string content;
    char buffer[512];
    for (;;) {
        const auto count = read(fd, buffer, sizeof(buffer));
        if (count < 0 && errno == EINTR) continue;
        if (count < 0) throw std::runtime_error("manifest_read_failed");
        if (!count) break;
        content.append(buffer, static_cast<std::size_t>(count));
        if (content.size() > 4096) throw std::runtime_error("manifest_too_large");
    }
    std::map<std::string, std::string> fields;
    std::istringstream stream(content);
    std::string line;
    while (std::getline(stream, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.empty() || line[0] == '#') continue;
        const auto equal = line.find('=');
        if (equal == std::string::npos || !equal ||
            !fields.emplace(line.substr(0, equal), line.substr(equal + 1)).second)
            throw std::runtime_error("manifest_invalid_or_duplicate_field");
    }
    const bool is_application = !application.id.empty();
    const std::vector<std::string> keys{"format", "artifact", "executable", "protocol", "architecture",
        "os", "contract", "replay_samples"};
    for (const auto& key : keys)
        if (!fields.count(key) || fields.at(key).empty()) throw std::runtime_error("manifest_field_set_mismatch");
    const auto require_fields = [&](std::initializer_list<const char*> required) {
        for (const auto* key : required)
            if (!fields.count(key) || fields.at(key).empty()) throw std::runtime_error("manifest_field_set_mismatch");
    };
    if (is_application) require_fields({"input_size", "output_size", "adapter_abi", "argc"});
    else {
        require_fields({"mode", "fault_after"});
        if (fields.size() != keys.size() + 2) throw std::runtime_error("manifest_field_set_mismatch");
    }
    const auto version = application.id.empty() ? protocol_version : application_protocol_version;
    const auto expected_format = application.id.empty() ? "1" : "2";
    if (fields.at("format") != expected_format || fields.at("protocol") != std::to_string(version))
        throw std::runtime_error("manifest_protocol_mismatch");
    if (fields.at("architecture") != native_architecture() || fields.at("os") != native_os())
        throw std::runtime_error("manifest_target_mismatch");
    const auto expected_contract = application.id.empty() ? "position-m-velocity-mps-v1" : application.stamp();
    if (fields.at("contract") != expected_contract)
        throw std::runtime_error("manifest_contract_mismatch");
    auto number = [&](const std::string& key, unsigned maximum) {
        const auto& text = fields.at(key);
        if (text.find_first_not_of("0123456789") != std::string::npos)
            throw std::runtime_error("manifest_invalid_number");
        unsigned long result = 0;
        try { result = std::stoul(text); } catch (...) { throw std::runtime_error("manifest_invalid_number"); }
        if (result > maximum) throw std::runtime_error("manifest_invalid_number");
        return static_cast<unsigned>(result);
    };
    CandidateManifest result{fields.at("artifact"), fields.at("executable"), {},
                             number("replay_samples", history_capacity), 0};
    if (is_application) {
        if (number("input_size", SHADOW_APPLICATION_PAYLOAD_CAPACITY) != application.input_size() ||
            number("output_size", SHADOW_APPLICATION_PAYLOAD_CAPACITY) != application.output_size() ||
            number("adapter_abi", SHADOW_APPLICATION_ABI) != application.adapter_abi())
            throw std::runtime_error("manifest_application_schema_mismatch");
        const auto argc = number("argc", max_worker_arguments);
        if (fields.size() != keys.size() + 4 + argc)
            throw std::runtime_error("manifest_worker_arguments_invalid");
        for (unsigned i = 0; i < argc; ++i) {
            const auto entry = fields.find("arg_" + std::to_string(i));
            if (entry == fields.end() || !valid_worker_argument(entry->second))
                throw std::runtime_error("manifest_worker_arguments_invalid");
            result.arguments.push_back(entry->second);
        }
    } else {
        result.mode = fields.at("mode");
        result.fault_after = number("fault_after", 1000000);
    }
    if (!result.replay_samples) throw std::runtime_error("manifest_invalid_replay_window");
    if (!valid_artifact_label(result.artifact))
        throw std::runtime_error("manifest_invalid_artifact_id");
    if (result.executable.find('\0') != std::string::npos)
        throw std::runtime_error("manifest_invalid_executable");
    if (result.executable[0] != '/') {
        const auto slash = path.find_last_of('/');
        result.executable = (slash == std::string::npos ? "./" : path.substr(0, slash + 1)) + result.executable;
    }
    if (stat(result.executable.c_str(), &info) || !S_ISREG(info.st_mode) || access(result.executable.c_str(), X_OK))
        throw std::runtime_error("manifest_executable_unavailable");
    if (!is_application && !valid_worker_mode(result.mode)) throw std::runtime_error("manifest_unknown_worker_mode");
    return result;
}

struct StagingExecutor::Impl {
    struct Job {
        std::function<void()> task;
        std::promise<void> completion;
    };
    static_assert(std::atomic<Job*>::is_always_lock_free);
    std::atomic<Job*> slot{nullptr};
    int read_fd = -1, write_fd = -1;
    std::thread thread;

    ~Impl() {
        // Closing the notification writer lets the thread finish any submitted
        // job, then observe EOF. Keep the reader valid until that thread exits.
        if (write_fd >= 0) ::close(write_fd);
        if (thread.joinable()) thread.join();
        if (read_fd >= 0) ::close(read_fd);
    }

    void run() {
        for (;;) {
            char notification;
            ssize_t received;
            do { received = ::read(read_fd, &notification, 1); } while (received < 0 && errno == EINTR);
            if (received != 1) return;
            std::unique_ptr<Job> job(slot.load(std::memory_order_acquire));
            std::exception_ptr error;
            try { job->task(); }
            catch (...) { error = std::current_exception(); }
            auto completion = std::move(job->completion);
            job.reset();
            // A caller that observes completion can submit the next job.
            slot.store(nullptr, std::memory_order_release);
            if (error) completion.set_exception(error);
            else completion.set_value();
        }
    }
};

StagingExecutor::StagingExecutor(ThreadLauncher launch) : impl_(std::make_unique<Impl>()) {
    int endpoints[2];
    if (::pipe(endpoints) != 0)
        throw std::system_error(errno, std::generic_category());
    impl_->read_fd = endpoints[0];
    impl_->write_fd = endpoints[1];
    for (auto* endpoint : {&impl_->read_fd, &impl_->write_fd}) {
        // Preserve closed standard descriptors, especially the control input.
        if (*endpoint <= STDERR_FILENO) {
            const auto moved = ::fcntl(*endpoint, F_DUPFD, STDERR_FILENO + 1);
            if (moved == -1) throw std::system_error(errno, std::generic_category());
            ::close(*endpoint);
            *endpoint = moved;
        }
        if (::fcntl(*endpoint, F_SETFD, FD_CLOEXEC) == -1)
            throw std::system_error(errno, std::generic_category());
    }
    if (::fcntl(impl_->write_fd, F_SETFL, O_NONBLOCK) == -1)
        throw std::system_error(errno, std::generic_category());
    auto run = [impl = impl_.get()] { impl->run(); };
    impl_->thread = launch ? launch(run) : std::thread(run);
}

std::unique_ptr<StagingExecutor> StagingExecutor::try_start(ThreadLauncher launch) {
    try { return std::unique_ptr<StagingExecutor>(new StagingExecutor(launch)); }
    catch (const std::system_error&) { return nullptr; }
    catch (const std::bad_alloc&) { return nullptr; }
}

StagingExecutor::~StagingExecutor() = default;

std::future<void> StagingExecutor::submit(std::function<void()> task) {
    if (impl_->slot.load(std::memory_order_acquire)) return {};
    auto job = std::make_unique<Impl::Job>();
    job->task = std::move(task);
    auto completion = job->completion.get_future();
    impl_->slot.store(job.release(), std::memory_order_release);

    const char notification = 0;
    ssize_t written;
    do { written = ::write(impl_->write_fd, &notification, 1); } while (written < 0 && errno == EINTR);
    if (written != 1) {
        const auto error = errno;
        delete impl_->slot.exchange(nullptr, std::memory_order_acq_rel);
        throw std::system_error(error, std::generic_category());
    }
    return completion;
}

struct CandidateStager::Impl {
    mutable std::mutex mutex;
    std::condition_variable cv;
    std::deque<ServiceSample> queue;
    std::unique_ptr<WorkerProcess> worker;
    std::optional<ServiceEstimate> previous;
    PositionResidualMonitor replay_monitor;
    StagingStatus state;
    StoredArtifact artifact;
    bool stopping = false, busy = true, transferred = false;
    std::uint64_t enqueued = 0;
    std::thread thread;
    std::future<void> completion;

    StagingStatus snapshot() const {
        auto status = state;
        if (status.done && completion.valid())
            status.done = completion.wait_for(std::chrono::nanoseconds::zero()) == std::future_status::ready;
        return status;
    }

    void run(const std::string& path, const std::vector<ServiceSample>& history, const Contract& contract,
             WorkerLaunch launch, unsigned generation, const DeploymentState* store) {
        std::string object;
        try {
            const auto start = monotonic_ns();
            const auto manifest = read_manifest(path, contract.application);
            if (history.size() < manifest.replay_samples) throw std::runtime_error("insufficient_replay_history");
            StoredArtifact prepared{{generation, manifest.artifact, "generation-" + std::to_string(generation)},
                                    manifest.executable, manifest.mode, {}, manifest.fault_after, launch, contract.application.stamp()};
            if (!contract.application.id.empty()) {
                prepared.input_size = contract.application.input_size();
                prepared.output_size = contract.application.output_size();
                prepared.adapter_abi = contract.application.adapter_abi();
                prepared.arguments = manifest.arguments;
            }
            if (store) {
                prepared = store->pin(std::move(prepared));
                object = prepared.identity.object;
                std::lock_guard<std::mutex> lock(mutex);
                if (stopping) throw std::runtime_error("state_preparation_cancelled");
            }
            auto started = std::make_unique<WorkerProcess>(prepared.executable, prepared.mode,
                                                           prepared.fault_after, prepared.launch, contract.application.peer(),
                                                           prepared.arguments);
            {
                std::lock_guard<std::mutex> lock(mutex);
                state.pid = started->pid(); state.artifact = manifest.artifact;
                worker = std::move(started);
                artifact = std::move(prepared);
                // Live samples may have arrived while startup was in progress.
                queue.insert(queue.begin(), history.end() - manifest.replay_samples, history.end());
                if (queue.size() > history_capacity) { state.error = "replay_backlog_overflow"; stopping = true; }
                busy = false;
            }
            PositionResidualMonitor residual;
            for (;;) {
                ServiceSample sample;
                {
                    std::unique_lock<std::mutex> lock(mutex);
                    cv.wait(lock, [&] { return stopping || !queue.empty(); });
                    if (stopping) break;
                    sample = queue.front(); queue.pop_front(); busy = true;
                }
                if (monotonic_ns() - start > 5000000000ULL) throw std::runtime_error("state_preparation_deadline_exceeded");
                const auto receipt_origin = monotonic_ns();
                const auto observation = worker->submit(sample, receipt_origin + contract.deadline_ns * 3 / 4).get();
                // Keep the original sequence/time for state evolution. Only transport timing
                // starts now; historical samples never count as fresh qualification output.
                const auto reason = check_observation(sample, observation, previous, contract, receipt_origin,
                                                      &residual.application_monitor());
                if (reason != "ok") throw std::runtime_error("replay_" + reason);
                const auto interval_ns = previous ?
                    std::max(contract.period_ns, sample.acquired_ns - previous->acquired_ns) : contract.period_ns;
                if (!residual.accepts(sample, observation.estimate, interval_ns, contract))
                    throw std::runtime_error("replay_measurement_residual_exceeded");
                {
                    std::lock_guard<std::mutex> lock(mutex);
                    previous = observation.estimate; replay_monitor = residual; ++state.replayed;
                    state.through_sequence = sample.sequence; busy = false;
                }
            }
        } catch (const std::exception& error) {
            std::lock_guard<std::mutex> lock(mutex);
            if (state.error.empty()) state.error = error.what();
            stopping = true;
        }
        // Cleanup can wait for an exchange or startup timeout, never on the broker's loop.
        worker.reset();
        bool discard = false;
        {
            std::lock_guard<std::mutex> lock(mutex);
            discard = store && !transferred;
        }
        if (discard) store->discard_object(object);
        std::lock_guard<std::mutex> lock(mutex);
        state.done = true;
    }
};
CandidateStager::CandidateStager(std::string manifest, std::vector<ServiceSample> history, Contract contract,
                                 WorkerLaunch launch, unsigned generation, const DeploymentState* store,
                                 StagingExecutor* executor)
    : impl_(std::make_unique<Impl>()) {
    if (!history.empty()) impl_->enqueued = history.back().sequence;
    auto run = [this, manifest = std::move(manifest), history = std::move(history), contract, launch, generation, store] {
        impl_->run(manifest, history, contract, launch, generation, store);
    };
    if (executor) {
        impl_->completion = executor->submit(std::move(run));
        if (!impl_->completion.valid())
            throw std::system_error(std::make_error_code(std::errc::device_or_resource_busy));
    } else {
        impl_->thread = std::thread(std::move(run));
    }
}
CandidateStager::~CandidateStager() {
    cancel();
    if (impl_->completion.valid()) impl_->completion.wait();
    if (impl_->thread.joinable()) impl_->thread.join();
}
void CandidateStager::enqueue(const ServiceSample& sample) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    if (impl_->stopping) return;
    if (sample.sequence != impl_->enqueued + 1 || impl_->queue.size() >= history_capacity) {
        impl_->state.error = sample.sequence != impl_->enqueued + 1 ? "replay_input_gap" : "replay_backlog_overflow";
        impl_->stopping = true;
    } else { impl_->queue.push_back(sample); impl_->enqueued = sample.sequence; }
    impl_->cv.notify_one();
}
void CandidateStager::cancel() {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    impl_->stopping = true; impl_->cv.notify_one();
}
StagingStatus CandidateStager::status() const {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    return impl_->snapshot();
}
bool CandidateStager::try_status(StagingStatus& status) const {
    std::unique_lock<std::mutex> lock(impl_->mutex, std::try_to_lock);
    if (!lock.owns_lock()) return false;
    status = impl_->snapshot();
    return true;
}
PreparedCandidate CandidateStager::take_if_ready(std::uint64_t through_sequence) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    if (impl_->stopping || impl_->busy || !impl_->queue.empty() || !impl_->worker || !impl_->previous ||
        impl_->state.through_sequence != through_sequence) return {};
    impl_->transferred = true;
    impl_->stopping = true; impl_->cv.notify_one();
    return {std::move(impl_->worker), *impl_->previous, std::move(impl_->artifact), impl_->replay_monitor};
}
} // namespace shadow
