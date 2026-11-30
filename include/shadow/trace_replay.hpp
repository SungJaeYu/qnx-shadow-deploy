#pragma once

namespace shadow {
constexpr unsigned input_timing_capacity = 4096;
// Inspect prints the record count. Replay writes the broker input pipe after readiness.
int replay_trace(const char* profile, const char* path, const char* ready_path, bool timing = false);
}
