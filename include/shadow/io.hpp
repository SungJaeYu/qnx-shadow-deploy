#pragma once
#include <csignal>
#include <cstddef>
#include <cstdint>

namespace shadow {
std::uint64_t monotonic_ns();
void wait_monotonic_until(std::uint64_t deadline_ns, const volatile std::sig_atomic_t* stop = nullptr);
enum class IoResult { ok, timeout, disconnected };
IoResult read_until(int fd, void* data, std::size_t size, std::uint64_t deadline,
                   std::uint64_t* transfer_completed_ns = nullptr);
IoResult write_until(int fd, const void* data, std::size_t size, std::uint64_t deadline);
bool read_exact(int fd, void* data, std::size_t size);
bool write_exact(int fd, const void* data, std::size_t size);
void nonblocking(int fd);
} // namespace shadow
