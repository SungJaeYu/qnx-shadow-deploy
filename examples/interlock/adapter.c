#include "shadow/application.h"
#include "interlock.h"

static int accept_input(const uint8_t* input) {
    return input[0] <= 1 && input[1] <= 1;
}
static int accept_output(const uint8_t* input, const uint8_t* output, const uint8_t* previous) {
    (void)previous;
    return output[0] == interlock_expected(input);
}
static int allow_switch(const uint8_t* input, const uint8_t* previous, const uint8_t* output) {
    // A worker handoff may open the interlock immediately. Closing is
    // permitted at a handoff only when the previous authority was closed.
    return accept_output(input, output, previous) &&
        (output[0] == INTERLOCK_OPEN || previous[0] == INTERLOCK_CLOSED);
}
static int allow_fallback(const uint8_t* input, const uint8_t* active, const uint8_t* fallback) {
    return accept_output(input, active, 0) && active[0] == fallback[0];
}

const struct shadow_application_v1* shadow_linked_application(void) {
    static const struct shadow_application_v1 adapter = {
        SHADOW_APPLICATION_ABI, sizeof(struct shadow_application_v1), INTERLOCK_CONTRACT,
        INTERLOCK_INPUT_SIZE, INTERLOCK_OUTPUT_SIZE, accept_input, accept_output, allow_switch, allow_fallback
    };
    return &adapter;
}
