#include "shadow/live_application.hpp"
#include "shadow/io.hpp"
#include <algorithm>
#include <charconv>
#include <cstring>
#include <locale>
#include <sstream>

namespace shadow {
namespace {
bool parse_unsigned(const std::string& token, std::uint64_t& value) {
    const auto end = token.data() + token.size();
    const auto result = std::from_chars(token.data(), end, value);
    return result.ec == std::errc{} && result.ptr == end;
}
} // namespace
LiveApplicationInput::LiveApplicationInput(int fd, const Contract& contract)
    : contract_(contract), pipe_(fd, "--application-fd") {}

const char* LiveApplicationInput::receive(std::uint64_t sequence, std::uint64_t wait_deadline_ns,
                                         std::uint64_t ipc_budget_ns, ServiceSample& sample,
                                         std::uint64_t* frame_completed_ns, std::uint64_t* admission_ns) {
    const auto& app = contract_.application;
    sample.header.version = application_protocol_version;
    if (app.native) {
        ApplicationInputRecord record{};
        const auto result = read_until(pipe_.fd(), &record, sizeof(record), wait_deadline_ns, frame_completed_ns);
        if (result != IoResult::ok) return result == IoResult::timeout ?
            "application_input_timeout" : "application_input_disconnected";
        ApplicationHello expected{};
        std::copy(app.id.begin(), app.id.end(), expected.id.begin());
        if (record.application.id != expected.id || record.application.reserved != expected.reserved ||
            record.application.input_size || record.application.output_size || record.reserved ||
            !valid_header(record.message.header, Kind::sample, application_protocol_version) ||
            record.message.size != app.input_size() || record.message.reserved)
            return "application_input_contract_mismatch";
        sample.sequence = record.message.sequence;
        sample.acquired_ns = record.message.acquired_ns;
        sample.payload = record.message.payload;
    } else {
        std::string line;
        for (;;) {
            char byte = 0;
            std::uint64_t byte_completed_ns = 0;
            const auto result = read_until(pipe_.fd(), &byte, 1, wait_deadline_ns,
                                           frame_completed_ns ? &byte_completed_ns : nullptr);
            if (frame_completed_ns && byte == '\n') *frame_completed_ns = byte_completed_ns;
            if (result != IoResult::ok) return result == IoResult::timeout ?
                "application_input_timeout" : "application_input_disconnected";
            if (byte == '\n') break;
            if (line.size() >= 160) return "application_input_oversize";
            line.push_back(byte);
        }
        std::istringstream fields(line);
        fields.imbue(std::locale::classic());
        std::string format, id, sequence_text, time_text, number_text;
        if (!(fields >> format >> id) || format != "scalar" || id != app.id)
            return "application_input_contract_mismatch";
        if (!(fields >> sequence_text >> time_text >> number_text) || !(fields >> std::ws).eof() ||
            !parse_unsigned(sequence_text, sample.sequence) || !parse_unsigned(time_text, sample.acquired_ns))
            return "application_input_invalid_record";
        std::istringstream number(number_text);
        number.imbue(std::locale::classic());
        double value = 0;
        if (!(number >> std::noskipws >> value) || !number.eof()) return "application_input_invalid_record";
        std::memcpy(sample.payload.data(), &value, sizeof(value));
    }
    if (sample.sequence != sequence) return "application_input_sequence";
    if (sample.acquired_ns <= last_acquired_ns_) return "application_input_timestamp_order";
    const auto now = monotonic_ns();
    if (admission_ns) *admission_ns = now;
    if (sample.acquired_ns > now) return "application_input_future";
    if (now - sample.acquired_ns >= ipc_budget_ns) return "application_input_stale";
    if (!accepts_input(sample, contract_)) return "application_input_rejected";
    last_acquired_ns_ = sample.acquired_ns;
    return nullptr;
}
} // namespace shadow
