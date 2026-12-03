#include "shadow/policy.hpp"
#include <algorithm>
#include <cmath>
#include <cstring>
#include <stdexcept>

namespace shadow {
namespace {
constexpr double demo_motion_bound_mps = 2.0;

double motion_allowance_m(std::uint64_t interval_ns) {
    return demo_motion_bound_mps * (interval_ns / 1e9);
}

template<class T>
T decode(const Payload& payload) {
    T value{};
    std::memcpy(&value, payload.data(), sizeof(value));
    return value;
}

bool allows_switch(const ServiceSample& sample, const ServiceEstimate& previous,
                   const ServiceEstimate& proposed, const Contract& contract) {
    const auto& app = contract.application;
    if (app.native) return app.native->allow_switch(sample.payload.data(), previous.payload.data(), proposed.payload.data());
    if (app.scalar()) return std::abs(decode<ScalarOutput>(proposed.payload).value -
                                     decode<ScalarOutput>(previous.payload).value) <= app.max_step;
    return std::abs(proposed.position_m - previous.position_m) <= contract.max_step_m;
}

bool has_rollback_margin(const ServiceSample& sample, const ServiceEstimate& baseline, const ServiceEstimate& candidate,
                         std::uint64_t interval_ns, const Contract& contract) {
    const auto& app = contract.application;
    if (app.native) return app.native->allow_fallback(sample.payload.data(), candidate.payload.data(), baseline.payload.data());
    if (app.scalar()) return std::abs(decode<ScalarOutput>(candidate.payload).value -
                                     decode<ScalarOutput>(baseline.payload).value) +
        app.rollback_slew * (interval_ns / 1e9) <= app.max_step;
    return std::abs(candidate.position_m - baseline.position_m) + motion_allowance_m(interval_ns)
        <= contract.max_step_m;
}
} // namespace

double NumericField::read(const Payload& bytes) const {
    std::uint64_t raw = 0;
    for (unsigned i = 0; i < width(); ++i)
        raw |= std::uint64_t(bytes[offset + i]) << (8 * i);
    if (type == FieldType::f64) {
        double value;
        std::memcpy(&value, &raw, sizeof(value));
        return value;
    }
    if (type == FieldType::f32) {
        const auto bits = static_cast<std::uint32_t>(raw);
        float value;
        std::memcpy(&value, &bits, sizeof(value));
        return value;
    }
    return static_cast<double>(raw);
}
bool RuleHistory::update(bool violation, const ReleaseRule& rule) {
    if ((bits >> (rule.window - 1)) & 1U) --count;
    bits = (bits << 1) | static_cast<unsigned>(violation);
    if (violation) ++count;
    return count >= rule.violations;
}
bool Supervisor::rules_allow(const ServiceSample& sample, const ServiceEstimate& baseline,
                             const ServiceEstimate& candidate, Decision& d) {
    const ReleaseRule* fired = nullptr;
    for (std::size_t i = 0; i < contract_.release_rules.size(); ++i) {
        const auto& rule = contract_.release_rules[i];
        const auto actual = rule.actual.read(candidate.payload);
        const auto reference = rule.reference.read(rule.reference_is_input ? sample.payload : baseline.payload);
        const bool violation = !std::isfinite(actual) || !std::isfinite(reference) ||
                               std::abs(actual - reference) > rule.limit;
        if (!rule_history_[i].update(violation, rule)) continue;
        if (rule.action == RuleAction::record_only) {
            d.recorded_counts[i] = static_cast<std::uint8_t>(rule_history_[i].count);
            continue;
        }
        if (!fired || (fired->action == RuleAction::hold_promotion && rule.action == RuleAction::reject_candidate)) {
            fired = &rule;
            d.rule = RuleEvidence{actual, reference, rule.limit, rule.window, rule_history_[i].count,
                                  rule.violations, rule.unit};
        }
    }
    if (!fired) return true;
    eligible_ = false;
    const bool held = fired->action == RuleAction::hold_promotion;
    if (!held) phase_ = Phase::rejected;
    d.event = held ? "promotion_held" : "candidate_rejected";
    d.reason = "validation." + fired->name;
    return false;
}

bool PositionResidualMonitor::accepts(const ServiceSample& sample, const ServiceEstimate& estimate,
                                      std::uint64_t interval_ns, const Contract& contract) {
    const auto& app = contract.application;
    if (app.native) return true;
    if (app.scalar()) {
        const auto value = decode<ScalarOutput>(estimate.payload).value;
        if (std::abs(value - decode<double>(sample.payload)) <= app.residual) consecutive_excesses_ = 0;
        else if (consecutive_excesses_ < contract.residual_excess_samples) ++consecutive_excesses_;
        return consecutive_excesses_ < contract.residual_excess_samples;
    }
    double limit_m = contract.residual_allowance_m;
    // Alpha 0.25 is the slowest supported demo filter. The allowance decays
    // like that filter after a long acquisition interval.
    if (contract.residual_demo_lag) {
        constexpr double lag_retention = 0.75;
        const double movement_m = motion_allowance_m(interval_ns);
        filter_lag_allowance_m_ = lag_retention *
            (filter_lag_allowance_m_.value_or(3.0 * movement_m) + movement_m);
        limit_m += *filter_lag_allowance_m_;
    }
    const double residual_m = std::abs(estimate.position_m - sample.position_m);
    if (residual_m <= limit_m) {
        consecutive_excesses_ = 0;
    } else if (consecutive_excesses_ < contract.residual_excess_samples) {
        ++consecutive_excesses_;
    }
    return consecutive_excesses_ < contract.residual_excess_samples;
}
const char* name(Phase p) {
    switch (p) {
    case Phase::idle: return "idle";
    case Phase::warming: return "warming";
    case Phase::shadowing: return "shadowing";
    case Phase::probation: return "probation";
    case Phase::finalizing: return "finalizing";
    case Phase::committed: return "committed";
    case Phase::rejected: return "rejected";
    case Phase::rolled_back: return "rolled_back";
    case Phase::failed: return "failed";
    }
    return "failed";
}
const char* name(Source s) {
    switch (s) {
    case Source::baseline: return "baseline";
    case Source::candidate: return "candidate";
    case Source::none: return "none";
    }
    return "none";
}
Supervisor::Supervisor(Contract c, bool candidate_started, bool durable) : rule_history_(c.release_rules.size()), contract_(c), durable_(durable),
    phase_(candidate_started ? Phase::shadowing : Phase::idle) {
    if (c.release_rules.size() > max_release_rules) throw std::invalid_argument("too many validation rules");
    if (!c.deadline_ns || !c.period_ns || !c.qualification_samples || !c.probation_samples)
        throw std::invalid_argument("Contract timing and sample counts must be positive");
    if (c.application.id.empty()) {
        if (!std::isfinite(c.residual_allowance_m) || c.residual_allowance_m < 0 || !c.residual_excess_samples)
            throw std::invalid_argument("Invalid position residual policy");
        if (!std::isfinite(c.max_position_m) || c.max_position_m <= 0 ||
            !std::isfinite(c.max_velocity_mps) || c.max_velocity_mps <= 0 ||
            !std::isfinite(c.max_step_m) || c.max_step_m <= 0)
            throw std::invalid_argument("Range contract limits must be positive and finite");
    }
}
Decision Supervisor::stop_output(const std::string& reason) {
    phase_ = Phase::failed;
    Decision decision; decision.phase = phase_; decision.event = "output_stopped"; decision.reason = reason;
    return decision;
}
bool Supervisor::begin_staging() {
    if (phase_ != Phase::idle && phase_ != Phase::rejected && phase_ != Phase::rolled_back) return false;
    phase_ = Phase::warming; qualified_ = 0; probation_ = 0; eligible_ = false;
    std::fill(rule_history_.begin(), rule_history_.end(), RuleHistory{});
    last_candidate_.reset();
    candidate_residual_ = {};
    cancel_requested_ = false;
    pending_event_ = "candidate_staged"; pending_reason_ = "state_preparation_started";
    return true;
}
void Supervisor::adopt_committed() {
    if (phase_ != Phase::committed) throw std::logic_error("Candidate is not committed");
    last_baseline_ = std::move(last_candidate_);
    baseline_residual_ = std::move(candidate_residual_);
    last_source_ = Source::baseline;
    phase_ = Phase::idle;
}
void Supervisor::begin_shadowing(const ServiceEstimate& last_replayed, const PositionResidualMonitor& replay_monitor) {
    if (phase_ != Phase::warming) throw std::logic_error("Candidate is not warming");
    phase_ = Phase::shadowing; last_candidate_ = last_replayed;
    if (!contract_.application.id.empty()) candidate_residual_ = replay_monitor;
    pending_event_ = "candidate_ready"; pending_reason_ = "replay_caught_up";
}
void Supervisor::reject_staging(const std::string& reason) {
    if (phase_ != Phase::warming) throw std::logic_error("Candidate is not warming");
    phase_ = Phase::rejected;
    pending_event_ = "candidate_rejected"; pending_reason_ = reason;
}
bool Supervisor::request_cancel() {
    if (phase_ != Phase::warming && phase_ != Phase::shadowing && phase_ != Phase::probation &&
        phase_ != Phase::finalizing) return false;
    cancel_requested_ = true; return true;
}
bool accepts_input(const ServiceSample& sample, const Contract& contract) {
    const auto& app = contract.application;
    const auto version = app.id.empty() ? protocol_version : application_protocol_version;
    if (!valid_header(sample.header, Kind::sample, version)) return false;
    if (app.native) return app.native->accept_input(sample.payload.data());
    if (app.scalar()) {
        const auto value = decode<double>(sample.payload);
        return std::isfinite(value) && value >= app.minimum && value <= app.maximum;
    }
    return std::isfinite(sample.position_m);
}

std::string check_observation(const ServiceSample& s, const Observation& o,
                              const std::optional<ServiceEstimate>& previous, const Contract& contract,
                              std::uint64_t receipt_origin_ns, ApplicationMonitor* monitor) {
    switch (o.status) {
    case TransportStatus::timeout: return "deadline_exceeded";
    case TransportStatus::disconnected: return "worker_disconnected";
    case TransportStatus::protocol_error: return "protocol_mismatch";
    case TransportStatus::unavailable: return "unavailable";
    case TransportStatus::ok: break;
    }
    const auto& e = o.estimate;
    const auto& app = contract.application;
    const auto version = app.id.empty() ? protocol_version : application_protocol_version;
    if (!valid_header(e.header, Kind::estimate, version)) return "protocol_mismatch";
    if (e.sequence != s.sequence || e.acquired_ns != s.acquired_ns) return "stale_or_mismatched_output";
    if (o.completed_ns < receipt_origin_ns || o.completed_ns - receipt_origin_ns > contract.deadline_ns)
        return "deadline_exceeded";
    if (app.native) {
        auto next = monitor ? *monitor : ApplicationMonitor{};
        if (!app.native->accept_output(s.payload.data(), e.payload.data(),
                                       previous ? previous->payload.data() : nullptr,
                                       app.native->monitor_size ? next.data() : nullptr))
            return "application_output_rejected";
        if (monitor) *monitor = next;
        return "ok";
    }
    if (app.scalar()) {
        const auto output = decode<ScalarOutput>(e.payload);
        if (!std::isfinite(output.value) || !std::isfinite(output.rate_per_s)) return "non_finite_output";
        if (output.value < app.minimum || output.value > app.maximum) return "value_out_of_range";
        if (std::abs(output.rate_per_s) > app.max_rate) return "rate_out_of_range";
        if (previous && !allows_switch(s, *previous, e, contract)) return "value_step_exceeded";
        return "ok";
    }
    if (!std::isfinite(e.position_m) || !std::isfinite(e.velocity_mps)) return "non_finite_output";
    if (std::abs(e.position_m) > contract.max_position_m) return "position_out_of_range";
    if (std::abs(e.velocity_mps) > contract.max_velocity_mps) return "velocity_out_of_range";
    if (previous && std::abs(e.position_m - previous->position_m) > contract.max_step_m)
        return "position_step_exceeded";
    return "ok";
}
void Supervisor::advance_shadow(const ServiceSample& sample, const ServiceEstimate& baseline,
                                const ServiceEstimate& candidate, const std::optional<ServiceEstimate>& previous,
                                std::uint64_t interval_ns, Decision& decision) {
    if (!rules_allow(sample, baseline, candidate, decision)) return;
    if (qualified_ < contract_.qualification_samples) {
        ++qualified_;
        return;
    }
    if (previous && !allows_switch(sample, *previous, candidate, contract_)) {
        phase_ = Phase::rejected;
        decision.event = "candidate_rejected"; decision.reason = "switch_discontinuity";
    } else if (!has_rollback_margin(sample, baseline, candidate, interval_ns, contract_)) {
        phase_ = Phase::rejected;
        decision.event = "candidate_rejected"; decision.reason = "rollback_margin_exceeded";
    } else if (contract_.observe_only) {
        if (!eligible_) {
            eligible_ = true;
            decision.event = "candidate_eligible"; decision.reason = "qualification_passed";
        }
    } else {
        phase_ = Phase::probation;
        decision.event = "candidate_promoted"; decision.reason = "qualification_passed";
    }
}
Decision Supervisor::step(const ServiceSample& s, const Observation& b, const Observation& c, bool candidate_pending,
                          DurableCommit commit, const char* persistence_reason) {
    Decision d;
    d.event = std::move(pending_event_); pending_event_.clear();
    d.reason = std::move(pending_reason_); pending_reason_.clear();
    auto finish = [&]() { d.phase = phase_; return d; };
    auto fail = [&](const std::string& why) {
        phase_ = Phase::failed; d.source = Source::none; d.output.reset();
        d.event = "output_stopped"; d.reason = why;
    };
    if (phase_ == Phase::failed) return finish();
    if (!accepts_input(s, contract_) ||
        s.sequence <= last_sequence_ || s.acquired_ns <= last_acquired_ns_) {
        fail("invalid_or_non_monotonic_input"); return finish();
    }
    const auto sample_interval_ns = last_acquired_ns_ ?
        std::max(contract_.period_ns, s.acquired_ns - last_acquired_ns_) : contract_.period_ns;
    if (candidate_pending) {
        last_sample_interval_ns_ = sample_interval_ns;
        if (contract_.observe_only) pending_previous_output_ = last_output_;
    }
    last_sequence_ = s.sequence;
    last_acquired_ns_ = s.acquired_ns;
    d.baseline_check = needs_baseline() ? check_observation(s, b, last_baseline_, contract_, s.acquired_ns, &baseline_residual_.application_monitor()) : "not_running";
    d.candidate_check = candidate_pending ? "pending" :
        needs_candidate() ? check_observation(s, c, last_candidate_, contract_, s.acquired_ns, &candidate_residual_.application_monitor()) : "not_running";
    if (d.baseline_check == "ok" && !baseline_residual_.accepts(s, b.estimate, sample_interval_ns, contract_))
        d.baseline_check = "measurement_residual_exceeded";
    if (d.candidate_check == "ok" && !candidate_residual_.accepts(s, c.estimate, sample_interval_ns, contract_))
        d.candidate_check = "measurement_residual_exceeded";
    const bool baseline_ok = d.baseline_check == "ok";
    const bool candidate_ok = d.candidate_check == "ok";
    if (baseline_ok) last_baseline_ = b.estimate;
    if (candidate_ok) last_candidate_ = c.estimate;

    if (cancel_requested_) {
        cancel_requested_ = false;
        phase_ = phase_ == Phase::probation || phase_ == Phase::finalizing ? Phase::rolled_back : Phase::rejected;
        d.event = "candidate_cancelled"; d.reason = "operator_cancelled";
    }

    if (phase_ == Phase::shadowing) {
        if (!baseline_ok) { fail("baseline_" + d.baseline_check); return finish(); }
        if (candidate_pending) {
            // Keep earlier qualification credit. A fresh candidate is required to advance or promote.
        } else if (!candidate_ok) {
            phase_ = Phase::rejected; d.event = "candidate_rejected"; d.reason = d.candidate_check;
        } else {
            advance_shadow(s, b.estimate, c.estimate, last_output_, sample_interval_ns, d);
        }
    }
    const bool finalizing = phase_ == Phase::finalizing;
    if (finalizing && commit == DurableCommit::indeterminate) {
        fail(persistence_reason ? persistence_reason : "durable_commit_indeterminate"); return finish();
    }
    if (finalizing && (commit == DurableCommit::authorized || commit == DurableCommit::confirmed) &&
        (!candidate_ok || !baseline_ok || !has_rollback_margin(s, b.estimate, c.estimate, sample_interval_ns, contract_))) {
        fail("durable_commit_live_check_failed"); return finish();
    }
    if (phase_ == Phase::probation || finalizing) {
        if (!candidate_ok) {
            if (!baseline_ok) { fail("no_valid_fallback"); return finish(); }
            phase_ = Phase::rolled_back; d.event = "candidate_rolled_back"; d.reason = d.candidate_check;
        } else if (!baseline_ok) {
            // Do not silently claim fallback protection after losing the standby.
            fail("standby_" + d.baseline_check); return finish();
        } else if (!has_rollback_margin(s, b.estimate, c.estimate, sample_interval_ns, contract_)) {
            phase_ = Phase::rolled_back; d.event = "candidate_rolled_back"; d.reason = "rollback_margin_exceeded";
        } else if (finalizing) {
            if (commit == DurableCommit::retryable_failure) {
                phase_ = Phase::rolled_back; d.event = "candidate_rolled_back";
                d.reason = persistence_reason ? persistence_reason : "durable_commit_write_failed";
            } else if (commit == DurableCommit::confirmed) {
                phase_ = Phase::committed; d.event = "candidate_committed"; d.reason = "durable_commit_confirmed";
            }
        } else if (++probation_ >= contract_.probation_samples) {
            if (durable_) {
                phase_ = Phase::finalizing; d.event = "candidate_finalizing"; d.reason = "probation_passed";
            } else {
                phase_ = Phase::committed; d.event = "candidate_committed"; d.reason = "probation_passed";
            }
        }
    }
    if (phase_ == Phase::committed) {
        if (!candidate_ok) { fail("candidate_" + d.candidate_check); return finish(); }
        d.source = Source::candidate; d.output = c.estimate;
    } else if (phase_ == Phase::probation || phase_ == Phase::finalizing) {
        d.source = Source::candidate; d.output = c.estimate;
    } else {
        if (!baseline_ok) { fail("baseline_" + d.baseline_check); return finish(); }
        d.source = Source::baseline; d.output = b.estimate;
    }
    // Check continuity across promotion AND rollback, not just within each worker.
    if (last_output_ && (!contract_.application.native || d.source != last_source_) &&
        !allows_switch(s, *last_output_, *d.output, contract_)) {
        fail("output_discontinuity"); return finish();
    }
    last_output_ = d.output;
    last_source_ = d.source;
    return finish();
}
bool Supervisor::finish_pending_candidate(const ServiceSample& s, const Observation& c, Decision& d) {
    if (phase_ != Phase::shadowing) {
        d.candidate_check = "drained_without_validation";
        return false;
    }
    d.candidate_check = check_observation(s, c, last_candidate_, contract_, s.acquired_ns, &candidate_residual_.application_monitor());
    if (d.candidate_check == "ok" && !candidate_residual_.accepts(s, c.estimate, last_sample_interval_ns_, contract_))
        d.candidate_check = "measurement_residual_exceeded";
    if (d.candidate_check == "ok") {
        last_candidate_ = c.estimate;
        if (contract_.observe_only && d.output) {
            advance_shadow(s, *d.output, c.estimate, pending_previous_output_, last_sample_interval_ns_, d);
            d.phase = phase_;
        } else if (!contract_.application.id.empty() && d.output &&
                   rules_allow(s, *d.output, c.estimate, d) && qualified_ < contract_.qualification_samples) {
            ++qualified_;
        }
        d.phase = phase_;
    } else {
        phase_ = Phase::rejected;
        d.phase = phase_;
        d.event = "candidate_rejected";
        d.reason = d.candidate_check;
    }
    return true;
}
} // namespace shadow
