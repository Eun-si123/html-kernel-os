#ifndef HTMLK_USER_RUN_USAGE_H
#define HTMLK_USER_RUN_USAGE_H
#include <stdbool.h>
#include <stdint.h>

/* Completed-run snapshot, written only by the trusted loader.
 * IRQ ticks are verified timer deliveries, NOT elapsed CPU/wall time. */
struct htmlk_user_run_usage {
    unsigned reports;
    unsigned reclaimed_frames;
    unsigned irq_ticks;
    bool timer_enabled;
};
#endif
