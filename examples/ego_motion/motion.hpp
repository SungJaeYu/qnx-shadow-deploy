#pragma once
#include <cstdint>
#include <cstring>
#include <limits>

namespace motion {
constexpr char contract[] = "ego-motion-v1";
constexpr unsigned size = 21;
constexpr unsigned speed_valid = 1;
constexpr unsigned rate_valid = 2;
constexpr double max_speed_mps = 100.0;
struct Sample { double speed, rate; unsigned valid; std::uint32_t rate_age_us; };

// Little-endian IEEE 754 binary64 channels followed by a presence byte and little-endian gyro age (microseconds).
static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559);
inline double decode_channel(const std::uint8_t* bytes) {
    std::uint64_t bits = 0;
    for (unsigned i = 0; i < 8; ++i) bits |= std::uint64_t(bytes[i]) << (8 * i);
    double value;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}
inline void encode_channel(std::uint8_t* bytes, double value) {
    std::uint64_t bits;
    std::memcpy(&bits, &value, sizeof(bits));
    for (unsigned i = 0; i < 8; ++i) bytes[i] = static_cast<std::uint8_t>(bits >> (8 * i));
}
inline Sample decode(const std::uint8_t* bytes) {
    std::uint32_t age = 0;
    for (unsigned i = 0; i < 4; ++i) age |= std::uint32_t(bytes[17 + i]) << (8 * i);
    return {decode_channel(bytes), decode_channel(bytes + 8), bytes[16], age};
}
inline void encode(std::uint8_t* bytes, Sample value) {
    encode_channel(bytes, value.speed);
    encode_channel(bytes + 8, value.rate);
    bytes[16] = static_cast<std::uint8_t>(value.valid);
    for (unsigned i = 0; i < 4; ++i) bytes[17 + i] = static_cast<std::uint8_t>(value.rate_age_us >> (8 * i));
}
} // namespace motion
