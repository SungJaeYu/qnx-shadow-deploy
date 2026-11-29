#pragma once
#include "shadow/application.h"
#include <array>
#include <cstddef>
#include <cstdint>
#include <type_traits>
#include <string>
#include <limits>

namespace shadow {
constexpr std::uint32_t magic = 0x53484457;
constexpr std::uint16_t protocol_version = 2;
enum class Kind : std::uint16_t { hello = 1, sample = 2, estimate = 3 };
struct Header {
    std::uint32_t signature = magic;
    std::uint16_t version = protocol_version;
    Kind kind = Kind::sample;
};
struct Sample {
    Header header{};
    std::uint64_t sequence = 0;
    std::uint64_t acquired_ns = 0;
    double position_m = 0;
};
struct Estimate {
    Header header{magic, protocol_version, Kind::estimate};
    std::uint64_t sequence = 0;
    std::uint64_t acquired_ns = 0;
    double position_m = 0;
    double velocity_mps = 0;
};
inline constexpr std::array<unsigned char, 8> estimate_reply_footer{
    0xa9, 0x47, 0x1f, 0xc3, 0xe6, 0x85, 0x2d, 0x72
};
struct EstimateReply {
    Estimate estimate;
    // Default receive storage must differ from the expected footer in every byte.
    std::array<unsigned char, 8> footer{};
};
inline constexpr long estimate_reply_status = sizeof(EstimateReply);
inline constexpr std::array<unsigned char, 8> cleared_reply_guard{};
struct NativeEstimateReply {
    EstimateReply reply;
    std::array<unsigned char, 8> guard{};
};
struct Hello {
    Header header{magic, protocol_version, Kind::hello};
    std::int32_t channel = -1;
    std::uint32_t reserved = 0;
};
inline bool valid_header(const Header& h, Kind kind, std::uint16_t version = protocol_version) {
    return h.signature == magic && h.version == version && h.kind == kind;
}
inline bool valid_estimate_reply(const EstimateReply& reply) {
    return valid_header(reply.estimate.header, Kind::estimate) && reply.footer == estimate_reply_footer;
}
inline bool valid_native_estimate_reply(const NativeEstimateReply& receive, long status) {
    return status == estimate_reply_status && receive.guard == cleared_reply_guard &&
           valid_estimate_reply(receive.reply);
}
static_assert(offsetof(EstimateReply, footer) == 40 && sizeof(EstimateReply) == 48);
static_assert(offsetof(NativeEstimateReply, guard) == 48 && sizeof(NativeEstimateReply) == 56);
static_assert(std::is_trivially_copyable<NativeEstimateReply>::value);
static_assert(sizeof(Header) == 8 && sizeof(Sample) == 32);
static_assert(sizeof(Estimate) == 40 && sizeof(Hello) == 16);
static_assert(std::is_trivially_copyable<Sample>::value);
static_assert(std::is_trivially_copyable<Estimate>::value);
inline constexpr std::uint16_t application_protocol_version = 3;
using Payload = std::array<std::uint8_t, SHADOW_APPLICATION_PAYLOAD_CAPACITY>;
struct ApplicationSample {
    Header header{magic, application_protocol_version, Kind::sample};
    std::uint64_t sequence = 0, acquired_ns = 0;
    std::uint32_t size = 0, reserved = 0;
    Payload payload{};
};
struct ApplicationReply {
    ApplicationSample output;
    std::array<unsigned char, 8> footer{};
};
struct NativeApplicationReply {
    ApplicationReply reply;
    std::array<unsigned char, 8> guard{};
};
struct ApplicationPeer {
    std::string id;
    std::uint32_t input_size = 0, output_size = 0;
};
struct ApplicationHello {
    std::array<char, SHADOW_APPLICATION_ID_CAPACITY + 1> id{};
    std::array<std::uint8_t, 3> reserved{};
    std::uint32_t input_size = 0, output_size = 0;
};
static_assert(sizeof(ApplicationSample) == 96 && offsetof(ApplicationSample, payload) == 32);
static_assert(sizeof(ApplicationReply) == 104 && sizeof(NativeApplicationReply) == 112);
static_assert(sizeof(ApplicationHello) == 60);
struct ApplicationInputRecord {
    ApplicationHello application{};
    std::uint32_t reserved = 0;
    ApplicationSample message{};
};
static_assert(offsetof(ApplicationInputRecord, message) == 64 && sizeof(ApplicationInputRecord) == 160);

struct ServiceSample : Sample {
    ServiceSample() = default;
    ServiceSample(const Sample& sample) : Sample(sample) {}
    Payload payload{};
};
struct ServiceEstimate : Estimate {
    ServiceEstimate() = default;
    ServiceEstimate(const Estimate& estimate) : Estimate(estimate) {}
    Payload payload{};
};
struct ScalarOutput { double value, rate_per_s; };
static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559 && sizeof(ScalarOutput) == 16);
// Local IPC only: both peers use the same architecture, ABI and protocol version.
enum class TransportStatus { ok, timeout, disconnected, protocol_error, unavailable };
struct Observation {
    TransportStatus status = TransportStatus::unavailable;
    ServiceEstimate estimate{};
    std::uint64_t completed_ns = 0;
};
} // namespace shadow
