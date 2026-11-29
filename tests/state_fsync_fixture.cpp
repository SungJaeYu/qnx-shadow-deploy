// Host-only fault injection. The armed hook intercepts directory fsync after
// staging/promotion, so the broker has already renamed its current descriptor.
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {
int state_fsync(int fd) {
#ifdef __APPLE__
    // dyld leaves references within the interposing image bound to the original.
    const auto original = ::fsync;
#else
    const auto original = reinterpret_cast<int (*)(int)>(dlsym(RTLD_NEXT, "fsync"));
    if (!original) { errno = EIO; return -1; }
#endif
    const auto* directory = std::getenv("SHADOW_TEST_STATE_DIR");
    const auto* arm = std::getenv("SHADOW_TEST_FSYNC_ARM");
    const auto* ready = std::getenv("SHADOW_TEST_FSYNC_READY");
    const auto* release = std::getenv("SHADOW_TEST_FSYNC_RELEASE");
    const auto* mode = std::getenv("SHADOW_TEST_FSYNC_MODE");
    struct stat target{}, file{};
    if (!directory || !arm || !ready || !release || !mode || access(arm, F_OK) ||
        stat(directory, &target) || fstat(fd, &file) || !S_ISDIR(file.st_mode) ||
        file.st_dev != target.st_dev || file.st_ino != target.st_ino)
        return original(fd);
    if (!std::strcmp(mode, "fail")) { errno = EIO; return -1; }
    const auto result = original(fd);
    if (result != 0) return result;
    const int signal = open(ready, O_WRONLY | O_CREAT | O_CLOEXEC, 0600);
    if (signal < 0) return -1;
    close(signal);
    while (access(release, F_OK) != 0) usleep(1000);
    return result;
}
} // namespace

#ifdef __APPLE__
__attribute__((used, section("__DATA,__interpose")))
static const struct {
    decltype(&fsync) replacement, original;
} interpose_fsync{state_fsync, fsync};
#else
extern "C" int fsync(int fd) { return state_fsync(fd); }
#endif
