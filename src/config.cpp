#include "shadow/config.hpp"
#include <charconv>
#include <cmath>
#include <fstream>
#include <locale>
#include <set>
#include <sstream>
#include <stdexcept>

namespace shadow {
namespace {
std::string trim(const std::string& text) {
    const auto first = text.find_first_not_of(" \t\r");
    if (first == std::string::npos) return {};
    return text.substr(first, text.find_last_not_of(" \t\r") - first + 1);
}

unsigned positive_integer(const std::string& value, unsigned limit) {
    unsigned number = 0;
    const auto* end = value.data() + value.size();
    const auto parsed = std::from_chars(value.data(), end, number);
    if (parsed.ec != std::errc{} || parsed.ptr != end || !number || number > limit)
        throw std::invalid_argument("expected an integer in [1, " + std::to_string(limit) + "]");
    return number;
}

double allowance_m(const std::string& value) {
    std::istringstream input(value);
    input.imbue(std::locale::classic());
    double meters = 0;
    if (!(input >> std::noskipws >> meters) || !input.eof() ||
        !std::isfinite(meters) || meters < 0 || meters > 1000)
        throw std::invalid_argument("expected a finite number in [0, 1000] metres");
    return meters;
}

bool boolean(const std::string& value) {
    if (value == "true") return true;
    if (value == "false") return false;
    throw std::invalid_argument("expected true or false");
}
} // namespace

ServiceConfig read_service_config(const std::string& path) {
    std::ifstream input(path);
    if (!input) throw std::invalid_argument("cannot open config: " + path);

    ServiceConfig config;
    auto& contract = config.contract;
    std::set<std::string> seen;
    std::string line;
    unsigned line_number = 0;
    while (std::getline(input, line)) {
        ++line_number;
        line = trim(line);
        if (line.empty() || line.front() == '#') continue;
        const auto location = path + ":" + std::to_string(line_number) + ": ";
        const auto separator = line.find('=');
        if (separator == std::string::npos || line.find('=', separator + 1) != std::string::npos)
            throw std::invalid_argument(location + "expected key=value");
        const auto key = trim(line.substr(0, separator));
        const auto value = trim(line.substr(separator + 1));
        if (!seen.insert(key).second) throw std::invalid_argument(location + "duplicate key " + key);
        try {
            if (key == "period_ms") contract.period_ns = positive_integer(value, 1000) * 1000000ULL;
            else if (key == "deadline_ms") contract.deadline_ns = positive_integer(value, 999) * 1000000ULL;
            else if (key == "qualification_samples") contract.qualification_samples = positive_integer(value, 1000000);
            else if (key == "probation_samples") contract.probation_samples = positive_integer(value, 1000000);
            else if (key == "residual_allowance_m") contract.residual_allowance_m = allowance_m(value);
            else if (key == "residual_excess_samples") contract.residual_excess_samples = positive_integer(value, 1000000);
            else if (key == "residual_demo_lag") contract.residual_demo_lag = boolean(value);
            else if (key == "deployment") {
                if (value == "single") config.deployment = DeploymentMode::single;
                else if (value == "continuous") config.deployment = DeploymentMode::continuous;
                else if (value == "durable") config.deployment = DeploymentMode::durable;
                else throw std::invalid_argument("expected single, continuous, or durable");
            } else if (key == "state_directory") {
                if (value.empty() || value.front() != '/' || value.back() == '/' || value.find('\0') != std::string::npos)
                    throw std::invalid_argument("expected an absolute directory path");
                config.state_directory = value;
            } else throw std::invalid_argument("unknown key");
        } catch (const std::invalid_argument& error) {
            throw std::invalid_argument(location + key + ": " + error.what());
        }
    }
    if (input.bad() || !input.eof()) throw std::invalid_argument("cannot read config: " + path);
    if ((config.deployment == DeploymentMode::durable) != !config.state_directory.empty())
        throw std::invalid_argument("state_directory is required only for durable deployment");
    return config;
}
} // namespace shadow
