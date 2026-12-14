#include "kernel_job_queue.h"

_Static_assert(HTMLK_FIFO_CAPACITY == HTMLK_HANDLE_SLOTS,
               "queue capacity must match handle slots");

bool htmlk_jobs_valid(const struct htmlk_job_queue *jobs) {
    if (jobs == 0 || !htmlk_fifo_valid(&jobs->ready) ||
        !htmlk_heap_validate(jobs->pool.heap)) return false;
    unsigned seen = 0;
    for (unsigned i = 0; i < jobs->ready.count; ++i) {
        uint64_t h = jobs->ready.items[htmlk_fifo_index(&jobs->ready, i)];
        unsigned slot = h & 7U, bit = 1U << slot;
        const struct htmlk_handle_slot *s = &jobs->pool.slots[slot];
        if ((seen & bit) || h == 0 || s->payload == 0 ||
            s->generation == 0 || s->generation != (h >> 3)) return false;
        seen |= bit;
    }
    for (unsigned i = 0; i < HTMLK_HANDLE_SLOTS; ++i)
        if ((jobs->pool.slots[i].payload != 0) != ((seen & (1U << i)) != 0))
            return false;
    return true;
}

uint64_t htmlk_jobs_submit(struct htmlk_job_queue *jobs, uint64_t value) {
    if (!htmlk_jobs_valid(jobs) || jobs->ready.count == HTMLK_FIFO_CAPACITY)
        return 0;
    uint64_t handle = htmlk_handle_alloc(&jobs->pool, value);
    if (handle == 0) return 0;
    /* Capacity and queue shape were checked before allocation; no concurrent
     * callers. This append cannot fail under the API's contract. */
    (void)htmlk_fifo_push(&jobs->ready, handle);
    return handle;
}
bool htmlk_jobs_take(struct htmlk_job_queue *jobs, uint64_t *out) {
    uint64_t handle, value;
    if (out == 0 || !htmlk_jobs_valid(jobs) ||
        !htmlk_fifo_peek(&jobs->ready, &handle) ||
        !htmlk_handle_read(&jobs->pool, handle, &value) ||
        !htmlk_handle_free(&jobs->pool, handle)) return false;
    (void)htmlk_fifo_pop(&jobs->ready, &handle);
    *out = value;
    return true;
}
bool htmlk_jobs_cancel(struct htmlk_job_queue *jobs, uint64_t handle) {
    if (!htmlk_jobs_valid(jobs)) return false;
    /* Validity guarantees every live pool object has one queue entry. */
    if (!htmlk_handle_free(&jobs->pool, handle)) return false;
    (void)htmlk_fifo_remove(&jobs->ready, handle);
    return true;
}
