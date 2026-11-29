#pragma once

#include "shadow/staging.hpp"
#include <atomic>
#include <thread>

namespace shadow {
class DeploymentState {
public:
    DeploymentState(std::string directory, bool initialize);
    ~DeploymentState();
    DeploymentState(const DeploymentState&) = delete;
    DeploymentState& operator=(const DeploymentState&) = delete;

    StoredArtifact pin(StoredArtifact artifact) const;
    StoredArtifact read_current() const;
    void seed(const StoredArtifact& artifact) const;
    void reconcile_objects(const ArtifactIdentity& incumbent) const;
    void discard_object(const std::string& object) const noexcept;
private:
    friend class CommitWriter;
    std::string path(const std::string& name) const;
    std::string prepare_pointer(const StoredArtifact& artifact) const;
    bool rename_pointer(const std::string& temporary) const;
    void sync_metadata() const;
    std::string directory_;
    int lock_fd_ = -1;
    int directory_fd_ = -1;
    int metadata_sync_fd_ = -1;
};

enum class CommitStatus { writing, prepared, committed, before_rename_failed, after_rename_failed };
class CommitWriter {
public:
    CommitWriter(const DeploymentState& state, StoredArtifact artifact);
    ~CommitWriter();
    CommitStatus status() const { return status_.load(); }
    bool done() const { return done_.load(); }
    const char* reason() const { return reason_; }
    void discard() {
        auto waiting = Action::wait;
        action_.compare_exchange_strong(waiting, Action::discard);
    }
    void authorize() { action_ = Action::publish; }
private:
    enum class Action { wait, discard, publish };
    std::atomic<CommitStatus> status_{CommitStatus::writing};
    std::atomic<Action> action_{Action::wait};
    std::atomic<bool> done_{false};
    const char* reason_ = nullptr;
    std::thread thread_;
};
} // namespace shadow
