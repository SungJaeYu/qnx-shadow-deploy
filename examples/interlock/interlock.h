#ifndef SHADOW_EXAMPLE_INTERLOCK_H
#define SHADOW_EXAMPLE_INTERLOCK_H

#include <stdint.h>

#define INTERLOCK_CONTRACT "digital-interlock-v1"
#define INTERLOCK_INPUT_SIZE 2u
#define INTERLOCK_OUTPUT_SIZE 1u
#define INTERLOCK_OPEN 0x19u
#define INTERLOCK_CLOSED 0x2au

/* Input bytes represent the door-latched contact and the enable contact. */
static inline uint8_t interlock_expected(const uint8_t* input) {
    return (input[0] && input[1]) ? INTERLOCK_CLOSED : INTERLOCK_OPEN;
}

#endif
