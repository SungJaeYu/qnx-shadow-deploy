#include "shadow/config.hpp"
#include "shadow/staging.hpp"
#include <charconv>
#include <cmath>
#include <fstream>
#include <locale>
#include <map>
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

double finite_number(const std::string& value) {
    std::istringstream input(value);
    input.imbue(std::locale::classic());
    double number = 0;
    if (!(input >> std::noskipws >> number) || !input.eof() || !std::isfinite(number))
        throw std::invalid_argument("expected a finite number");
    return number;
}

std::string identifier(const std::string& value) {
    if (!valid_artifact_label(value)) throw std::invalid_argument("expected a bounded identifier");
    return value;
}

NumericField numeric_field(const std::string& type, const std::string& offset) {
    NumericField field;
    if (type == "f64le") field.type = FieldType::f64;
    else if (type == "f32le") field.type = FieldType::f32;
    else if (type == "u16le") field.type = FieldType::u16;
    else if (type == "u8") field.type = FieldType::u8;
    else throw std::invalid_argument("unknown numeric encoding");
    field.offset = offset == "0" ? 0 : positive_integer(offset, SHADOW_APPLICATION_PAYLOAD_CAPACITY - 1);
    return field;
}

ReleaseRule release_rule(const std::string& name, const std::string& value) {
    ReleaseRule rule;
    rule.name = identifier(name);
    std::istringstream args(value);
    std::string actual, offset, source, reference, ref_offset, above, window, count, action, extra;
    if (!(args >> actual >> offset >> source >> reference >> ref_offset >> above >> window >> count >> action >> rule.unit)
        || args >> extra)
        throw std::invalid_argument("malformed compiled validation rule");
    rule.unit = identifier(rule.unit);
    rule.actual = numeric_field(actual, offset);
    rule.reference = numeric_field(reference, ref_offset);
    if (source != "input" && source != "baseline") throw std::invalid_argument("unknown reference source");
    rule.reference_is_input = source == "input";
    rule.limit = finite_number(above);
    if (rule.limit < 0) throw std::invalid_argument("negative error limit");
    rule.window = positive_integer(window, 64);
    rule.violations = positive_integer(count, rule.window);
    if (action == "hold_promotion") rule.action = RuleAction::hold_promotion;
    else if (action == "record_only") rule.action = RuleAction::record_only;
    else if (action != "reject_candidate") throw std::invalid_argument("unknown action");
    return rule;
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
    std::string application_format;
    std::map<std::string, std::string> worker_fields;
    unsigned worker_argc = 0;
    auto& app = contract.application;
    std::string line;
    unsigned line_number = 0;
    char config_bytes[8193];
    input.read(config_bytes, sizeof(config_bytes));
    if (input.bad()) throw std::invalid_argument("cannot read config: " + path);
    if (input.gcount() == sizeof(config_bytes))
        throw std::invalid_argument("config exceeds 8192 bytes: " + path);
    std::istringstream lines(std::string(config_bytes, static_cast<std::size_t>(input.gcount())));
    while (std::getline(lines, line)) {
        ++line_number;
        if (!line.empty() && line.back() == '\r') line.pop_back();
        const auto whole = trim(line);
        if (whole.empty() || whole.front() == '#') continue;
        const auto location = path + ":" + std::to_string(line_number) + ": ";
        const auto separator = line.find('=');
        if (separator == std::string::npos) throw std::invalid_argument(location + "expected key=value");
        const auto key = trim(line.substr(0, separator));
        const bool worker_arg = key.rfind("worker_arg_", 0) == 0;
        if (!worker_arg && line.find('=', separator + 1) != std::string::npos)
            throw std::invalid_argument(location + "expected key=value");
        const auto value = worker_arg ? line.substr(separator + 1) : trim(line.substr(separator + 1));
        if (!seen.insert(key).second) throw std::invalid_argument(location + "duplicate key " + key);
        try {
            if (key.rfind("validation.", 0) == 0) {
                if (contract.release_rules.size() >= max_release_rules) throw std::invalid_argument("maximum 16 validation rules");
                contract.release_rules.push_back(release_rule(key.substr(11), value));
            } else if (key == "period_ms") contract.period_ns = positive_integer(value, 1000) * 1000000ULL;
            else if (key == "deadline_ms") contract.deadline_ns = positive_integer(value, 999) * 1000000ULL;
            else if (key == "observation_input_wait_ms") config.observation_input_wait_ms = positive_integer(value, 1000);
            else if (key == "qualification_samples") contract.qualification_samples = positive_integer(value, 1000000);
            else if (key == "probation_samples") contract.probation_samples = positive_integer(value, 1000000);
            else if (key == "residual_allowance_m") contract.residual_allowance_m = allowance_m(value);
            else if (key == "residual_excess_samples") contract.residual_excess_samples = positive_integer(value, 1000000);
            else if (key == "residual_demo_lag") contract.residual_demo_lag = boolean(value);
            else if (key == "worker_argc")
                worker_argc = value == "0" ? 0 : positive_integer(value, max_worker_arguments);
            else if (worker_arg) {
                if (!valid_worker_argument(value))
                    throw std::invalid_argument("expected one bounded printable ASCII argument");
                worker_fields.emplace(key, value);
            } else if (key == "application") application_format = value;
            else if (key == "contract_id") app.id = identifier(value);
            else if (key == "quantity") app.quantity = identifier(value);
            else if (key == "unit") app.unit = identifier(value);
            else if (key == "minimum_value") app.minimum = finite_number(value);
            else if (key == "maximum_value") app.maximum = finite_number(value);
            else if (key == "maximum_rate_per_s") app.max_rate = finite_number(value);
            else if (key == "maximum_step") app.max_step = finite_number(value);
            else if (key == "rollback_slew_per_s") app.rollback_slew = finite_number(value);
            else if (key == "residual_allowance") app.residual = finite_number(value);
            else if (key == "deployment") {
                if (value == "single") config.deployment = DeploymentMode::single;
                else if (value == "continuous") config.deployment = DeploymentMode::continuous;
                else if (value == "durable") config.deployment = DeploymentMode::durable;
                else if (value == "observe") config.deployment = DeploymentMode::observe;
                else throw std::invalid_argument("expected single, continuous, durable, or observe");
            } else if (key == "state_directory") {
                if (value.empty() || value.front() != '/' || value.back() == '/' || value.find('\0') != std::string::npos)
                    throw std::invalid_argument("expected an absolute directory path");
                config.state_directory = value;
            } else throw std::invalid_argument("unknown key");
        } catch (const std::invalid_argument& error) {
            throw std::invalid_argument(location + key + ": " + error.what());
        }
    }
    const bool has_application = seen.count("application") != 0;
    if (has_application && (app.id.empty() || app.id.size() > SHADOW_APPLICATION_ID_CAPACITY ||
                            seen.count("residual_allowance_m") ||
                            seen.count("residual_demo_lag")))
        throw std::invalid_argument("application requires contract_id and excludes range settings");
    const std::string scalar_keys[]{"quantity", "unit", "minimum_value", "maximum_value", "maximum_rate_per_s",
        "maximum_step", "rollback_slew_per_s", "residual_allowance"};
    for (const auto& key : scalar_keys)
        if (static_cast<bool>(seen.count(key)) != (application_format == "scalar-v1"))
            throw std::invalid_argument("scalar-v1 requires all scalar settings, including " + key);
    if (application_format == "scalar-v1") {
        if (!seen.count("residual_excess_samples") || app.minimum >= app.maximum || app.max_rate <= 0 ||
            app.max_step <= 0 || app.rollback_slew < 0 || app.residual < 0)
            throw std::invalid_argument("invalid scalar limits or missing residual_excess_samples");
    } else if (application_format == "native-v1") {
#ifdef SHADOW_NATIVE_APPLICATION
        app.native = shadow_linked_application();
        const auto* native = app.native;
        if (!native || native->abi != SHADOW_APPLICATION_ABI || native->descriptor_size != sizeof(*native) ||
            !native->contract_id || app.id != native->contract_id ||
            !native->input_size || native->input_size > SHADOW_APPLICATION_PAYLOAD_CAPACITY ||
            !native->output_size || native->output_size > SHADOW_APPLICATION_PAYLOAD_CAPACITY ||
            native->monitor_size > SHADOW_APPLICATION_MONITOR_CAPACITY ||
            !native->accept_input || !native->accept_output || !native->allow_switch || !native->allow_fallback)
            throw std::invalid_argument("linked native application does not match the configured contract");
#else
        throw std::invalid_argument("native-v1 requires a broker with a linked application");
#endif
        if (seen.count("residual_excess_samples"))
            throw std::invalid_argument("native-v1 does not use scalar residual settings");
    } else if (has_application || !app.id.empty()) {
        throw std::invalid_argument("expected application=scalar-v1 or application=native-v1");
    }
    for (const auto& rule : contract.release_rules) {
        const auto reference_size = rule.reference_is_input ? app.input_size() : app.output_size();
        if (!has_application || rule.actual.offset + rule.actual.width() > app.output_size() ||
            rule.reference.offset + rule.reference.width() > reference_size)
            throw std::invalid_argument("validation rule outside application payload: " + rule.name);
    }
    if ((!has_application && (seen.count("worker_argc") || !worker_fields.empty())) ||
        worker_fields.size() != worker_argc)
        throw std::invalid_argument("invalid application worker argument count");
    for (unsigned i = 0; i < worker_argc; ++i) {
        const auto entry = worker_fields.find("worker_arg_" + std::to_string(i));
        if (entry == worker_fields.end()) throw std::invalid_argument("missing application worker argument");
        config.worker_arguments.push_back(entry->second);
    }
    if ((config.deployment == DeploymentMode::durable) != !config.state_directory.empty())
        throw std::invalid_argument("state_directory is required only for durable deployment");
    contract.observe_only = config.deployment == DeploymentMode::observe;
    if (config.observation_input_wait_ms && (!contract.observe_only || !has_application))
        throw std::invalid_argument("observation_input_wait_ms requires deployment=observe and an application contract");
    return config;
}
} // namespace shadow
