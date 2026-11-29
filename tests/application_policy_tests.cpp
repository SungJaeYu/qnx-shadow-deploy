#include "shadow/policy.hpp"
#include <cerrno>
#include <csignal>
#include <iostream>
#include <sys/wait.h>
#include <unistd.h>

namespace {
int accept(const std::uint8_t*, const std::uint8_t* output, const std::uint8_t* previous,
           std::uint8_t* monitor) {
    const auto count = monitor[0]++;
    if (!previous) return count == 0 && output[0] == 1;
    return count == *previous && output[0] == count + 1;
}

bool monitor_history() {
    shadow_application_v1 adapter{};
    adapter.monitor_size = 1;
    adapter.accept_output = accept;
    shadow::Contract contract;
    contract.application.id = "stateful-test-v1";
    contract.application.native = &adapter;
    shadow::ApplicationMonitor incumbent{}, replay{};
    shadow::ServiceSample sample{};
    shadow::Observation observation{};
    observation.status = shadow::TransportStatus::ok;
    sample.header.version = observation.estimate.header.version = shadow::application_protocol_version;
    std::optional<shadow::ServiceEstimate> previous;
    const auto submit = [&](std::uint8_t output, shadow::ApplicationMonitor& role) {
        const auto sequence = ++sample.sequence;
        const auto acquired = sample.acquired_ns = sequence * contract.period_ns;
        observation.estimate.sequence = sequence;
        observation.estimate.acquired_ns = acquired;
        observation.completed_ns = acquired;
        observation.estimate.payload[0] = output;
        return shadow::check_observation(sample, observation, previous, contract, acquired, &role);
    };
    if (submit(1, incumbent) != "ok" || submit(1, replay) != "ok") return false;
    previous = observation.estimate;
    if (submit(99, replay) != "application_output_rejected" || replay[0] != 1 ||
        submit(2, replay) != "ok" || incumbent[0] != 1 || replay[0] != 2) return false;
    return submit(2, incumbent) == "ok";
}

bool broken_pipe() {
    int fds[2];
    if (pipe(fds) == -1) return false;
    close(fds[0]);
    const auto child = fork();
    if (child == 0) {
        using Handler = void (*)(int);
        const Handler prior = std::signal(SIGPIPE, SIG_IGN);
        const std::uint8_t payload = 1;
        const int result = shadow_application_write(fds[1], "stateful-test-v1", 1, 1, &payload, 1);
        const int write_error = errno;
        // Inspect the installed handler after the failed write.
        const Handler disposition = std::signal(SIGPIPE, prior);
        _exit(result == -1 && write_error == EPIPE && disposition == SIG_IGN ? 0 : 1);
    }
    close(fds[1]);
    int status = 0;
    return child > 0 && waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0;
}
} // namespace

int main() {
    if (!monitor_history() || !broken_pipe()) {
        std::cerr << "Application monitor history or broken pipe test failed\n";
        return 1;
    }
    return 0;
}
