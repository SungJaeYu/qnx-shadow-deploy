# VL53L0X reader for QNX 8 on Raspberry Pi 4B

Use the image's serial terminal to run the standalone reader. The reader uses
only the sensor, the QNX I²C resource manager and the serial shell's stdout.

```sh
/opt/shadowdeploy/vl53l0x-reader
```

Output is a line such as `300 mm` for each valid reading. Ctrl-C stops the
reader. The default measurement period is approximately 100 ms. Use
`--period-ms N` to set a different nominal period from 60 through 10000 ms.
Diagnostics go to stderr. An invalid result is cleared and skipped in terminal
mode. A timeout or transport error exits with status 1.

The Pi 4B BSP starts I²C bus 1 as `/dev/i2c1` at 100 kHz. Use a VL53L0X
module with I²C signaling compatible with the Pi's 3.3 V bus. Connect its SDA
to Pi GPIO 2 (pin 3), SCL to GPIO 3 (pin 5), and ground to the Pi ground.
Check the breakout's power and pull-up circuit against its data sheet before
supplying power. The driver expects the standard 7-bit address `0x29`. Use
one owner of that address while ranging. The driver configures the VL53L0X for
2.8 V I/O mode and uses the module's factory SPAD calibration. A cover glass
may require a separate module-specific calibration.

## ShadowDeploy handoff

Follow the repository's [live range input contract](../../../docs/guides/live-range-input.md). The reader's
wire stdout is exactly ASCII `mm <sequence> <acquired_ns> <range_mm>\n`.
The sequence starts at 1 each launch. Each sample is timestamped once using
`CLOCK_MONOTONIC` when the reader observes the device's new-sample-ready status.
This is a host observation of sample readiness, with polling and delivery
latency relative to the sensor's internal completion. Millimetres come from
the corresponding two bytes in the same result block as the range status.

The launcher passes a private write-ready descriptor and a private trigger
pipe to the producer. Give the broker the read end of the producer's stdout
pipe using `--live-range-fd`. Example reader arguments:

```sh
/opt/shadowdeploy/vl53l0x-reader --wire --triggered --period-ms 100 --ready-fd 3
```

Descriptor 3 receives `READY\n` and closes after model identification, tuning,
reference calibration and a discarded valid warm-up result. Start the broker
after that marker, using an initial qualification setting of 100 ms period and
the image's configured decision deadline. Send one ASCII `g\n` to reader stdin on broker metadata,
then one on each sample telemetry row until the requested count. Keep at most
one trigger outstanding. The reader begins a fresh single shot after each
trigger and waits until at least one configured period from the preceding
acquisition before starting it. The broker can begin its next read while
the conversion is running. The expected acquisition-to-acquisition interval
is about 133 ms for a 100 ms configured period and a 33 ms sensor timing
budget, plus control, scheduling and I²C overhead. The launcher and pacing
avoid early records queuing during the broker's scheduled sleep. Closing the trigger
stream ends the reader. A bad measurement, time-out or I²C failure ends the
wire producer with an error and without an invalid record, so the broker can
report an input fault. Measure actual period and deadlines on the Pi.

With the sensor configured for new-sample-ready interrupt signaling, the
reader accepts interrupt status 4, extracts device range status from bits 6:3
of register 0x14, and requires device status 11 (hardware reports a good
range) and a non-sentinel range value. It clears the interrupt before
publication. This path uses the Pololu sensor settings and hardware range
status. It does not implement optional ST PAL host-side sigma and other
quality estimators.

## Build and verify

The source in `src/vendor/` adapts [Pololu VL53L0X commit
9f3773cb48d4e4e844d689cfc529a06f96d1d264](https://github.com/pololu/vl53l0x-arduino/tree/9f3773cb48d4e4e844d689cfc529a06f96d1d264).
Its license covers Pololu material and the underlying ST material and is in
`src/vendor/LICENSE.txt`. This adaptation replaces Arduino Wire with a
register transport, uses the POSIX monotonic clock, and exposes the original
single-shot startup sequence separately from result collection. The
[ST API core](https://github.com/adafruit/Adafruit_VL53L0X/blob/99a130ca7c7ee930fa428244dbe16d84703e4756/src/core/src/vl53l0x_api_core.cpp)
documents raw status extraction in `VL53L0X_get_pal_range_status`.
QNX register reads use
[DCMD_I2C_SENDRECV](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.custom_bsp/topic/i2c/i2c_framework_DCMD_I2C_SENDRECV.html).

Follow the [Pi image recipe](../README.md) to configure the licensed QNX SDP
8.0.6 and external board inputs. The recipe compiles the reader as part of
each image. To compile only the reader in the same environment, run from
the repository root:

```sh
bash tools/pi4/run-sdk.sh sh tools/pi4/build-sensor.sh tools/pi4/sensor artifacts/pi4-sensor
```

The release executable is optimized and stripped. The debug executable
retains DWARF symbols and uses debug optimization. Both are little-endian
QNX AArch64 PIE executables, with interpreter `/usr/lib/ldqnx-64.so.2` and
dependencies `libc++.so.2`, `libm.so.3`, `libc.so.6` and `libgcc_s.so.1`.
Verify actual bus transactions,
electrical compatibility, repeatability, calibration and timing on the
physical Pi before relying on this payload.
