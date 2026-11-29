#pragma once

#include "vendor/VL53L0X.h"

#include <stdexcept>

struct Measurement {
    uint64_t acquired_ns;
    unsigned range_mm;
    unsigned status;

    bool valid() const { return status == 11 && range_mm != UINT16_MAX; }
};

inline Measurement acquire(VL53L0X &sensor) {
    constexpr uint64_t poll_ns = 1'000'000;
    const auto deadline_ns = monotonic_ns() + 80'000'000;
    sensor.startSingleRanging();
    while (true) {
        const auto interrupt = sensor.readReg(VL53L0X::RESULT_INTERRUPT_STATUS) & 0x07;
        const auto observed_ns = monotonic_ns();
        if (observed_ns >= deadline_ns) {
            throw std::runtime_error("VL53L0X measurement timed out");
        }
        if (interrupt == 4) {
            uint8_t result[12];
            sensor.readMulti(VL53L0X::RESULT_RANGE_STATUS, result, sizeof(result));
            sensor.writeReg(VL53L0X::SYSTEM_INTERRUPT_CLEAR, 1);
            return {observed_ns, (unsigned(result[10]) << 8) | result[11],
                    (unsigned(result[0]) & 0x78) >> 3};
        }
        if (interrupt != 0) {
            sensor.writeReg(VL53L0X::SYSTEM_INTERRUPT_CLEAR, 1);
            throw std::runtime_error("VL53L0X reported an unexpected interrupt");
        }
        sleep_until(observed_ns + poll_ns);
    }
}
