#ifndef HTMLK_KERNEL_HANDLE_POOL_H
#define HTMLK_KERNEL_HANDLE_POOL_H

#include "kernel_heap.h"

#define HTMLK_HANDLE_SLOTS 8U
#define HTMLK_HANDLE_MAX_GENERATION (UINT64_MAX >> 3)

/* Kernel-only, sequential, fixed-capacity u64 object pool. Initialize once
 * with { .heap = heap }, where heap remains initialized for its lifetime.
 * The pool exclusively owns its blocks: do not copy/reset the pool, modify
 * slot metadata, free its blocks through the heap, or retain handles across
 * pool lifetimes. Handles are not authentication or cross-pool capabilities. */
struct htmlk_handle_slot {
    uint64_t generation;
    uint64_t *payload;
};

struct htmlk_handle_pool {
    struct htmlk_heap *heap;
    struct htmlk_handle_slot slots[HTMLK_HANDLE_SLOTS];
};

/* Zero means full, exhausted generation space, invalid heap, or heap OOM.
 * A failed allocation does not consume a generation. */
uint64_t htmlk_handle_alloc(struct htmlk_handle_pool *pool, uint64_t value);
/* Failure leaves the supplied output and live objects unchanged. */
bool htmlk_handle_read(const struct htmlk_handle_pool *pool,
                       uint64_t handle, uint64_t *out);
bool htmlk_handle_write(struct htmlk_handle_pool *pool,
                        uint64_t handle, uint64_t value);
/* Clear the slot only after the underlying heap accepts the free. */
bool htmlk_handle_free(struct htmlk_handle_pool *pool, uint64_t handle);

#endif
