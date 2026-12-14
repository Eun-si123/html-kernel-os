#ifndef HTMLK_USER_DUAL_H
#define HTMLK_USER_DUAL_H
#include "limine.h"
#include "console_history.h"
struct htmlk_dual_completion {
    unsigned slot;
    enum htmlk_run_result result;
    uint8_t exit_code;
    struct htmlk_user_run_usage usage;
};
/* Trusted synchronous batch, one or two paths; completion order, no
 * publication for rejected batches. Caller owns paths until return. */
bool htmlk_m5_dual_run(const struct limine_memmap_response *map,
                       const struct limine_hhdm_response *addr,
                       const char *const paths[2], unsigned count,
                       struct htmlk_dual_completion out[2]);
#endif
