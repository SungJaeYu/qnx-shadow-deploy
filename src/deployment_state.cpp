#include "shadow/deployment_state.hpp"
#include "shadow/io.hpp"
#include <cerrno>
#include <charconv>
#include <chrono>
#include <fcntl.h>
#include <iomanip>
#include <cstdio>
#include <dirent.h>
#include <string_view>
#include <sstream>
#include <stdexcept>
#include <sys/stat.h>
#ifdef __QNXNTO__
#include <devctl.h>
#include <sys/dcmd_blk.h>
#include <sys/statvfs.h>
#endif
#include <unistd.h>

namespace shadow {
namespace {
struct File {
    int fd;
    ~File() { if (fd >= 0) close(fd); }
    int release() { const auto result = fd; fd = -1; return result; }
};

struct Directory {
    DIR* handle;
    ~Directory() { if (handle) closedir(handle); }
};

class StateError : public std::runtime_error {
public:
    explicit StateError(const char* reason) : std::runtime_error(reason), reason(reason) {}
    const char* reason;
};

[[noreturn]] void fail(const char* reason) { throw StateError(reason); }

struct Temporary {
    std::string path;
    ~Temporary() { if (!path.empty()) unlink(path.c_str()); }
};

std::string unique_suffix() {
    return std::to_string(getpid()) + "-" + std::to_string(monotonic_ns());
}

ssize_t read_bytes(int fd, char* bytes, std::size_t length) {
    ssize_t count;
    do { count = read(fd, bytes, length); } while (count < 0 && errno == EINTR);
    if (count < 0) fail("state_read_failed");
    return count;
}

void write_bytes(int fd, const char* bytes, std::size_t length) {
    while (length) {
        const auto count = write(fd, bytes, length);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) fail("state_write_failed");
        bytes += count;
        length -= static_cast<std::size_t>(count);
    }
}

void sync_file(int fd) {
    int result;
    do { result = fsync(fd); } while (result != 0 && errno == EINTR);
    if (result != 0) fail("state_fsync_failed");
}

#ifdef __QNXNTO__
void require_qnx6_snapshot_options(int fd) {
    char options[256]{};
    if (devctl(fd, DCMD_FSYS_OPTIONS, options, sizeof(options), nullptr) != 0 ||
        options[sizeof(options) - 1] != '\0')
        fail("state_qnx6_mount_options_unavailable");
    // QNX reports the mount arguments. Missing keys use the QNX6 defaults.
    constexpr std::string_view delimiters = ", \t\r\n";
    std::string_view remaining(options);
    while (!remaining.empty()) {
        const auto start = remaining.find_first_not_of(delimiters);
        if (start == std::string_view::npos) break;
        remaining.remove_prefix(start);
        const auto end = remaining.find_first_of(delimiters);
        const auto option = remaining.substr(0, end);
        if ((option.compare(0, 5, "sync=") == 0 && option != "sync=mandatory") ||
            (option.compare(0, 12, "hold-eagain=") == 0 && option != "hold-eagain=0"))
            fail("state_qnx6_unsafe_mount_options");
        remaining.remove_prefix(option.size());
    }
}
#endif

// These checksums detect damaged bytes in a trusted directory. They confer no authenticity.
class Checksum {
public:
    void add(std::string_view bytes) {
        for (unsigned char byte : bytes) {
            value_ ^= byte;
            value_ *= 1099511628211ULL;
        }
    }
    std::string hex() const {
        std::ostringstream out;
        out << std::hex << std::setw(16) << std::setfill('0') << value_;
        return out.str();
    }
private:
    std::uint64_t value_ = 14695981039346656037ULL;
};

bool generated_name(std::string_view name, std::string_view prefix) {
    if (name.substr(0, prefix.size()) != prefix || name.size() > 80) return false;
    name.remove_prefix(prefix.size());
    const auto separator = name.find('-');
    return separator != std::string_view::npos && separator && separator + 1 < name.size() &&
        name.substr(0, separator).find_first_not_of("0123456789") == std::string_view::npos &&
        name.substr(separator + 1).find_first_not_of("0123456789") == std::string_view::npos;
}

bool managed_file(std::string_view name) {
    if (generated_name(name, "object-") || generated_name(name, "pointer-")) return true;
    return name.size() > 4 && name.substr(name.size() - 4) == ".tmp" &&
        generated_name(name.substr(0, name.size() - 4), "object-");
}
std::string copy_or_checksum(int input, int output) {
    constexpr std::size_t maximum = 128 * 1024 * 1024;
    struct stat info{};
    if (fstat(input, &info) || !S_ISREG(info.st_mode) || info.st_size <= 0 ||
        static_cast<std::uint64_t>(info.st_size) > maximum || !(info.st_mode & 0111))
        fail("state_object_not_bounded_executable");
    Checksum hash;
    std::size_t total = 0;
    char bytes[16384];
    while (const auto count = read_bytes(input, bytes, sizeof(bytes))) {
        total += static_cast<std::size_t>(count);
        if (total > maximum) fail("state_object_too_large");
        hash.add(std::string_view(bytes, static_cast<std::size_t>(count)));
        if (output >= 0) write_bytes(output, bytes, static_cast<std::size_t>(count));
    }
    if (total != static_cast<std::size_t>(info.st_size)) fail("state_object_changed_during_read");
    return hash.hex();
}

unsigned parse_unsigned(const std::string& text) {
    unsigned value = 0;
    const auto* end = text.data() + text.size();
    const auto result = std::from_chars(text.data(), end, value);
    if (result.ec != std::errc{} || result.ptr != end) fail("state_invalid_descriptor");
    return value;
}
} // namespace

DeploymentState::DeploymentState(std::string directory, bool initialize) : directory_(std::move(directory)) {
    File ancestor{-1};
    if (initialize) {
        if (mkdir(directory_.c_str(), 0700) != 0) fail("state_initialization_requires_new_directory");
        const auto slash = directory_.find_last_of('/');
        const auto parent = slash ? directory_.substr(0, slash) : "/";
        ancestor.fd = open(parent.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        if (ancestor.fd < 0) fail("state_parent_open_failed");
    }
    File root{open(directory_.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)};
    struct stat directory_info{};
    if (root.fd < 0 || fstat(root.fd, &directory_info) || directory_info.st_uid != geteuid() ||
        (directory_info.st_mode & 0777) != 0700)
        fail("state_directory_requires_private_directory");
    File lock{openat(root.fd, "lock", O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK, 0600)};
    struct stat lock_info{};
    if (lock.fd < 0 || fstat(lock.fd, &lock_info) || !S_ISREG(lock_info.st_mode))
        fail("state_lock_open_failed");
    struct flock lease{};
    lease.l_type = F_WRLCK;
    lease.l_whence = SEEK_SET;
    if (fcntl(lock.fd, F_SETLK, &lease) == -1)
        fail(errno == EACCES || errno == EAGAIN ? "state_lock_busy" : "state_lock_failed");

    metadata_sync_fd_ = root.fd;
    int parent_sync_fd = ancestor.fd;
#ifdef __QNXNTO__
    struct statvfs filesystem{};
    if (fstatvfs(root.fd, &filesystem) != 0) fail("state_filesystem_identification_failed");
    if (std::string_view(filesystem.f_basetype) == "qnx6") {
        const auto same_volume = [&](int fd, const struct stat& info) {
            struct statvfs other{};
            return info.st_dev == directory_info.st_dev && fstatvfs(fd, &other) == 0 &&
                other.f_fsid == filesystem.f_fsid && std::string_view(other.f_basetype) == "qnx6";
        };
        if (!same_volume(lock.fd, lock_info)) fail("state_lock_filesystem_mismatch");
        require_qnx6_snapshot_options(root.fd);
        if (initialize) {
            struct stat parent_info{};
            if (fstat(ancestor.fd, &parent_info) || !same_volume(ancestor.fd, parent_info))
                fail("state_parent_filesystem_mismatch");
            parent_sync_fd = lock.fd;
        }
        // Power-Safe fsync on a regular file snapshots volume metadata too.
        // Keep the same writable file and lease for every metadata barrier.
        metadata_sync_fd_ = lock.fd;
    }
#endif
    if (initialize) sync_file(parent_sync_fd);
    directory_fd_ = root.release();
    lock_fd_ = lock.release();
}

DeploymentState::~DeploymentState() {
    close(directory_fd_);
    close(lock_fd_);
}

std::string DeploymentState::path(const std::string& name) const {
    return directory_ + "/" + name;
}

void DeploymentState::sync_metadata() const {
    sync_file(metadata_sync_fd_);
}

StoredArtifact DeploymentState::pin(StoredArtifact artifact) const {
    // Normal retirement keeps only one committed object. Limit damage if
    // object cleanup repeatedly fails on a degraded filesystem.
    {
        Directory directory{opendir(directory_.c_str())};
        if (!directory.handle) fail("state_directory_scan_failed");
        unsigned count = 0;
        for (;;) {
            errno = 0;
            const auto* entry = readdir(directory.handle);
            if (!entry) {
                if (errno) fail("state_directory_scan_failed");
                break;
            }
            if (managed_file(entry->d_name) && ++count >= 16) fail("state_store_cleanup_required");
        }
    }
    File source{open(artifact.executable.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC)};
    if (source.fd < 0) fail("state_source_open_failed");
    artifact.identity.object = "object-" + unique_suffix();
    artifact.executable = path(artifact.identity.object);
    Temporary temporary{artifact.executable + ".tmp"};
    File target{open(temporary.path.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0500)};
    if (target.fd < 0) { temporary.path.clear(); fail("state_object_create_failed"); }
    artifact.digest = copy_or_checksum(source.fd, target.fd);
    sync_file(target.fd);
    if (close(target.release()) != 0) fail("state_object_close_failed");
    // link provides atomic publication without overwriting any existing object.
    Temporary published{artifact.executable};
    if (link(temporary.path.c_str(), artifact.executable.c_str()) != 0) {
        published.path.clear();
        fail("state_object_publish_failed");
    }
    if (unlink(temporary.path.c_str()) != 0) fail("state_object_cleanup_failed");
    temporary.path.clear();
    sync_metadata();
    published.path.clear();
    return artifact;
}

std::string DeploymentState::prepare_pointer(const StoredArtifact& artifact) const {
    std::ostringstream descriptor;
    const bool application = !artifact.contract_stamp.empty();
    descriptor << (application ? "shadow-state-4\n" : "shadow-state-2\n")
               << native_os() << '\n' << native_architecture() << '\n'
               << (application ? application_protocol_version : protocol_version) << '\n' << artifact.identity.generation << '\n'
               << artifact.identity.label << '\n' << artifact.identity.object << '\n'
               << artifact.digest << '\n';
    if (application) {
        descriptor << artifact.contract_stamp << '\n' << artifact.input_size << '\n' << artifact.output_size << '\n'
                   << artifact.adapter_abi << '\n' << artifact.arguments.size() << '\n';
        for (const auto& arg : artifact.arguments) descriptor << arg << '\n';
    } else {
        descriptor << artifact.mode << '\n' << artifact.fault_after << '\n'
                   << (artifact.launch == WorkerLaunch::qnx_guest_candidate ? "qnx-guest-16-mib" : "standard") << '\n';
    }
    auto content = descriptor.str();
    Checksum checksum;
    checksum.add(content);
    content += checksum.hex() + '\n';
    Temporary temporary{path("pointer-" + unique_suffix())};
    File file{open(temporary.path.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600)};
    if (file.fd < 0) { temporary.path.clear(); fail("state_pointer_create_failed"); }
    write_bytes(file.fd, content.data(), content.size());
    sync_file(file.fd);
    if (close(file.release()) != 0) fail("state_pointer_close_failed");
    auto name = std::move(temporary.path);
    temporary.path.clear();
    return name;
}

bool DeploymentState::rename_pointer(const std::string& temporary) const {
    return rename(temporary.c_str(), path("current").c_str()) == 0;
}

void DeploymentState::seed(const StoredArtifact& artifact) const {
    Temporary temporary{prepare_pointer(artifact)};
    if (!rename_pointer(temporary.path)) fail("state_pointer_rename_failed");
    temporary.path.clear();
    sync_metadata();
}

StoredArtifact DeploymentState::read_current() const {
    File file{open(path("current").c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)};
    if (file.fd < 0) fail("state_current_open_failed");
    struct stat info{};
    if (fstat(file.fd, &info) || !S_ISREG(info.st_mode) || info.st_size <= 0 || info.st_size > 2048)
        fail("state_invalid_descriptor");
    std::string content;
    char bytes[2048];
    while (const auto count = read_bytes(file.fd, bytes, sizeof(bytes))) {
        content.append(bytes, static_cast<std::size_t>(count));
        if (content.size() > sizeof(bytes)) fail("state_invalid_descriptor");
    }
    if (content.size() < 18 || content.back() != '\n') fail("state_invalid_descriptor");
    const auto checksum_offset = content.size() - 17;
    if (content[checksum_offset - 1] != '\n') fail("state_invalid_descriptor");
    Checksum checksum;
    checksum.add(std::string_view(content).substr(0, checksum_offset));
    if (checksum.hex() != content.substr(checksum_offset, 16)) fail("state_descriptor_integrity_failed");
    std::istringstream descriptor(content.substr(0, checksum_offset));
    const auto line = [&] {
        std::string text;
        if (!std::getline(descriptor, text) || descriptor.eof()) fail("state_invalid_descriptor");
        return text;
    };
    const auto format = line();
    const bool application = format == "shadow-state-4";
    if ((!application && format != "shadow-state-2") || line() != native_os() ||
        line() != native_architecture() ||
        line() != std::to_string(application ? application_protocol_version : protocol_version))
        fail("state_incompatible_descriptor");
    StoredArtifact artifact;
    artifact.identity.generation = parse_unsigned(line());
    artifact.identity.label = line();
    artifact.identity.object = line();
    artifact.digest = line();
    if (application) {
        artifact.contract_stamp = line();
        artifact.input_size = parse_unsigned(line());
        artifact.output_size = parse_unsigned(line());
        artifact.adapter_abi = parse_unsigned(line());
        const auto argc = parse_unsigned(line());
        if (artifact.contract_stamp.empty() || artifact.contract_stamp.size() > SHADOW_APPLICATION_ID_CAPACITY + 2 * 64 + 2 ||
            !artifact.input_size || artifact.input_size > SHADOW_APPLICATION_PAYLOAD_CAPACITY ||
            !artifact.output_size || artifact.output_size > SHADOW_APPLICATION_PAYLOAD_CAPACITY ||
            artifact.adapter_abi > SHADOW_APPLICATION_ABI || argc > max_worker_arguments)
            fail("state_invalid_descriptor");
        for (unsigned i = 0; i < argc; ++i) {
            auto arg = line();
            if (!valid_worker_argument(arg)) fail("state_invalid_descriptor");
            artifact.arguments.push_back(std::move(arg));
        }
    } else {
        artifact.mode = line();
        artifact.fault_after = parse_unsigned(line());
        const auto profile = line();
        if (!valid_worker_mode(artifact.mode) || artifact.fault_after > 1000000 ||
            (profile != "standard" && profile != "qnx-guest-16-mib")) fail("state_invalid_descriptor");
        if (profile == "qnx-guest-16-mib") artifact.launch = WorkerLaunch::qnx_guest_candidate;
    }
    const auto& object = artifact.identity.object;
    if (descriptor.peek() != EOF || !valid_artifact_label(artifact.identity.label) ||
        !generated_name(object, "object-") ||
        artifact.digest.size() != 16 || artifact.digest.find_first_not_of("0123456789abcdef") != std::string::npos)
        fail("state_invalid_descriptor");
    artifact.executable = path(object);
    File object_file{open(artifact.executable.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)};
    if (object_file.fd < 0) fail("state_object_open_failed");
    try {
        if (copy_or_checksum(object_file.fd, -1) == artifact.digest) return artifact;
    } catch (const StateError&) {}
    fail("state_object_integrity_failed");
}

void DeploymentState::discard_object(const std::string& object) const noexcept {
    if (!generated_name(object, "object-")) return;
    if (unlinkat(directory_fd_, object.c_str(), 0) != 0 && errno != ENOENT)
        std::fputs("shadow-demo: state_object_cleanup_failed\n", stderr);
}

void DeploymentState::reconcile_objects(const ArtifactIdentity& incumbent) const {
    // A valid current descriptor and successful directory sync resolve any
    // previous interrupted rename. Preserve everything when recovery fails.
    sync_metadata();
    Directory directory{opendir(directory_.c_str())};
    if (!directory.handle) fail("state_directory_scan_failed");
    for (;;) {
        errno = 0;
        const auto* entry = readdir(directory.handle);
        if (!entry) {
            if (errno) fail("state_directory_scan_failed");
            break;
        }
        const std::string_view object(entry->d_name);
        if (object == incumbent.object || !managed_file(object)) continue;
        struct stat info{};
        if (fstatat(directory_fd_, entry->d_name, &info, AT_SYMLINK_NOFOLLOW) != 0)
            fail("state_directory_scan_failed");
        if (S_ISREG(info.st_mode) && info.st_uid == geteuid() && unlinkat(directory_fd_, entry->d_name, 0) != 0)
            fail("state_object_cleanup_failed");
    }
}

CommitWriter::CommitWriter(const DeploymentState& state, StoredArtifact artifact)
    : thread_([this, &state, artifact = std::move(artifact)] {
        bool renamed = false;
        try {
            Temporary prepared{state.prepare_pointer(artifact)};
            status_ = CommitStatus::prepared;
            while (action_ == Action::wait) std::this_thread::sleep_for(std::chrono::milliseconds(1));
            if (action_ == Action::publish) {
                renamed = state.rename_pointer(prepared.path);
                if (renamed) {
                    prepared.path.clear();
                    state.sync_metadata();
                    status_ = CommitStatus::committed;
                } else {
                    reason_ = "state_pointer_rename_failed";
                    status_ = CommitStatus::before_rename_failed;
                }
            }
        } catch (const StateError& error) {
            reason_ = error.reason;
            status_ = renamed ? CommitStatus::after_rename_failed : CommitStatus::before_rename_failed;
        } catch (const std::exception&) {
            reason_ = "state_writer_failed";
            status_ = renamed ? CommitStatus::after_rename_failed : CommitStatus::before_rename_failed;
        }
        done_ = true;
    }) {}

CommitWriter::~CommitWriter() {
    discard();
    thread_.join();
}
} // namespace shadow
