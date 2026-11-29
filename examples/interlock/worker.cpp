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
    if (argc != 2 && argc != 3 && argc != 5) return 2;
    if (std::strcmp(argv[1], INTERLOCK_CONTRACT)) return 2;
    if (argc == 5 && (std::strcmp(argv[3], "  recipe=qa  ") || argv[4][0])) return 2;
    unsigned long fault_after = 0;
    if (argc >= 3) {
        char* end = nullptr;
        fault_after = std::strtoul(argv[2], &end, 10);
        if (end == argv[2] || *end || !fault_after || fault_after > 1000000) return 2;
    }
    return shadow_application_worker(INTERLOCK_CONTRACT, INTERLOCK_INPUT_SIZE, INTERLOCK_OUTPUT_SIZE,
                                     update, &fault_after);
}
