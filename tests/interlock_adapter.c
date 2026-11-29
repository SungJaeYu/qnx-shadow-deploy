#include "shadow/application.h"
#include "../examples/interlock/interlock.h"
#include <stdio.h>

int main(void) {
    const struct shadow_application_v1* app = shadow_linked_application();
    const uint8_t invalid[] = {2, 1}, released[] = {0, 1}, latched[] = {1, 1};
    const uint8_t open[] = {INTERLOCK_OPEN}, closed[] = {INTERLOCK_CLOSED};
    uint8_t monitor[2] = {0};
    if (app->accept_input(invalid) || !app->accept_input(released) || !app->accept_input(latched) ||
        !app->accept_output(released, open, 0, monitor) ||
        !app->accept_output(latched, closed, open, monitor) || app->accept_output(latched, open, closed, monitor) ||
        app->allow_switch(latched, open, closed) || !app->allow_switch(latched, closed, closed) ||
        !app->allow_switch(released, closed, open) || app->allow_fallback(latched, closed, open) ||
        !app->allow_fallback(latched, closed, closed)) {
        fputs("Interlock acceptance, switch, or fallback rule failed\n", stderr);
        return 1;
    }
    return 0;
}
