#include "shadow/io.hpp"
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <thread>
#ifdef __APPLE__
#include <mach/kern_return.h>
#include <mach/mach_time.h>
#endif
#include <climits>
#include <fcntl.h>
#include <poll.h>
#include <stdexcept>
#include <time.h>
#include <unistd.h>

namespace shadow {
std::uint64_t monotonic_ns() {
    timespec ts{};
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) throw std::runtime_error("clock_gettime failed");
    return static_cast<std::uint64_t>(ts.tv_sec) * 1000000000ULL + static_cast<std::uint64_t>(ts.tv_nsec);
}
// Clock origins differ on Darwin. Convert only the remaining interval between clocks.
void wait_monotonic_until(std::uint64_t deadline_ns, const volatile std::sig_atomic_t* stop) {
#ifdef __APPLE__
    static const auto scale = [] {
        mach_timebase_info_data_t info{};
        if (mach_timebase_info(&info) != KERN_SUCCESS || !info.numer || !info.denom)
            throw std::runtime_error("mach_timebase_info failed");
        return info;
    }();
#endif
    for (auto now = monotonic_ns(); now < deadline_ns && (!stop || !*stop); now = monotonic_ns()) {
        const auto remaining = deadline_ns - now;
#ifdef __APPLE__
        const auto interval = std::min<std::uint64_t>(remaining, 1'000'000'000);
        const auto ticks = std::max<std::uint64_t>(1, interval * scale.denom / scale.numer);
        const auto status = mach_wait_until(mach_absolute_time() + ticks);
        if (status != KERN_SUCCESS && status != KERN_ABORTED) throw std::runtime_error("mach_wait_until failed");
#else
        if (stop) {
            const auto interval = std::min<std::uint64_t>(remaining, 1'000'000'000);
            const timespec wait{static_cast<time_t>(interval / 1'000'000'000),
                                static_cast<long>(interval % 1'000'000'000)};
            if (nanosleep(&wait, nullptr) != 0 && errno != EINTR)
                throw std::runtime_error("replay nanosleep failed");
        } else {
            std::this_thread::sleep_for(std::chrono::nanoseconds(remaining));
        }
#endif
    }
}
void nonblocking(int fd) {
    const int flags = fcntl(fd, F_GETFL);
    if (flags < 0 || fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0)
        throw std::runtime_error("Unable to configure nonblocking pipe");
}
static IoResult transfer(int fd, void* data, std::size_t size, std::uint64_t deadline, bool writing,
                         std::uint64_t* transfer_completed_ns = nullptr) {
    auto* bytes = static_cast<unsigned char*>(data);
    std::size_t offset = 0;
    while (offset < size) {
        const auto now = monotonic_ns();
        if (now >= deadline) return IoResult::timeout;
        const auto remaining_ms = (deadline - now + 999999) / 1000000;
        const int wait_ms = remaining_ms > INT_MAX ? INT_MAX : static_cast<int>(remaining_ms);
        pollfd p{fd, static_cast<short>(writing ? POLLOUT : POLLIN), 0};
        const int ready = poll(&p, 1, wait_ms);
        if (ready < 0 && errno == EINTR) continue;
        if (ready < 0) return IoResult::disconnected;
        if (ready == 0) continue;
        if (p.revents & POLLNVAL) return IoResult::disconnected;
        const auto n = writing ? write(fd, bytes + offset, size - offset) : read(fd, bytes + offset, size - offset);
        if (n < 0 && (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK)) continue;
        if (n <= 0) return IoResult::disconnected;
        offset += static_cast<std::size_t>(n);
    }
    const auto completed_ns = monotonic_ns();
    if (transfer_completed_ns) *transfer_completed_ns = completed_ns;
    return completed_ns > deadline ? IoResult::timeout : IoResult::ok;
}
IoResult read_until(int fd, void* data, std::size_t size, std::uint64_t deadline, std::uint64_t* transfer_completed_ns) {
    return transfer(fd, data, size, deadline, false, transfer_completed_ns);
}
IoResult write_until(int fd, const void* data, std::size_t size, std::uint64_t deadline) {
    return transfer(fd, const_cast<void*>(data), size, deadline, true);
}
bool read_exact(int fd, void* data, std::size_t size) {
    auto* p = static_cast<unsigned char*>(data);
    while (size) {
        const auto n = read(fd, p, size);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        p += n; size -= static_cast<std::size_t>(n);
    }
    return true;
}
bool write_exact(int fd, const void* data, std::size_t size) {
    const auto* p = static_cast<const unsigned char*>(data);
    while (size) {
        const auto n = write(fd, p, size);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        p += n; size -= static_cast<std::size_t>(n);
    }
    return true;
}
} // namespace shadow
