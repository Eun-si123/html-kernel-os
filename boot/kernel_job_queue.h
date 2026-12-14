#ifndef HTMLK_KERNEL_JOB_QUEUE_H
#define HTMLK_KERNEL_JOB_QUEUE_H
#include "kernel_fifo.h"
#include "kernel_handle_pool.h"

/* Zero initialize with { .pool.heap = heap }. Owns all its queued payloads.
 * Sequential trusted kernel callers only; do not modify/copy internal state. */
struct htmlk_job_queue {
    struct htmlk_handle_pool pool;
    struct htmlk_fifo ready;
};
bool htmlk_jobs_valid(const struct htmlk_job_queue *jobs);
/* Submit an eight-byte work value; zero handle on failure. */
uint64_t htmlk_jobs_submit(struct htmlk_job_queue *jobs, uint64_t value);
/* Return the oldest value and release its storage. Failure preserves output. */
bool htmlk_jobs_take(struct htmlk_job_queue *jobs, uint64_t *out);
/* Cancel exactly one queued handle, including when the FIFO has wrapped. */
bool htmlk_jobs_cancel(struct htmlk_job_queue *jobs, uint64_t handle);
#endif
