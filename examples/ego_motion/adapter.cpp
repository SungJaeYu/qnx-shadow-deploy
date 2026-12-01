#include "motion.hpp"
#include "motion_field_rules.hpp"
#include "shadow/application.h"
#include <cmath>

namespace {
bool channel(double value, bool present, double limit) {
    return present ? std::isfinite(value) && std::abs(value) <= limit : value == 0;
}
int valid(const std::uint8_t* bytes) {
    const auto s = motion::decode(bytes);
    return s.valid >= 1 && s.valid <= 3 && s.rate_age_us <= 30000 &&
        ((s.valid & motion::rate_valid) || s.rate_age_us == 0) && channel(s.speed, s.valid & motion::speed_valid, motion::max_speed_mps)
        && channel(s.rate, s.valid & motion::rate_valid, 4.0);
}
bool within_limits(const motion::Sample& a, const motion::Sample& b, unsigned channels) {
    return (!(channels & motion::speed_valid) || std::abs(a.speed - b.speed) <= motion::speed_residual_limit) &&
           (!(channels & motion::rate_valid) || std::abs(a.rate - b.rate) <= motion::rate_residual_limit);
}
int comparable(const std::uint8_t* reference, const std::uint8_t* proposed) {
    const auto a = motion::decode(reference), b = motion::decode(proposed);
    return valid(proposed) && a.valid == b.valid && within_limits(a, b, a.valid);
}
int accept(const std::uint8_t* input, const std::uint8_t* output, const std::uint8_t*, std::uint8_t*) {
    return comparable(input, output) && motion::decode(input).rate_age_us == motion::decode(output).rate_age_us;
}
int handoff(const std::uint8_t* input, const std::uint8_t* previous, const std::uint8_t* proposed) {
    if (!comparable(input, proposed)) return false;
    const auto prior = motion::decode(previous), next = motion::decode(proposed);
    return within_limits(prior, next, prior.valid & next.valid);
}
int fallback(const std::uint8_t*, const std::uint8_t* active, const std::uint8_t* standby) {
    return comparable(active, standby);
}
}
extern "C" const char* shadow_application_field_rules_json() {
    return motion::field_rules_json;
}
extern "C" const shadow_application_v1* shadow_linked_application() {
    static const shadow_application_v1 adapter = {
        SHADOW_APPLICATION_ABI, sizeof(shadow_application_v1), motion::contract,
        motion::size, motion::size, 0, valid, accept, handoff, fallback
    };
    return &adapter;
}
