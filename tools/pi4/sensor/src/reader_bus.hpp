#pragma once

#include "vendor/VL53L0X.h"

#include <algorithm>
#include <cerrno>
#include <cstddef>
#include <ctime>
#include <devctl.h>
#include <fcntl.h>
#include <hw/i2c.h>
#include <system_error>
#include <sys/neutrino.h>
#include <unistd.h>

class ReaderBus final : public RegisterBus {
public:
    ReaderBus() : fd_(::open("/dev/i2c1", O_RDWR | O_CLOEXEC)) {
        if (fd_ < 0) {
            throw std::system_error(errno, std::generic_category(), "open /dev/i2c1");
        }
    }

    ~ReaderBus() override { ::close(fd_); }
    ReaderBus(const ReaderBus &) = delete;
    ReaderBus &operator=(const ReaderBus &) = delete;

    void write(uint8_t address, uint8_t reg, const uint8_t *data, uint8_t count) override {
        struct {
            i2c_send_t header;
            uint8_t payload[256];
        } request{};
        static_assert(offsetof(decltype(request), payload) == sizeof(request.header));
        request.header.slave = {address, I2C_ADDRFMT_7BIT};
        request.header.len = count + 1;
        request.header.stop = 1;
        request.payload[0] = reg;
        std::copy_n(data, count, request.payload + 1);
        transact(DCMD_I2C_SEND, &request, sizeof(request.header) + request.header.len);
    }

    void read(uint8_t address, uint8_t reg, uint8_t *data, uint8_t count) override {
        struct {
            i2c_sendrecv_t header;
            uint8_t payload[256];
        } request{};
        static_assert(offsetof(decltype(request), payload) == sizeof(request.header));
        request.header.slave = {address, I2C_ADDRFMT_7BIT};
        request.header.send_len = 1;
        request.header.recv_len = count;
        request.header.stop = 1;
        request.payload[0] = reg;
        transact(DCMD_I2C_SENDRECV, &request, sizeof(request.header) +
                 std::max<size_t>(request.header.send_len, count));
        std::copy_n(request.payload, count, data);
    }

private:
    void transact(int command, void *request, size_t bytes) const {
        const uint64_t timeout_ns = 20'000'000;
        if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                         nullptr, &timeout_ns, nullptr) == -1) {
            throw std::system_error(errno, std::generic_category(), "arm I2C timeout");
        }
        const int status = devctl(fd_, command, request, bytes, nullptr);
        if (status != EOK) {
            throw std::system_error(status, std::generic_category(),
                                    command == DCMD_I2C_SEND ? "I2C send" : "I2C send/receive");
        }
    }

    int fd_;
};
