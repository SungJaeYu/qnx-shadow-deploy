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

/* Trusted, bounded callbacks. Return nonzero on acceptance. The input
 * passed to each callback is the current acquisition. Previous output is
 * NULL on the first observation. All other buffers have the declared size. */
struct shadow_application_v1 {
    uint32_t abi;
    uint32_t descriptor_size;
    const char* contract_id;
    uint32_t input_size;
    uint32_t output_size;
    int (*accept_input)(const uint8_t* input);
    int (*accept_output)(const uint8_t* input, const uint8_t* output, const uint8_t* previous);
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
 * Returns zero on success and -1 on invalid input or write failure. */
int shadow_application_write(int fd, const char* contract_id, uint64_t sequence,
                             uint64_t acquired_ns, const uint8_t* input, uint32_t size);

#ifdef __cplusplus
}
#endif
#endif
