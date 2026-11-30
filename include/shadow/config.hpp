#pragma once
#include "shadow/policy.hpp"
#include "shadow/worker_arguments.hpp"

namespace shadow {
enum class DeploymentMode { single, continuous, durable, observe };
struct ServiceConfig {
    Contract contract;
    DeploymentMode deployment = DeploymentMode::single;
    std::string state_directory;
    WorkerArguments worker_arguments;
    unsigned observation_input_wait_ms = 0;
};
ServiceConfig read_service_config(const std::string& path);
} // namespace shadow
