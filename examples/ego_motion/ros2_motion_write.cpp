#include "motion.hpp"
#include "shadow/application.h"

// Keep the Python example on the same packet format and native ABI as the workers.
extern "C" int shadow_write_odometry(int fd, std::uint64_t sequence, std::uint64_t received_ns,
                                      double forward_mps, double up_rate_radps) {
    std::uint8_t payload[motion::size];
    motion::encode(payload, {forward_mps, up_rate_radps, motion::speed_valid | motion::rate_valid, 0});
    return shadow_application_write(fd, motion::contract, sequence, received_ns, payload, sizeof(payload));
}
