#ifndef SHADOW_APPLICATION_H
#define SHADOW_APPLICATION_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define SHADOW_APPLICATION_ABI 1u
#define SHADOW_APPLICATION_PAYLOAD_CAPACITY 64u
#define SHADOW_APPLICATION_ID_CAPACITY 48u
#define SHADOW_APPLICATION_MONITOR_CAPACITY 64u

/* Trusted, bounded callbacks. Return nonzero on acceptance. The input
 * passed to each callback is the current acquisition. Previous output is
 * NULL on the first observation. The broker passes a zero-initialized
 * per-worker byte buffer (NULL if monitor_size is zero). Changes are kept
 * only for accepted outputs. Callbacks must touch at most monitor_size
 * bytes and must not retain pointers or mutate storage outside the buffer. */
struct shadow_application_v1 {
    uint32_t abi;
    uint32_t descriptor_size;
    const char* contract_id;
    uint32_t input_size;
    uint32_t output_size;
    uint32_t monitor_size;
    int (*accept_input)(const uint8_t* input);
    int (*accept_output)(const uint8_t* input, const uint8_t* output, const uint8_t* previous, uint8_t* monitor);
    int (*allow_switch)(const uint8_t* input, const uint8_t* previous_authority, const uint8_t* proposed);
    int (*allow_fallback)(const uint8_t* input, const uint8_t* active, const uint8_t* fallback);
};

/* Define this in the source linked into a custom broker at build time. */
const struct shadow_application_v1* shadow_linked_application(void);

/* Worker callback writes exactly output_size bytes. Return zero to end the
 * worker. The transport echoes the sequence and acquisition time. */
typedef int (*shadow_application_work)(void* state, uint64_t sequence, uint64_t acquired_ns,
                                       const uint8_t* input, uint8_t* output);
int shadow_application_worker(const char* contract_id, uint32_t input_size, uint32_t output_size,
                              shadow_application_work work, void* state);

/* One pipe record containing an application input. Pass a dedicated pipe
 * writer, a strictly increasing sequence, and local CLOCK_MONOTONIC time.
 * Returns zero on success and -1 with errno on invalid input or a write
 * failure that returns. A closed reader raises SIGPIPE under the caller's
 * usual POSIX signal disposition. The helper never changes that disposition. */
int shadow_application_write(int fd, const char* contract_id, uint64_t sequence,
                             uint64_t acquired_ns, const uint8_t* input, uint32_t size);

#ifdef __cplusplus
}
#endif
#endif
