#include "shadow/protocol.hpp"
#include "shadow/io.hpp"
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <signal.h>
#include <string>
#include <thread>
#include <unistd.h>
#ifdef __QNXNTO__
#include <cerrno>
#include <pthread.h>
#include <sys/neutrino.h>
#endif

#ifndef SHADOW_GOOD_ALPHA
#define SHADOW_GOOD_ALPHA 0.5
#endif

#ifdef __QNXNTO__
namespace {
void* watch_broker(void*) {
    // The native request/reply transport uses MsgSend. Stdin is an unused
    // lifetime pipe whose write end is owned only by the spawning broker.
    char unused;
    while (read(STDIN_FILENO, &unused, 1) < 0 && errno == EINTR) {}
    std::_Exit(0);
}

bool watch_broker_lifetime() {
    pthread_attr_t attributes;
    if (pthread_attr_init(&attributes) != 0) return false;
    pthread_t watcher;
    const bool started = pthread_attr_setdetachstate(&attributes, PTHREAD_CREATE_DETACHED) == 0 &&
        pthread_attr_setstacksize(&attributes, 64 * 1024) == 0 &&
        pthread_create(&watcher, &attributes, watch_broker, nullptr) == 0;
    pthread_attr_destroy(&attributes);
    return started;
}
} // namespace
#endif

int main(int argc, char** argv) {
    using namespace shadow;
    if (argc != 3) { std::cerr << "Usage: shadow-worker MODE FAULT_AFTER\n"; return 2; }
    const std::string mode = argv[1];
    if (mode != "baseline" && mode != "good" && mode != "bad-units" && mode != "delay" &&
        mode != "crash" && mode != "nan" && mode != "stale" && mode != "bad-header" && mode != "offset" &&
        mode != "switch-offset" && mode != "semantic-bias" && mode != "semantic-freeze") {
        std::cerr << "Unknown worker mode\n"; return 2;
    }
    unsigned fault_after = 0;
    try { fault_after = static_cast<unsigned>(std::stoul(argv[2])); }
    catch (...) { std::cerr << "Invalid fault sequence\n"; return 2; }
    signal(SIGPIPE, SIG_IGN);
    Hello hello{};
#ifdef __QNXNTO__
    if (!watch_broker_lifetime()) { std::cerr << "Cannot monitor broker lifetime\n"; return 1; }
    hello.channel = ChannelCreate(0);
    if (hello.channel == -1) { std::cerr << "ChannelCreate failed\n"; return 1; }
#endif
    if (!write_exact(STDOUT_FILENO, &hello, sizeof(hello))) return 1;
    bool initialized = false;
    double position = 0;
    std::uint64_t previous_ns = 0;
    for (;;) {
        Sample sample{};
#ifdef __QNXNTO__
        struct _msg_info info{};
        const rcvid_t rcvid = MsgReceive(hello.channel, &sample, sizeof(sample), &info);
        if (rcvid == -1) {
            if (errno == EINTR) {
                continue;
            }
            return 1;
        }
        if (rcvid == 0) {
            continue;
        }
        if (info.msglen != static_cast<decltype(info.msglen)>(sizeof(sample)) ||
            info.srcmsglen != static_cast<decltype(info.srcmsglen)>(sizeof(sample)) ||
            info.dstmsglen != static_cast<decltype(info.dstmsglen)>(sizeof(NativeEstimateReply)) ||
            !valid_header(sample.header, Kind::sample)) {
            MsgError(rcvid, EINVAL);
            continue;
        }
#else
        if (!read_exact(STDIN_FILENO, &sample, sizeof(sample))) return 0;
        if (!valid_header(sample.header, Kind::sample)) return 1;
#endif
        if (!std::isfinite(sample.position_m) || (initialized && sample.acquired_ns <= previous_ns)) return 1;
        const bool inject = sample.sequence >= fault_after;
        if (inject && mode == "crash") std::_Exit(42);
        if (inject && mode == "delay") std::this_thread::sleep_for(std::chrono::milliseconds(250));
        const double previous_position = position;
        const double alpha = mode == "baseline" ? 0.25 : SHADOW_GOOD_ALPHA;
        if (!initialized) position = sample.position_m;
        else if (!inject || mode != "semantic-freeze") position += alpha * (sample.position_m - position);
        const double dt = initialized ? static_cast<double>(sample.acquired_ns - previous_ns) / 1e9 : 1;
        Estimate estimate{};
        estimate.sequence = sample.sequence; estimate.acquired_ns = sample.acquired_ns;
        estimate.position_m = position;
        estimate.velocity_mps = initialized ? (position - previous_position) / dt : 0;
        if (inject && mode == "bad-units") estimate.position_m *= 1000;
        if (inject && mode == "nan") estimate.position_m = std::numeric_limits<double>::quiet_NaN();
        if (inject && mode == "stale") --estimate.sequence;
        if (inject && mode == "bad-header") ++estimate.header.version;
        if (mode == "offset") estimate.position_m += 50;
        if (inject && mode == "switch-offset")
            estimate.position_m += sample.sequence == fault_after ? 2.75 : 5.5;
        if (inject && mode == "semantic-bias") estimate.position_m += 3.0;
        initialized = true; previous_ns = sample.acquired_ns;
        const EstimateReply reply{estimate, estimate_reply_footer};
#ifdef SHADOW_FIXTURE_REPLY_DELAY_MS
        // Keep the four readiness receipts unpaced. For the paced fixture,
        // avoid sleep wakeup latency competing with the broker's IPC deadline.
        if (sample.sequence > 4) {
            const auto reply_at_ns = monotonic_ns() + SHADOW_FIXTURE_REPLY_DELAY_MS * 1'000'000ULL;
            while (monotonic_ns() < reply_at_ns) {
            }
        }
#endif
#ifdef __QNXNTO__
        // A timed-out caller can make MsgReply fail; the supervisor retires that child.
        if (MsgReply(rcvid, estimate_reply_status, &reply, sizeof(reply)) == -1) {
            return 1;
        }
#else
        if (!write_exact(STDOUT_FILENO, &reply, sizeof(reply))) return 0;
#endif
    }
}
