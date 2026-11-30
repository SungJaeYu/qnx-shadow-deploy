#pragma once
#include "shadow/live_range.hpp"
#include "shadow/policy.hpp"

namespace shadow {
class LiveApplicationInput {
public:
    LiveApplicationInput(int fd, const Contract& contract);
    const char* receive(std::uint64_t sequence, std::uint64_t wait_deadline_ns,
                        std::uint64_t ipc_budget_ns, ServiceSample& sample,
                        std::uint64_t* frame_completed_ns = nullptr, std::uint64_t* admission_ns = nullptr);
private:
    const Contract& contract_;
    LiveRangeInput pipe_;
    std::uint64_t last_acquired_ns_ = 0;
};
} // namespace shadow
