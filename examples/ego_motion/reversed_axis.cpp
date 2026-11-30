// Deliberate regression for the recorded-drive comparison, built only when selected explicitly.
#include "motion.hpp"
#include "shadow/application.h"
#include <cstring>

namespace {
int update(void*, std::uint64_t seq, std::uint64_t, const std::uint8_t* input, std::uint8_t* output) {
    auto sample = motion::decode(input);
    if (seq >= 20) sample.rate = -sample.rate;
    motion::encode(output, sample);
    return 1;
}
}
int main(int argc, char** argv) {
    if (argc != 2 || std::strcmp(argv[1], motion::contract)) return 2;
    return shadow_application_worker(motion::contract, motion::size, motion::size, update, nullptr);
}
