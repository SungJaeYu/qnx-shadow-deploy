#pragma once
#include "shadow/policy.hpp"
#include "shadow/process.hpp"
#include <functional>
#include <future>
#include <memory>
#include <string>
#include <thread>
#include <vector>

namespace shadow {
constexpr std::size_t history_capacity = 64;
struct CandidateManifest {
    std::string artifact, executable, mode;
    unsigned replay_samples = 0, fault_after = 0;
    WorkerArguments arguments{};
};
CandidateManifest read_manifest(const std::string& path, const ApplicationContract& application = {});
bool valid_artifact_label(const std::string& label);
bool valid_worker_mode(const std::string& mode);
const char* native_architecture();
const char* native_os();

struct ArtifactIdentity {
    unsigned generation = 0;
    std::string label, object;
};
struct StoredArtifact {
    ArtifactIdentity identity;
    std::string executable, mode, digest;
    unsigned fault_after = 0;
    WorkerLaunch launch = WorkerLaunch::standard;
    std::string contract_stamp{};
    std::uint32_t input_size = 0, output_size = 0, adapter_abi = 0;
    WorkerArguments arguments{};
};
class DeploymentState;

// One prestarted staging thread. The broker submits at most one job at a time.
class StagingExecutor {
public:
    using ThreadLauncher = std::thread (*)(std::function<void()>);
    static std::unique_ptr<StagingExecutor> try_start(ThreadLauncher launch = nullptr);

    ~StagingExecutor();
    // Called by the broker. Returns an invalid future when the slot is busy.
    std::future<void> submit(std::function<void()> task);

private:
    explicit StagingExecutor(ThreadLauncher launch);
    struct Impl;
    std::unique_ptr<Impl> impl_;
};
struct StagingStatus {
    bool done = false;
    int pid = -1;
    unsigned replayed = 0;
    std::uint64_t through_sequence = 0;
    std::string artifact, error;
};
struct PreparedCandidate {
    std::unique_ptr<WorkerProcess> worker;
    ServiceEstimate last_replayed;
    StoredArtifact artifact;
    PositionResidualMonitor replay_monitor;
};
// All file IO, startup, replay exchanges, and cancellation cleanup run off the broker.
// Only one candidate can be staging; the bounded backlog never drops input silently.
class CandidateStager {
public:
    CandidateStager(std::string manifest, std::vector<ServiceSample> history, Contract contract,
                    WorkerLaunch launch = WorkerLaunch::standard,
                    unsigned generation = 0, const DeploymentState* state = nullptr,
                    StagingExecutor* executor = nullptr);
    ~CandidateStager();
    CandidateStager(const CandidateStager&) = delete;
    CandidateStager& operator=(const CandidateStager&) = delete;
    void enqueue(const ServiceSample& sample);
    void cancel();
    StagingStatus status() const;
    bool try_status(StagingStatus& status) const;
    PreparedCandidate take_if_ready(std::uint64_t through_sequence);
private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};
} // namespace shadow
