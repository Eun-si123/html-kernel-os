#ifndef HTMLK_USER_DUAL_H
#define HTMLK_USER_DUAL_H
#include "limine.h"
#include "console_history.h"
#define HTMLK_DUAL_BATCH_LIMIT 8U
struct htmlk_dual_completion {
    unsigned slot;
    const char *path; /* immutable ROMFS name */
    uint64_t handle, parent;
    bool collected;
    enum htmlk_run_result result;
    uint8_t exit_code;
    struct htmlk_user_run_usage usage;
};
/* Trusted synchronous batch, one or two initial paths and at most eight
 * total processes. Completion order; out_count and out remain unchanged
 * for rejected batches. Caller owns input paths until return. */
bool htmlk_m5_dual_run(const struct limine_memmap_response *map,
                       const struct limine_hhdm_response *addr,
                       const char *const paths[2], unsigned count,
                       struct htmlk_dual_completion out[HTMLK_DUAL_BATCH_LIMIT],
                       unsigned *out_count);
#endif
