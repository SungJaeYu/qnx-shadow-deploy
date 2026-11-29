#pragma once
#include "shadow/protocol.hpp"
#include <optional>
#include <string>

namespace shadow {
struct Contract {
    std::uint64_t deadline_ns = 10000000;
    double max_position_m = 1000;
    double max_velocity_mps = 100;
    double max_step_m = 5;
    unsigned qualification_samples = 20;
    unsigned probation_samples = 40;
    std::uint64_t period_ns = 20000000;
    double residual_allowance_m = 1.0;
    unsigned residual_excess_samples = 5;
    bool residual_demo_lag = true;
};
enum class Phase { idle, warming, shadowing, probation, finalizing, committed, rejected, rolled_back, failed };
enum class Source { none, baseline, candidate };
const char* name(Phase phase);
const char* name(Source source);
std::string check_observation(const Sample&, const Observation&, const std::optional<Estimate>&,
                              const Contract&, std::uint64_t receipt_origin_ns);
class PositionResidualMonitor {
public:
    bool accepts(const Sample& sample, const Estimate& estimate, std::uint64_t interval_ns, const Contract& contract);
private:
    std::optional<double> filter_lag_allowance_m_;
    unsigned consecutive_excesses_ = 0;
};
enum class DurableCommit { waiting, authorized, confirmed, retryable_failure, indeterminate };

struct Decision {
    Phase phase = Phase::shadowing;
    Source source = Source::none;
    std::optional<Estimate> output;
    std::string event;
    std::string reason;
    std::string baseline_check;
    std::string candidate_check;
};
class Supervisor {
public:
    explicit Supervisor(Contract contract, bool candidate_started = true, bool durable = false);
    Decision step(const Sample& sample, const Observation& baseline, const Observation& candidate,
                  bool candidate_pending = false, DurableCommit commit = DurableCommit::waiting,
                  const char* persistence_reason = nullptr);
    bool finish_pending_candidate(const Sample& sample, const Observation& candidate, Decision& decision);
    Decision stop_output(const std::string& reason);
    bool begin_staging();
    void adopt_committed();
    void begin_shadowing(const Estimate& last_replayed);
    void reject_staging(const std::string& reason);
    bool request_cancel();
    Phase phase() const { return phase_; }
    bool needs_baseline() const { return phase_ != Phase::committed && phase_ != Phase::failed; }
    bool needs_candidate() const {
        return phase_ == Phase::shadowing || phase_ == Phase::probation || phase_ == Phase::finalizing || phase_ == Phase::committed;
    }
private:
    Contract contract_;
    bool durable_ = false;
    Phase phase_ = Phase::shadowing;
    unsigned qualified_ = 0;
    unsigned probation_ = 0;
    std::uint64_t last_sequence_ = 0;
    std::uint64_t last_acquired_ns_ = 0;
    std::uint64_t last_sample_interval_ns_ = 0;
    std::optional<Estimate> last_baseline_, last_candidate_, last_output_;
    PositionResidualMonitor baseline_residual_, candidate_residual_;
    bool cancel_requested_ = false;
    std::string pending_event_, pending_reason_;
};
} // namespace shadow
