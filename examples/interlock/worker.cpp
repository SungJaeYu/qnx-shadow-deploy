#include "shadow/application.h"
#include "interlock.h"
#include <cstdlib>
#include <cstring>

namespace {
int update(void* context, uint64_t sequence, uint64_t, const uint8_t* input, uint8_t* output) {
    const auto fault_after = *static_cast<const unsigned long*>(context);
    output[0] = fault_after && sequence >= fault_after ? 0xff : interlock_expected(input);
    return 1;
}
}

int main(int argc, char** argv) {
    if (argc != 4 || std::strcmp(argv[3], INTERLOCK_CONTRACT)) return 2;
    auto fault_after = std::strtoul(argv[2], nullptr, 10);
    return shadow_application_worker(INTERLOCK_CONTRACT, INTERLOCK_INPUT_SIZE, INTERLOCK_OUTPUT_SIZE,
                                     update, &fault_after);
}
