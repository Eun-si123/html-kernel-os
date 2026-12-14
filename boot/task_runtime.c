#include "task_runtime.h"
#include "task_model.h"
#ifdef HTMLK_M4_TIMER_PROBE
#include "timer_irq.h"
#endif
#include <stdint.h>
#if defined(HTMLK_M3_HEAP_PROBE) || defined(HTMLK_M3_HEAP_VM_PROBE)
#include "kernel_job_queue.h"
#define HTMLK_M3_JOB_WORKER
#endif
/* Opt-in two independent ring-0 stacks. The C state model is host-testable. */
#define STACK_WORDS 1024U
#define MAX_DISPATCH 16U
static uint64_t stacks[HTMLK_M4_MAX_TASKS][STACK_WORDS]
    __attribute__((aligned(16)));
static uint64_t *saved_sp[HTMLK_M4_MAX_TASKS];
static uint64_t *scheduler_sp;
static struct htmlk_task_model tasks;
static unsigned running;
extern void htmlk_m4_context_switch(uint64_t **old_stack, uint64_t *new_stack);
static void log_char(uint8_t c) {
    __asm__ volatile ("outb %0, %1" : : "a"(c), "Nd"((unsigned short)0xe9));
}
static void log_text(const char *text) {
    while (*text != 0) log_char((uint8_t)*text++);
}
__attribute__((noreturn))
static void fail(const char *text) {
    log_text(text);
#ifdef HTMLK_QEMU_TEST_EXIT
    __asm__ volatile ("outb %0, %1" : :
                      "a"((uint8_t)0x17), "Nd"((unsigned short)0xf4));
#endif
    for (;;) __asm__ volatile ("cli; hlt");
}
static void yield_to_scheduler(void) {
    if (!htmlk_task_yield_state(&tasks, running))
        fail("M4_INVALID_YIELD\n");
    htmlk_m4_context_switch(&saved_sp[running], scheduler_sp);
}
__attribute__((noreturn))
static void finish_task(void) {
    if (!htmlk_task_complete(&tasks, running))
        fail("M4_INVALID_EXIT\n");
    htmlk_m4_context_switch(&saved_sp[running], scheduler_sp);
    fail("M4_RESUMED_DEAD_TASK\n");
}
#if defined(HTMLK_M4_TASK_NEGATIVE_TEST) || defined(HTMLK_M3_JOB_WORKER)
static uint64_t receive_or_wait(void) {
    uint64_t value;
    if (!htmlk_task_receive(&tasks, running, &value)) {
        if (!htmlk_task_wait(&tasks, running)) fail("M4_MAILBOX_WAIT_FAILED\n");
        htmlk_m4_context_switch(&saved_sp[running], scheduler_sp);
        if (!htmlk_task_receive(&tasks, running, &value))
            fail("M4_MAILBOX_WAKE_WITHOUT_VALUE\n");
    }
    return value;
}
#endif
#ifdef HTMLK_M4_TASK_NEGATIVE_TEST
static bool mailbox_mode;
__attribute__((noreturn))
static void mailbox_entry(void) {
    if (running == 0) {
        log_text("M4_MAILBOX_WAIT\n");
        for (unsigned i = 0; i < HTMLK_FIFO_CAPACITY; ++i)
            if (receive_or_wait() != (i == 7 ? UINT64_MAX : i))
                fail("M4_MAILBOX_ORDER\n");
        if (!htmlk_task_send(&tasks, 0, 1, 123))
            fail("M4_MAILBOX_ACK_SEND\n");
        log_text("M4_MAILBOX_DRAIN\n");
        if (receive_or_wait() != 456 ||
            htmlk_task_send(&tasks, 0, 1, 99))
            fail("M4_MAILBOX_FINAL\n");
        log_text("M4_MAILBOX_RECEIVED\n");
    } else {
        if (tasks.state[0] != HTMLK_TASK_WAITING)
            fail("M4_MAILBOX_NOT_BLOCKED\n");
#ifdef HTMLK_M4_TIMER_PROBE
        htmlk_m4_timer_wait();
#endif
        for (unsigned i = 0; i < HTMLK_FIFO_CAPACITY; ++i)
            if (!htmlk_task_send(&tasks, 1, 0, i == 7 ? UINT64_MAX : i))
                fail("M4_MAILBOX_SEND\n");
        if (htmlk_task_send(&tasks, 1, 0, 999) ||
            htmlk_task_send(&tasks, 1, 1, 999) ||
            tasks.state[0] != HTMLK_TASK_READY)
            fail("M4_MAILBOX_FULL_ACCEPTED\n");
        log_text("M4_MAILBOX_SENT\n");
        yield_to_scheduler();
        if (tasks.state[0] != HTMLK_TASK_WAITING ||
            receive_or_wait() != 123 ||
            !htmlk_task_send(&tasks, 1, 0, 456))
            fail("M4_MAILBOX_ACK_FAILED\n");
        log_text("M4_MAILBOX_ACK\n");
    }
    finish_task();
}
#endif

#ifdef HTMLK_M3_JOB_WORKER
static struct htmlk_job_queue *active_jobs;
__attribute__((noreturn))
static void job_worker_entry(void) {
    if (running == 0) {
        log_text("M3_JOB_WORKER_WAIT\n");
        if (receive_or_wait() != HTMLK_FIFO_CAPACITY)
            fail("M3_JOB_WORKER_BAD_SIGNAL\n");
        const uint64_t expected[] = {1, 2, 3, 5, 6, 7, 8, 99};
        uint64_t sum = 0;
        for (unsigned i = 0; i < HTMLK_FIFO_CAPACITY; ++i) {
            uint64_t value;
            if (!htmlk_jobs_take(active_jobs, &value) || value != expected[i])
                fail("M3_JOB_WORKER_ORDER\n");
            sum += value;
            if (i + 1 < HTMLK_FIFO_CAPACITY) yield_to_scheduler();
        }
        if (!htmlk_heap_idle(active_jobs->pool.heap) ||
            !htmlk_jobs_valid(active_jobs) || active_jobs->ready.count ||
            !htmlk_task_send(&tasks, 0, 1, sum))
            fail("M3_JOB_WORKER_DRAIN_FAILED\n");
        log_text("M3_JOB_WORKER_DRAINED\n");
    } else {
        uint64_t cancel = 0;
        if (tasks.state[0] != HTMLK_TASK_WAITING)
            fail("M3_JOB_WORKER_NOT_WAITING\n");
        for (unsigned i = 1; i <= HTMLK_FIFO_CAPACITY; ++i) {
            uint64_t handle = htmlk_jobs_submit(active_jobs, i);
            if (!handle) fail("M3_JOB_WORKER_SUBMIT_FAILED\n");
            if (i == 4) cancel = handle;
        }
        if (htmlk_jobs_submit(active_jobs, 100) ||
            !htmlk_jobs_cancel(active_jobs, cancel) ||
            !htmlk_jobs_submit(active_jobs, 99) ||
            htmlk_jobs_cancel(active_jobs, cancel) ||
            !htmlk_task_send(&tasks, 1, 0, HTMLK_FIFO_CAPACITY))
            fail("M3_JOB_WORKER_CANCEL_FAILED\n");
        log_text("M3_JOB_WORKER_SUBMITTED\n");
        /* This blocks on the acknowledgement. Only the worker remains
         * runnable while the real heap objects are consumed. */
        if (receive_or_wait() != 131 ||
            !htmlk_heap_idle(active_jobs->pool.heap))
            fail("M3_JOB_WORKER_ACK_FAILED\n");
        log_text("M3_JOB_WORKER_ACK\n");
    }
    finish_task();
}
#endif

__attribute__((noreturn))
static void task_entry(void) {
#ifdef HTMLK_M3_JOB_WORKER
    if (active_jobs != 0) job_worker_entry();
#endif
#ifdef HTMLK_M4_TASK_NEGATIVE_TEST
    if (mailbox_mode) mailbox_entry();
#endif
    const unsigned id = running;
    /* Local values must remain correct across actual stack swaps. */
    volatile uint64_t token = id == 0U ? 0xA11CE5A11CE5ULL : 0xB00B5B00B5ULL;
    for (unsigned n = 0; n < 3; ++n) {
        if (running != id ||
            token != (id == 0U ? 0xA11CE5A11CE5ULL : 0xB00B5B00B5ULL))
            fail("M4_CONTEXT_CORRUPTED\n");
#ifdef HTMLK_M4_TIMER_PROBE
        htmlk_m4_timer_wait(); /* Real CPU IRQ0 before each task progress point. */
#endif
        log_text(id == 0U ? "M4_TASK_A_" : "M4_TASK_B_");
        log_char((uint8_t)('0' + n));
        log_char('\n');
        yield_to_scheduler();
    }
    finish_task();
}
__attribute__((noreturn))
static void task_return_trap(void) {
    fail("M4_TASK_RETURNED\n");
}
static void init_stack(unsigned id) {
    /* 16-byte aligned switch frame: six saved registers, then return IP.
     * Fake caller address yields ABI-correct %rsp=8 (mod 16) in task_entry. */
    /* Only called on the scheduler stack for an unstarted context.
     * Clear the old stack before constructing the new initial frame. */
    for (unsigned i = 0; i < STACK_WORDS; ++i) stacks[id][i] = 0;
    uint64_t *sp = &stacks[id][STACK_WORDS];
    *--sp = (uint64_t)(uintptr_t)&task_return_trap;
    *--sp = (uint64_t)(uintptr_t)&task_entry;
    for (unsigned reg = 0; reg < 6; ++reg) *--sp = 0;
    saved_sp[id] = sp;
}
void htmlk_m4_task_probe(void) {
    __asm__ volatile ("cli" ::: "memory");
    htmlk_task_model_init(&tasks);
    if (!htmlk_task_create(&tasks, 0) || !htmlk_task_create(&tasks, 1))
        fail("M4_TASK_CREATE_FAILED\n");
#ifdef HTMLK_M4_TASK_NEGATIVE_TEST
    if (htmlk_task_create(&tasks, 0) ||
        htmlk_task_create(&tasks, HTMLK_M4_MAX_TASKS) ||
        htmlk_task_run(&tasks, HTMLK_M4_MAX_TASKS) ||
        htmlk_task_all_done(&tasks))
        fail("M4_TASK_NEGATIVE_ACCEPTED\n");
    log_text("M4_TASK_NEGATIVE_REJECTED\n");
#endif
    init_stack(0);
    init_stack(1);
    for (unsigned count = 0; count < MAX_DISPATCH; ++count) {
        int next = htmlk_task_next(&tasks);
        if (next == -1) break;
        if (!htmlk_task_run(&tasks, (unsigned)next))
            fail("M4_BAD_TRANSITION\n");
        running = (unsigned)next;
        htmlk_m4_context_switch(&scheduler_sp, saved_sp[running]);
    }
    if (!htmlk_task_all_done(&tasks))
        fail("M4_SCHEDULER_STALLED\n");
#ifdef HTMLK_M4_TASK_NEGATIVE_TEST
    if (htmlk_task_run(&tasks, 0) ||
        htmlk_task_yield_state(&tasks, 1) ||
        htmlk_task_next(&tasks) != -1)
        fail("M4_TASK_RESTART_ACCEPTED\n");
    log_text("M4_TASK_RESTART_REJECTED\n");
    /* Explicit reap is the only way to reuse a completed task slot.
     * Rebuild the stack while still on the scheduler stack, not in the
     * exited task. Dispatch the new context through the same ready FIFO. */
    saved_sp[0] = 0;
    if (!htmlk_task_reap(&tasks, 0) || !htmlk_task_create(&tasks, 0))
        fail("M4_TASK_REAP_FAILED\n");
    init_stack(0);
    log_text("M4_TASK_REAP_READY\n");
    for (unsigned count = 0; count < MAX_DISPATCH; ++count) {
        int next = htmlk_task_next(&tasks);
        if (next == -1) break;
        if (next != 0 || !htmlk_task_run(&tasks, 0))
            fail("M4_TASK_REAP_DISPATCH\n");
        running = 0;
        htmlk_m4_context_switch(&scheduler_sp, saved_sp[0]);
    }
    if (!htmlk_task_all_done(&tasks) || tasks.ready.count != 0)
        fail("M4_TASK_REAP_STALLED\n");
    log_text("M4_TASK_REUSE_OK\n");
    for (unsigned id = 0; id < HTMLK_M4_MAX_TASKS; ++id) {
        saved_sp[id] = 0;
        if (!htmlk_task_reap(&tasks, id) || !htmlk_task_create(&tasks, id))
            fail("M4_MAILBOX_CREATE\n");
        init_stack(id);
    }
    mailbox_mode = true;
    for (unsigned count = 0; count < MAX_DISPATCH; ++count) {
        int next = htmlk_task_next(&tasks);
        if (next == -1) break;
        if (!htmlk_task_run(&tasks, (unsigned)next))
            fail("M4_MAILBOX_DISPATCH\n");
        running = (unsigned)next;
        htmlk_m4_context_switch(&scheduler_sp, saved_sp[running]);
    }
    if (!htmlk_task_all_done(&tasks) || tasks.ready.count != 0)
        fail("M4_MAILBOX_STALLED\n");
    mailbox_mode = false;
    log_text("M4_MAILBOX_OK\n");
#endif
    log_text("M4_TASKS_DONE\n");
}


#ifdef HTMLK_M3_JOB_WORKER
/* The caller owns an initialized, idle heap. The two fixed stack contexts
 * below run only in the opt-in heap probe, with interrupts disabled. */
void htmlk_m3_job_worker_probe(struct htmlk_heap *heap) {
    __asm__ volatile ("cli" ::: "memory");
    if (!htmlk_heap_validate(heap) || !htmlk_heap_idle(heap))
        fail("M3_JOB_WORKER_HEAP_INVALID\n");
    const uint32_t baseline = heap->frames->live;
    struct htmlk_job_queue jobs = { .pool.heap = heap };
    active_jobs = &jobs;
    htmlk_task_model_init(&tasks);
    for (unsigned id = 0; id < HTMLK_M4_MAX_TASKS; ++id) {
        if (!htmlk_task_create(&tasks, id)) fail("M3_JOB_WORKER_CREATE\n");
        init_stack(id);
    }
    for (unsigned count = 0; count < MAX_DISPATCH; ++count) {
        int next = htmlk_task_next(&tasks);
        if (next == -1) break;
        if (!htmlk_task_run(&tasks, (unsigned)next))
            fail("M3_JOB_WORKER_DISPATCH\n");
        running = (unsigned)next;
        htmlk_m4_context_switch(&scheduler_sp, saved_sp[running]);
    }
    if (!htmlk_task_all_done(&tasks) || !htmlk_jobs_valid(&jobs) ||
        jobs.ready.count || !htmlk_heap_idle(heap) ||
        heap->frames->live != baseline)
        fail("M3_JOB_WORKER_LEAK_OR_STALL\n");
    for (unsigned id = 0; id < HTMLK_M4_MAX_TASKS; ++id) {
        saved_sp[id] = 0;
        if (!htmlk_task_reap(&tasks, id)) fail("M3_JOB_WORKER_REAP\n");
    }
    active_jobs = 0;
    log_text("M3_JOB_WORKER_OK\n");
}
#endif
