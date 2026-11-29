#include "shadow/io.hpp"
#include "shadow/process.hpp"
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdlib>
#include <iostream>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    int identity[2];
    if (pipe(identity) != 0) return 2;
    const auto broker = fork();
    if (broker < 0) return 2;
    if (broker == 0) {
        close(identity[0]);
        try {
            shadow::WorkerProcess worker(argv[1], "baseline", 0);
            const auto pid = static_cast<pid_t>(worker.pid());
            if (!shadow::write_exact(identity[1], &pid, sizeof(pid))) return 2;
            close(identity[1]);
            for (;;) pause(); // The native worker is idle in MsgReceive.
        } catch (...) {
            return 2;
        }
    }
    close(identity[1]);
    pid_t worker = -1;
    const auto began = shadow::read_until(identity[0], &worker, sizeof(worker),
                                          shadow::monotonic_ns() + 4000000000ULL);
    close(identity[0]);
    const bool alive = began == shadow::IoResult::ok && worker > 0 && kill(worker, 0) == 0;
    kill(broker, SIGKILL);
    while (waitpid(broker, nullptr, 0) == -1 && errno == EINTR) {}
    if (!alive) return 2;
    const auto deadline = shadow::monotonic_ns() + 2000000000ULL;
    do {
        if (kill(worker, 0) == -1 && errno == ESRCH) {
            std::cout << "Idle native worker exited after broker SIGKILL\n";
            return 0;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    } while (shadow::monotonic_ns() < deadline);
    kill(worker, SIGKILL);
    std::cerr << "Idle native worker survived broker SIGKILL\n";
    return 1;
}
