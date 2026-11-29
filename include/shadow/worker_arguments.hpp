#pragma once
#include <algorithm>
#include <string>
#include <vector>

namespace shadow {
constexpr unsigned max_worker_arguments = 8;
constexpr unsigned max_worker_argument_bytes = 96;
using WorkerArguments = std::vector<std::string>;

inline bool valid_worker_argument(const std::string& arg) {
    return arg.size() <= max_worker_argument_bytes && std::all_of(arg.begin(), arg.end(),
        [](unsigned char byte) { return byte >= 0x20 && byte <= 0x7e; });
}
} // namespace shadow
