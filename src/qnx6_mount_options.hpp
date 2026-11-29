#pragma once

#include <string_view>

namespace shadow::detail {
enum class Qnx6MountOptions { safe, unavailable, unsafe };

inline Qnx6MountOptions check_qnx6_mount_options(int status, std::string_view buffer) {
    const auto terminator = buffer.find('\0');
    if (status != 0 || terminator == std::string_view::npos)
        return Qnx6MountOptions::unavailable;

    // Missing keys use the QNX6 defaults. Bytes after the terminator are unspecified.
    auto options = buffer.substr(0, terminator);
    constexpr std::string_view delimiters = ", \t\r\n";
    while (!options.empty()) {
        const auto start = options.find_first_not_of(delimiters);
        if (start == std::string_view::npos) break;
        options.remove_prefix(start);
        const auto end = options.find_first_of(delimiters);
        const auto option = options.substr(0, end);
        if ((option.compare(0, 5, "sync=") == 0 && option != "sync=mandatory") ||
            (option.compare(0, 12, "hold-eagain=") == 0 && option != "hold-eagain=0"))
            return Qnx6MountOptions::unsafe;
        options.remove_prefix(option.size());
    }
    return Qnx6MountOptions::safe;
}
} // namespace shadow::detail
