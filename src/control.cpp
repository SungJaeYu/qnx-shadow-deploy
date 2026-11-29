#include "shadow/control.hpp"
#include "shadow/io.hpp"
#include <cassert>
#include <cerrno>
#include <cstddef>
#include <cstring>
#include <fcntl.h>
#include <stdexcept>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

namespace shadow {
namespace {
void close_fd(int& fd) {
    if (fd != -1) ::close(fd);
    fd = -1;
}

bool send_record(int fd, const std::string& record) {
    return ::send(fd, record.data(), record.size(), 0) == static_cast<ssize_t>(record.size());
}
} // namespace

sockaddr_un control_address(const std::string& path) {
    sockaddr_un address{};
    if (path.empty() || path.front() != '/' || path.size() >= sizeof(address.sun_path))
        throw std::invalid_argument("control socket requires a short absolute path");
    const auto slash = path.rfind('/');
    const auto parent = slash ? path.substr(0, slash) : "/";
    struct stat info{};
    if (::stat(parent.c_str(), &info) != 0 || !S_ISDIR(info.st_mode) ||
        info.st_uid != ::geteuid() || (info.st_mode & 0777) != 0700)
        throw std::invalid_argument("control socket directory must be owned by the broker user with mode 0700");
#if defined(__APPLE__) || defined(__QNXNTO__)
    address.sun_len = static_cast<unsigned char>(offsetof(sockaddr_un, sun_path) + path.size() + 1);
#endif
    address.sun_family = AF_UNIX;
    std::memcpy(address.sun_path, path.c_str(), path.size() + 1);
    return address;
}

bool configure_control_fd(int fd) {
    const int flags = ::fcntl(fd, F_GETFL);
    return flags != -1 && ::fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0 &&
           ::fcntl(fd, F_SETFD, FD_CLOEXEC) == 0;
}

DeploymentControl::DeploymentControl(const std::string& path, bool recover_stale) : path_(path) {
    const auto address = control_address(path);

    int lease = -1;
    struct SocketIdentity { std::uint64_t device, inode; };
    struct stat info{};
    if (recover_stale) {
        // Keep a stable lease inode and reclaim only a socket previously bound
        // by rolling mode. A legacy broker uses bind alone.
        const auto lease_path = path + ".lock";
        lease = ::open(lease_path.c_str(), O_RDWR | O_CREAT | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0600);
        struct flock lock{};
        lock.l_type = F_WRLCK;
        lock.l_whence = SEEK_SET;
        if (lease == -1 || fstat(lease, &info) || !S_ISREG(info.st_mode) ||
            fcntl(lease, F_SETLK, &lock) == -1) {
            close_fd(lease);
            throw std::runtime_error("control_socket_lock_unavailable");
        }
        SocketIdentity identity{};
        const auto matches_recorded_socket = [&]() {
            return !lstat(path.c_str(), &info) && S_ISSOCK(info.st_mode) &&
                info.st_uid == geteuid() && identity.device == static_cast<std::uint64_t>(info.st_dev) &&
                identity.inode == static_cast<std::uint64_t>(info.st_ino);
        };
        if (pread(lease, &identity, sizeof(identity), 0) == static_cast<ssize_t>(sizeof(identity)) &&
            matches_recorded_socket()) {
            int probe = ::socket(AF_UNIX, SOCK_STREAM, 0);
            bool stale = false;
            if (probe != -1 && configure_control_fd(probe) &&
                ::connect(probe, reinterpret_cast<const sockaddr*>(&address), sizeof(address)) == -1) {
                stale = errno == ECONNREFUSED;
#ifdef __QNXNTO__
                // QNX can leave the pathname after forgetting the dead listener.
                stale = stale || errno == ENOENT;
#endif
            }
            close_fd(probe);
            if (stale && matches_recorded_socket()) ::unlink(path.c_str());
        }
    }
    listener_ = ::socket(AF_UNIX, SOCK_STREAM, 0);
    if (listener_ == -1 || !configure_control_fd(listener_) ||
        ::bind(listener_, reinterpret_cast<const sockaddr*>(&address), sizeof(address)) != 0) {
        const auto error = errno;
        close_fd(listener_);
        close_fd(lease);
        throw std::runtime_error(std::string("cannot bind control socket: ") + std::strerror(error));
    }
    if (::listen(listener_, 8) != 0) {
        const auto error = errno;
        close_fd(listener_);
        ::unlink(path_.c_str());
        close_fd(lease);
        throw std::runtime_error(std::string("cannot listen on control socket: ") + std::strerror(error));
    }
    if (recover_stale) {
        const auto written = [&] {
            if (lstat(path.c_str(), &info) != 0) return false;
            const SocketIdentity identity{static_cast<std::uint64_t>(info.st_dev),
                                          static_cast<std::uint64_t>(info.st_ino)};
            return pwrite(lease, &identity, sizeof(identity), 0) == static_cast<ssize_t>(sizeof(identity));
        };
        if (!written()) {
            close_fd(listener_);
            ::unlink(path_.c_str());
            close_fd(lease);
            throw std::runtime_error("cannot record control socket identity");
        }
    }
    lease_ = lease;
}

DeploymentControl::~DeploymentControl() {
    close_fd(reader_);
    close_fd(waiter_);
    close_fd(listener_);
    ::unlink(path_.c_str());
    close_fd(lease_);
}

std::optional<std::string> DeploymentControl::request() {
    if (reader_ == -1) {
        reader_ = ::accept(listener_, nullptr, nullptr);
        if (reader_ == -1) return {};
        if (!configure_control_fd(reader_)) {
            close_fd(reader_);
            return {};
        }
        pending_.clear();
        reader_deadline_ns_ = monotonic_ns() + 2000000000ULL;
    }

    char bytes[control_path_limit + 1];
    const auto count = ::recv(reader_, bytes, sizeof(bytes) - pending_.size(), 0);
    if (count > 0) {
        pending_.append(bytes, static_cast<std::size_t>(count));
        const auto end = pending_.find('\n');
        if (end == pending_.size() - 1 && (pending_.front() == '/' || pending_ == "current\n") &&
            pending_.find('\0') == std::string::npos) {
            pending_.pop_back();
            return pending_;
        }
        if (end != std::string::npos || pending_.size() == sizeof(bytes)) {
            refuse("{\"outcome\":\"refused\",\"generation\":null,\"reason\":\"invalid_request\",\"active_owner\":null}");
            return {};
        }
    } else if (!count || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
        close_fd(reader_);
    }
    if (monotonic_ns() >= reader_deadline_ns_) close_fd(reader_);
    return {};
}

void DeploymentControl::accept(unsigned generation) {
    assert(reader_ != -1 && !awaiting_result());
    waiter_ = reader_;
    reader_ = -1;
    if (!send_record(waiter_, "a " + std::to_string(generation) + "\n")) close_fd(waiter_);
}

void DeploymentControl::refuse(const std::string& result) {
    reply(4, result);
}

void DeploymentControl::reply(unsigned exit_code, const std::string& result) {
    send_record(reader_, std::to_string(exit_code) + " " + result + "\n");
    close_fd(reader_);
}

void DeploymentControl::finish(unsigned exit_code, const std::string& result) {
    if (waiter_ == -1) return;
    send_record(waiter_, std::to_string(exit_code) + " " + result + "\n");
    close_fd(waiter_);
}
} // namespace shadow
