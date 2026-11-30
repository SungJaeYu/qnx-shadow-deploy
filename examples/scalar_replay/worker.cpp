#include "shadow/application.h"
#include <cstring>

namespace {
constexpr char contract_id[] = "coolant-pressure-v1";
constexpr double alpha = PRESSURE_ALPHA;

struct Filter {
    double pressure_kpa = 0;
    uint64_t previous_ns = 0;

    double update(double measurement_kpa) {
        pressure_kpa = previous_ns ? pressure_kpa + alpha * (measurement_kpa - pressure_kpa) : measurement_kpa;
        return pressure_kpa;
    }
};

int update(void* context, uint64_t, uint64_t acquired_ns, const uint8_t* input, uint8_t* output) {
    auto& filter = *static_cast<Filter*>(context);
    if (acquired_ns <= filter.previous_ns) return 0;

    double measurement_kpa;
    std::memcpy(&measurement_kpa, input, sizeof(measurement_kpa));
    const double previous_kpa = filter.pressure_kpa;
    const double pressure_kpa = filter.update(measurement_kpa);
    const double rate_kpa_per_s = filter.previous_ns
        ? (pressure_kpa - previous_kpa) / ((acquired_ns - filter.previous_ns) / 1e9) : 0;
    filter.previous_ns = acquired_ns;

    const double estimate[]{pressure_kpa, rate_kpa_per_s};
    std::memcpy(output, estimate, sizeof(estimate));
    return 1;
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2 || std::strcmp(argv[1], contract_id) != 0) return 2;
    Filter filter;
    return shadow_application_worker(contract_id, sizeof(double), 2 * sizeof(double), update, &filter);
}
