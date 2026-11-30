#include "shadow/io.hpp"
#include <charconv>
#include <cstdio>
#include <cstring>
#include <unistd.h>

int main(int argc, char** argv) {
    if (argc == 2 && std::strcmp(argv[1], "--check") == 0) return 0;
    unsigned remaining = 0;
    if (argc == 3 && std::strcmp(argv[1], "--max-records") == 0) {
        const auto end = argv[2] + std::strlen(argv[2]);
        const auto parsed = std::from_chars(argv[2], end, remaining);
        if (parsed.ec != std::errc{} || parsed.ptr != end) return 2;
    } else if (argc == 3 && std::strcmp(argv[1], "--ready-fd") == 0) {
        int fd = -1;
        const auto end = argv[2] + std::strlen(argv[2]);
        const auto parsed = std::from_chars(argv[2], end, fd);
        if (parsed.ec != std::errc{} || parsed.ptr != end || fd <= STDERR_FILENO ||
            !shadow::write_exact(fd, "ready\n", 6) || close(fd) == -1) return 1;
    } else if (argc != 1) {
        std::fputs("Usage: shadow-receive-authority [--ready-fd FD | --max-records N | --check]\n", stderr);
        return 2;
    }
    // Application authority records fit a single POSIX pipe write, even
    // on systems that implement the minimum atomic size (512 bytes).
    char line[513];
    while (std::fgets(line, sizeof(line), stdin)) {
        const auto received_ns = shadow::monotonic_ns();
        const auto length = std::strlen(line);
        if (!length || line[length - 1] != '\n') {
            std::fputs("Malformed or oversized authority record\n", stderr);
            return 1;
        }
        if (std::printf("%llu %s", static_cast<unsigned long long>(received_ns), line) < 0 ||
            std::fflush(stdout) == EOF) return 1;
        if (remaining && --remaining == 0) return 0;
    }
    return std::ferror(stdin) ? 1 : 0;
}
