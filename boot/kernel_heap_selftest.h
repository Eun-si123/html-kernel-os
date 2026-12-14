#ifndef HTMLK_KERNEL_HEAP_SELFTEST_H
#define HTMLK_KERNEL_HEAP_SELFTEST_H

#include "kernel_heap.h"

/* Progress reporter: called with a marker line (including '\n') as each phase
 * of the scenario passes. Optional; pass 0 to run silently. */
typedef void (*htmlk_heap_report_fn)(const char *marker);

/* Runs the full bounded-heap scenario against an already initialized, idle
 * heap: real payload writes/reads, every supported alignment, reuse, forward
 * and backward coalescing, damaged magic/checksum/tail rejection, rejected
 * requests and double free, registry exhaustion, generation-tagged heap
 * handles, heap-backed FIFO jobs and a leak-free drain.
 *
 * Returns 0 when every phase passed, otherwise the failure marker line. Callers
 * decide how to report and exit; this function never performs I/O itself, so
 * the identical code runs in host UBSan/ASan tests and in the native QEMU
 * probe on real Limine HHDM frames. */
const char *htmlk_kernel_heap_selftest(struct htmlk_heap *heap,
                                       htmlk_heap_report_fn reporter);

#endif
