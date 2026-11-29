#pragma once

namespace shadow {
// Inspect prints the record count. Replay writes the broker input pipe after readiness.
int replay_trace(const char* profile, const char* path, const char* ready_path);
}
