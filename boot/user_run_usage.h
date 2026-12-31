#ifndef HTMLK_USER_RUN_USAGE_H
#define HTMLK_USER_RUN_USAGE_H
#include <stdbool.h>
#include <stdint.h>

/* Completed-run snapshot, written only by the trusted loader.
 * IRQ ticks are verified timer deliveries, NOT elapsed CPU/wall time.
 * More than eight reports are only possible in a timer-enabled run: HTML
 * apps stream reports under the default x2APIC CPU-time limit, while an
 * explicitly untimed build keeps the 8-report kernel cap. */
struct htmlk_user_run_usage {
    uint64_t reports;
    unsigned reclaimed_frames;
    unsigned irq_ticks;
    bool timer_enabled;
};
#endif
