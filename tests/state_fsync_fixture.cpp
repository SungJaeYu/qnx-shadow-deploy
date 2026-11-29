// Host-only fault injection for commit publication and retired-object cleanup.
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {
bool armed_directory(int fd) {
    const auto* directory = std::getenv("SHADOW_TEST_STATE_DIR");
    const auto* arm = std::getenv("SHADOW_TEST_FSYNC_ARM");
    struct stat target{}, file{};
    return directory && arm && access(arm, F_OK) == 0 &&
        stat(directory, &target) == 0 && fstat(fd, &file) == 0 && S_ISDIR(file.st_mode) &&
        file.st_dev == target.st_dev && file.st_ino == target.st_ino;
}

bool announce_and_wait() {
    const auto* ready = std::getenv("SHADOW_TEST_FSYNC_READY");
    const auto* release = std::getenv("SHADOW_TEST_FSYNC_RELEASE");
    if (!ready || !release) { errno = EINVAL; return false; }
    const int signal = open(ready, O_WRONLY | O_CREAT | O_CLOEXEC, 0600);
    if (signal < 0) return false;
    close(signal);
    while (access(release, F_OK) != 0) usleep(1000);
    return true;
}

int state_fsync(int fd) {
#ifdef __APPLE__
    // dyld leaves references within the interposing image bound to the original.
    const auto original = ::fsync;
#else
    const auto original = reinterpret_cast<int (*)(int)>(dlsym(RTLD_NEXT, "fsync"));
    if (!original) { errno = EIO; return -1; }
#endif
    const auto* mode = std::getenv("SHADOW_TEST_FSYNC_MODE");
    if (!mode || !std::strcmp(mode, "unlink") || !armed_directory(fd))
        return original(fd);
    if (!std::strcmp(mode, "fail")) { errno = EIO; return -1; }
    if (!std::strcmp(mode, "unsupported")) { errno = EINVAL; return -1; }
    const auto result = original(fd);
    return result == 0 && !announce_and_wait() ? -1 : result;
}

int state_unlinkat(int directory, const char* name, int flags) {
#ifdef __APPLE__
    const auto original = ::unlinkat;
#else
    const auto original = reinterpret_cast<int (*)(int, const char*, int)>(dlsym(RTLD_NEXT, "unlinkat"));
    if (!original) { errno = EIO; return -1; }
#endif
    const auto* mode = std::getenv("SHADOW_TEST_FSYNC_MODE");
    if (mode && !std::strcmp(mode, "unlink") && !std::strncmp(name, "object-", 7) &&
        armed_directory(directory) && !announce_and_wait()) return -1;
    return original(directory, name, flags);
}
} // namespace

#ifdef __APPLE__
__attribute__((used, section("__DATA,__interpose")))
static const struct {
    decltype(&fsync) replacement, original;
} interpose_fsync{state_fsync, fsync};
__attribute__((used, section("__DATA,__interpose")))
static const struct {
    decltype(&unlinkat) replacement, original;
} interpose_unlinkat{state_unlinkat, unlinkat};
#else
extern "C" int fsync(int fd) { return state_fsync(fd); }
extern "C" int unlinkat(int directory, const char* name, int flags) {
    return state_unlinkat(directory, name, flags);
}
#endif
