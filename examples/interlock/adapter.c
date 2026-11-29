#include "shadow/application.h"
#include "interlock.h"

static int accept_input(const uint8_t* input) {
    return input[0] <= 1 && input[1] <= 1;
}
static int accept_output(const uint8_t* input, const uint8_t* output, const uint8_t* previous,
                         uint8_t* monitor) {
    // A fresh worker (including the start of replay) has empty history.
    if (monitor[0] != (previous != 0) || (previous && monitor[1] != previous[0]))
        return 0;
    monitor[0] = 1;
    monitor[1] = output[0];
    return output[0] == interlock_expected(input);
}

static int allow_switch(const uint8_t* input, const uint8_t* previous, const uint8_t* output) {
    // A worker handoff may open the interlock immediately. Closing is
    // permitted at a handoff only when the previous authority was closed.
    return output[0] == interlock_expected(input) &&
        (output[0] == INTERLOCK_OPEN || previous[0] == INTERLOCK_CLOSED);
}
static int allow_fallback(const uint8_t* input, const uint8_t* active, const uint8_t* fallback) {
    return active[0] == interlock_expected(input) && active[0] == fallback[0];
}

const struct shadow_application_v1* shadow_linked_application(void) {
    static const struct shadow_application_v1 adapter = {
        SHADOW_APPLICATION_ABI, sizeof(struct shadow_application_v1), INTERLOCK_CONTRACT,
        INTERLOCK_INPUT_SIZE, INTERLOCK_OUTPUT_SIZE, 2, accept_input, accept_output, allow_switch, allow_fallback
    };
    return &adapter;
}
