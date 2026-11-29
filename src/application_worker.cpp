#include "shadow/protocol.hpp"
#include "shadow/io.hpp"
#include <algorithm>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <signal.h>
#include <unistd.h>
#ifdef __QNXNTO__
#include <pthread.h>
#include <sys/neutrino.h>
#endif

namespace {
bool identity(const char* id, shadow::ApplicationHello& hello) {
    if (!id) return false;
    const auto length = strnlen(id, hello.id.size());
    if (!length || length == hello.id.size()) return false;
    std::copy_n(id, length, hello.id.begin());
    return true;
}

#ifdef __QNXNTO__
void* watch_broker(void*) {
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
#endif
} // namespace

int shadow_application_worker(const char* contract_id, uint32_t input_size, uint32_t output_size,
                              shadow_application_work work, void* state) {
    using namespace shadow;
    ApplicationHello application{};
    if (!identity(contract_id, application) || !input_size || input_size > SHADOW_APPLICATION_PAYLOAD_CAPACITY ||
        !output_size || output_size > SHADOW_APPLICATION_PAYLOAD_CAPACITY || !work) return 2;
    application.input_size = input_size;
    application.output_size = output_size;
    signal(SIGPIPE, SIG_IGN);
    Hello hello{};
    hello.header.version = application_protocol_version;
#ifdef __QNXNTO__
    if (!watch_broker_lifetime()) return 1;
    hello.channel = ChannelCreate(0);
    if (hello.channel == -1) return 1;
#endif
    if (!write_exact(STDOUT_FILENO, &hello, sizeof(hello)) ||
        !write_exact(STDOUT_FILENO, &application, sizeof(application))) return 1;
    for (;;) {
        ApplicationSample request{};
#ifdef __QNXNTO__
        struct _msg_info info{};
        const rcvid_t rcvid = MsgReceive(hello.channel, &request, sizeof(request), &info);
        if (rcvid == -1) {
            if (errno == EINTR) continue;
            return 1;
        }
        if (rcvid == 0) continue;
        if (info.msglen != static_cast<decltype(info.msglen)>(sizeof(request)) ||
            info.srcmsglen != static_cast<decltype(info.srcmsglen)>(sizeof(request)) ||
            info.dstmsglen != static_cast<decltype(info.dstmsglen)>(sizeof(NativeApplicationReply))) {
            MsgError(rcvid, EINVAL);
            continue;
        }
#else
        if (!read_exact(STDIN_FILENO, &request, sizeof(request))) return 0;
#endif
        if (!valid_header(request.header, Kind::sample, application_protocol_version) ||
            request.size != input_size || request.reserved) return 1;
        ApplicationReply reply{};
        reply.output.header.kind = Kind::estimate;
        reply.output.sequence = request.sequence;
        reply.output.acquired_ns = request.acquired_ns;
        reply.output.size = output_size;
        reply.footer = estimate_reply_footer;
        if (!work(state, request.sequence, request.acquired_ns, request.payload.data(),
                  reply.output.payload.data())) return 1;
#ifdef __QNXNTO__
        if (MsgReply(rcvid, sizeof(reply), &reply, sizeof(reply)) == -1) return 1;
#else
        if (!write_exact(STDOUT_FILENO, &reply, sizeof(reply))) return 0;
#endif
    }
}

int shadow_application_write(int fd, const char* contract_id, uint64_t sequence,
                             uint64_t acquired_ns, const uint8_t* input, uint32_t size) {
    using namespace shadow;
    ApplicationInputRecord record;
    if (!identity(contract_id, record.application) || !sequence || !acquired_ns ||
        !input || !size || size > SHADOW_APPLICATION_PAYLOAD_CAPACITY) {
        errno = EINVAL;
        return -1;
    }
    record.message.sequence = sequence;
    record.message.acquired_ns = acquired_ns;
    record.message.size = size;
    std::copy_n(input, size, record.message.payload.begin());
    ssize_t written;
    do { written = write(fd, &record, sizeof(record)); } while (written == -1 && errno == EINTR);
    if (written == static_cast<ssize_t>(sizeof(record))) return 0;
    if (written >= 0) errno = EIO;
    return -1;
}
