#pragma once
#include "shadow/policy.hpp"

namespace shadow {
enum class DeploymentMode { single, continuous, durable };
struct ServiceConfig {
    Contract contract;
    DeploymentMode deployment = DeploymentMode::single;
    std::string state_directory;
};
ServiceConfig read_service_config(const std::string& path);
} // namespace shadow
