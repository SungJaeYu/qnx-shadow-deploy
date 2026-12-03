#pragma once
#include "shadow/protocol.hpp"
#include <optional>
#include <vector>
#include <string>

namespace shadow {
struct ApplicationContract {
    std::string id, quantity, unit;
    double minimum = 0, maximum = 0, max_rate = 0, max_step = 0, rollback_slew = 0, residual = 0;
    const shadow_application_v1* native = nullptr;
    bool scalar() const { return !id.empty() && !native; }
    std::uint32_t input_size() const { return native ? native->input_size : sizeof(double); }
    std::uint32_t output_size() const { return native ? native->output_size : sizeof(ScalarOutput); }
    std::string stamp() const { return scalar() ? id + ":" + quantity + ":" + unit : id; }
    std::uint32_t adapter_abi() const { return native ? native->abi : 0; }
    ApplicationPeer peer() const { return {id, input_size(), output_size()}; }
};
// Scalar and native contracts can attach named release rules to live shadow samples.
enum class FieldType { f64, f32, u16, u8 };
struct NumericField {
    FieldType type{};
    unsigned offset = 0;
    unsigned width() const {
        switch (type) {
        case FieldType::f64: return 8;
        case FieldType::f32: return 4;
        case FieldType::u16: return 2;
        case FieldType::u8: return 1;
        }
        return 0;
    }
    double read(const Payload&) const;
};
constexpr std::size_t max_release_rules = 16;
enum class RuleAction { record_only, hold_promotion, reject_candidate };
struct ReleaseRule {
    std::string name, unit;
    NumericField actual, reference;
    bool reference_is_input = true;
    RuleAction action = RuleAction::reject_candidate;
    double limit = 0;
    unsigned window = 1, violations = 1;
};
struct RuleHistory {
    std::uint64_t bits = 0;
    unsigned count = 0;
    bool update(bool violation, const ReleaseRule&);
};
struct Contract {
    std::vector<ReleaseRule> release_rules;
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
    ApplicationContract application;
    bool observe_only = false;
};
enum class Phase { idle, warming, shadowing, probation, finalizing, committed, rejected, rolled_back, failed };
enum class Source { none, baseline, candidate };
const char* name(Phase phase);
const char* name(Source source);
bool accepts_input(const ServiceSample&, const Contract&);
using ApplicationMonitor = std::array<std::uint8_t, SHADOW_APPLICATION_MONITOR_CAPACITY>;
std::string check_observation(const ServiceSample&, const Observation&, const std::optional<ServiceEstimate>&,
                              const Contract&, std::uint64_t receipt_origin_ns, ApplicationMonitor* monitor = nullptr);
class PositionResidualMonitor {
public:
    ApplicationMonitor& application_monitor() { return application_monitor_; }
    bool accepts(const ServiceSample& sample, const ServiceEstimate& estimate, std::uint64_t interval_ns, const Contract& contract);
private:
    std::optional<double> filter_lag_allowance_m_;
    unsigned consecutive_excesses_ = 0;
    ApplicationMonitor application_monitor_{};
};
enum class DurableCommit { waiting, authorized, confirmed, retryable_failure, indeterminate };

struct RuleEvidence {
    double actual, reference, limit;
    unsigned window, count, required;
    std::string unit;
};
struct Decision {
    std::optional<RuleEvidence> rule;
    // Nonzero entries mark active record-only windows, indexed by contract rule.
    std::array<std::uint8_t, max_release_rules> recorded_counts{};
    Phase phase = Phase::shadowing;
    Source source = Source::none;
    std::optional<ServiceEstimate> output;
    std::string event;
    std::string reason;
    std::string baseline_check;
    std::string candidate_check;
};
class Supervisor {
public:
    explicit Supervisor(Contract contract, bool candidate_started = true, bool durable = false);
    Decision step(const ServiceSample& sample, const Observation& baseline, const Observation& candidate,
                  bool candidate_pending = false, DurableCommit commit = DurableCommit::waiting,
                  const char* persistence_reason = nullptr);
    bool finish_pending_candidate(const ServiceSample& sample, const Observation& candidate, Decision& decision);
    Decision stop_output(const std::string& reason);
    bool begin_staging();
    void adopt_committed();
    void begin_shadowing(const ServiceEstimate& last_replayed, const PositionResidualMonitor& replay_monitor = {});
    void reject_staging(const std::string& reason);
    bool request_cancel();
    bool application_promotion_ready() const {
        return !contract_.application.id.empty() && qualified_ >= contract_.qualification_samples;
    }
    bool comparison_eligible() const { return eligible_ && phase_ == Phase::shadowing; }
    Phase phase() const { return phase_; }
    bool needs_baseline() const { return phase_ != Phase::committed && phase_ != Phase::failed; }
    bool needs_candidate() const {
        return phase_ == Phase::shadowing || phase_ == Phase::probation || phase_ == Phase::finalizing || phase_ == Phase::committed;
    }
private:
    void advance_shadow(const ServiceSample&, const ServiceEstimate& baseline, const ServiceEstimate& candidate,
                        const std::optional<ServiceEstimate>& previous, std::uint64_t interval_ns, Decision&);
    bool rules_allow(const ServiceSample&, const ServiceEstimate& baseline, const ServiceEstimate& candidate,
                     Decision&);
    std::vector<RuleHistory> rule_history_;
    std::optional<ServiceEstimate> pending_previous_output_;
    Contract contract_;
    bool durable_ = false;
    Phase phase_ = Phase::shadowing;
    unsigned qualified_ = 0;
    unsigned probation_ = 0;
    std::uint64_t last_sequence_ = 0;
    std::uint64_t last_acquired_ns_ = 0;
    std::uint64_t last_sample_interval_ns_ = 0;
    std::optional<ServiceEstimate> last_baseline_, last_candidate_, last_output_;
    PositionResidualMonitor baseline_residual_, candidate_residual_;
    Source last_source_ = Source::none;
    bool eligible_ = false;
    bool cancel_requested_ = false;
    std::string pending_event_, pending_reason_;
};
} // namespace shadow
