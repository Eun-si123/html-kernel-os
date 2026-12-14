#include "task_model.h"
#include "task_stack.h"
#include <assert.h>
#include <stdio.h>
static void mailbox_contract(void) {
    struct htmlk_task_model m;
    htmlk_task_model_init(&m);
    uint64_t value = UINT64_MAX;
    assert(!htmlk_task_wait(NULL, 0));
    assert(!htmlk_task_send(NULL, 0, 1, 1));
    assert(!htmlk_task_receive(NULL, 0, &value));
    assert(htmlk_task_create(&m, 1)); /* creation order, not numeric ID */
    assert(htmlk_task_create(&m, 0));
    assert(htmlk_task_next(&m) == 1);
    assert(htmlk_task_run(&m, 1));
    assert(!htmlk_task_receive(&m, 1, &value) && value == UINT64_MAX);
    assert(!htmlk_task_send(&m, 1, 2, 7));
    assert(!htmlk_task_send(&m, 0, 1, 7));
    assert(!htmlk_task_send(&m, 1, 1, 7));
    assert(htmlk_task_wait(&m, 1));
    assert(!htmlk_task_wait(&m, 1));
    assert(!htmlk_task_run(&m, 1));
    assert(!htmlk_task_reap(&m, 1));
    assert(htmlk_task_next(&m) == 0);
    assert(htmlk_task_run(&m, 0));
    for (unsigned i = 0; i < HTMLK_FIFO_CAPACITY; ++i)
        assert(htmlk_task_send(&m, 0, 1, i == 7 ? UINT64_MAX : i));
    assert(!htmlk_task_send(&m, 0, 1, 100));
    assert(m.ready.count == 1 && m.inbox[1].count == HTMLK_FIFO_CAPACITY);
    assert(htmlk_task_yield_state(&m, 0));
    assert(htmlk_task_run(&m, 1));
    assert(!htmlk_task_wait(&m, 1)); /* queued work must not be lost */
    assert(!htmlk_task_receive(&m, 1, NULL));
    assert(!htmlk_task_receive(&m, 0, &value));
    for (unsigned i = 0; i < HTMLK_FIFO_CAPACITY; ++i) {
        assert(htmlk_task_receive(&m, 1, &value));
        assert(value == (i == 7 ? UINT64_MAX : i));
    }
    assert(htmlk_task_send(&m, 1, 0, 123));
    assert(htmlk_task_wait(&m, 1));
    assert(htmlk_task_run(&m, 0));
    assert(htmlk_task_receive(&m, 0, &value) && value == 123);
    /* Repeated wakeups and receives wrap both FIFO heads. */
    for (unsigned i = 0; i < 32; ++i) {
        assert(htmlk_task_send(&m, 0, 1, i));
        assert(htmlk_task_wait(&m, 0));
        assert(htmlk_task_run(&m, 1));
        assert(htmlk_task_receive(&m, 1, &value) && value == i);
        assert(htmlk_task_send(&m, 1, 0, 1000 + i));
        assert(htmlk_task_wait(&m, 1));
        assert(htmlk_task_run(&m, 0));
        assert(htmlk_task_receive(&m, 0, &value) && value == 1000 + i);
        assert(htmlk_task_model_valid(&m));
    }
    /* Exit with unread messages; explicit reap/recreate has no old data. */
    assert(htmlk_task_send(&m, 0, 1, 9));
    assert(htmlk_task_yield_state(&m, 0));
    assert(htmlk_task_run(&m, 1));
    assert(htmlk_task_complete(&m, 1));
    assert(m.inbox[1].count == 0);
    for (unsigned i = 0; i < HTMLK_FIFO_CAPACITY; ++i)
        assert(m.inbox[1].items[i] == 0);
    assert(htmlk_task_run(&m, 0));
    assert(!htmlk_task_send(&m, 0, 1, 7));
    assert(!htmlk_task_reap(&m, 1));
    assert(htmlk_task_complete(&m, 0));
    assert(htmlk_task_all_done(&m));
    assert(htmlk_task_reap(&m, 1));
    assert(htmlk_task_create(&m, 1));
    assert(htmlk_task_run(&m, 1));
    value = 789;
    assert(!htmlk_task_receive(&m, 1, &value) && value == 789);
    assert(htmlk_task_wait(&m, 1));
    assert(htmlk_task_next(&m) == -1 && !htmlk_task_all_done(&m));
    /* A waiting task with a queued message violates the state invariant. */
    assert(htmlk_fifo_push(&m.inbox[1], 7));
    assert(!htmlk_task_model_valid(&m));
    assert(!htmlk_task_send(&m, 1, 0, 1));
    assert(!htmlk_task_receive(&m, 1, &value) && value == 789);
    assert(!htmlk_task_create(&m, 0));
    htmlk_task_model_init(&m);
    assert(htmlk_task_model_valid(&m));
    assert(htmlk_task_create(&m, 0));
    assert(htmlk_task_create(&m, 1));
    assert(htmlk_task_run(&m, 0));
    assert(htmlk_task_wait(&m, 0));
    assert(htmlk_task_run(&m, 1));
    assert(htmlk_task_wait(&m, 1));
    assert(htmlk_task_model_valid(&m));
    assert(htmlk_task_next(&m) == -1 && !htmlk_task_all_done(&m));
}

static void stack_contract(void) {
    _Alignas(16) uint64_t memory[64];
    struct htmlk_task_stack stack = {memory, 64};
    struct htmlk_task_stack invalid = {0};
    assert(!htmlk_stack_shape(NULL));
    assert(!htmlk_stack_shape(&invalid));
    invalid = (struct htmlk_task_stack){memory + 1, 62};
    assert(!htmlk_stack_shape(&invalid));
    invalid = (struct htmlk_task_stack){memory, 11};
    assert(!htmlk_stack_shape(&invalid));
    invalid = (struct htmlk_task_stack){memory, 63};
    assert(!htmlk_stack_shape(&invalid));
    assert(!htmlk_stack_init(&stack, 0, 2));
    assert(!htmlk_stack_init(&stack, 1, 0));
    for (unsigned i = 0; i < 64; ++i) memory[i] = UINT64_MAX;
    uint64_t *sp = htmlk_stack_init(&stack, 123, 456);
    assert(sp == memory + 56);
    assert(htmlk_stack_saved_ok(&stack, sp));
    for (unsigned i = 0; i < 4; ++i)
        assert(memory[i] == (HTMLK_STACK_GUARD ^ i));
    for (unsigned i = 4; i < 62; ++i) assert(memory[i] == 0);
    assert(memory[62] == 123 && memory[63] == 456);
    assert(htmlk_stack_saved_ok(&stack, memory + 4));
    assert(htmlk_stack_saved_ok(&stack, memory + 57));
    assert(!htmlk_stack_saved_ok(&stack, memory + 3));
    assert(!htmlk_stack_saved_ok(&stack, memory + 58));
    assert(!htmlk_stack_saved_ok(&stack, memory + 64));
    assert(!htmlk_stack_saved_ok(&stack, NULL));
    assert(!htmlk_stack_saved_ok(&stack,
             (const uint64_t *)((uintptr_t)sp + 1)));
    for (unsigned i = 0; i < HTMLK_STACK_GUARD_WORDS; ++i) {
        memory[i] ^= 1;
        assert(!htmlk_stack_saved_ok(&stack, sp));
        memory[i] ^= 1;
        assert(htmlk_stack_saved_ok(&stack, sp));
    }
    memory[10] = UINT64_MAX;
    assert(htmlk_stack_init(&stack, 456, 123) == sp);
    assert(memory[10] == 0 && memory[62] == 456 && memory[63] == 123);
}

static void lifecycle_contract(void) {
    struct htmlk_task_model m;
    bool cancelled = false;
    assert(!htmlk_task_model_init_capacity(&m, 0));
    assert(!htmlk_task_model_init_capacity(&m, 5));
    assert(htmlk_task_model_init_capacity(&m, 4));
    assert(htmlk_task_schedule(&m) == HTMLK_SCHEDULE_IDLE);
    for (unsigned i = 0; i < 4; ++i) assert(htmlk_task_create(&m, i));
    uint64_t h0 = htmlk_task_handle(&m, 0), h1 = htmlk_task_handle(&m, 1);
    uint64_t h2 = htmlk_task_handle(&m, 2), h3 = htmlk_task_handle(&m, 3);
    assert(h0 == 4 && h1 == 5 && h2 == 6 && h3 == 7);
    assert(!htmlk_task_create(&m, 4));
    assert(htmlk_task_run(&m, 0));
    assert(htmlk_task_schedule(&m) == HTMLK_SCHEDULE_RUNNING);
    assert(!htmlk_task_join(&m, 0, h0));
    assert(!htmlk_task_join(&m, 0, 0));
    assert(!htmlk_task_cancel(&m, h1));
    assert(htmlk_task_join(&m, 0, h1));
    assert(htmlk_task_run(&m, 1));
    assert(htmlk_task_send_handle(&m, 1, h0, 99));
    assert(m.state[0] == HTMLK_TASK_JOINING);
    assert(htmlk_task_join(&m, 1, h2));
    assert(htmlk_task_run(&m, 2));
    assert(!htmlk_task_join(&m, 2, h0));
    assert(htmlk_task_wait(&m, 2));
    assert(htmlk_task_run(&m, 3));
    assert(htmlk_task_join(&m, 3, h2));
    assert(htmlk_task_schedule(&m) == HTMLK_SCHEDULE_STALLED);
    assert(htmlk_task_cancel(&m, h2));
    assert(!htmlk_task_cancel(&m, h2));
    assert(!htmlk_task_reap(&m, 2));
    assert(htmlk_task_next(&m) == 1);
    assert(htmlk_task_run(&m, 1));
    assert(!htmlk_task_join_result(&m, 1, h3, &cancelled));
    assert(!htmlk_task_join_result(&m, 1, h2, NULL));
    assert(htmlk_task_join_result(&m, 1, h2, &cancelled) && cancelled);
    assert(htmlk_task_complete(&m, 1));
    assert(!htmlk_task_reap(&m, 2)); /* other waiter still owns the result */
    assert(htmlk_task_run(&m, 3));
    assert(htmlk_task_join_result(&m, 3, h2, &cancelled) && cancelled);
    assert(htmlk_task_complete(&m, 3));
    assert(htmlk_task_reap(&m, 2));
    assert(htmlk_task_create(&m, 2));
    uint64_t fresh = htmlk_task_handle(&m, 2);
    assert(fresh == 10);
    assert(!htmlk_task_cancel(&m, h2));
    assert(htmlk_task_run(&m, 0));
    assert(!htmlk_task_send_handle(&m, 0, h2, 55));
    assert(htmlk_task_send_handle(&m, 0, fresh, 55));
    assert(htmlk_task_join_result(&m, 0, h1, &cancelled) && !cancelled);
    uint64_t value = 0;
    assert(htmlk_task_receive(&m, 0, &value) && value == 99);
    assert(htmlk_task_join(&m, 0, h3)); /* already completed */
    assert(m.state[0] == HTMLK_TASK_RUNNING);
    assert(htmlk_task_join_result(&m, 0, h3, &cancelled) && !cancelled);
    assert(htmlk_task_complete(&m, 0));
    assert(htmlk_task_cancel(&m, fresh)); /* READY cancellation removes queue entry */
    assert(m.ready.count == 0 && m.inbox[2].count == 0);
    assert(htmlk_task_schedule(&m) == HTMLK_SCHEDULE_IDLE);
    assert(htmlk_task_all_done(&m));
    assert(htmlk_task_reap(&m, 2));
    m.generation[2] = HTMLK_TASK_MAX_GENERATION - 1;
    assert(htmlk_task_create(&m, 2));
    fresh = htmlk_task_handle(&m, 2);
    assert(fresh == (UINT64_MAX & ~UINT64_C(1)));
    assert(htmlk_task_cancel(&m, fresh));
    assert(htmlk_task_reap(&m, 2));
    assert(!htmlk_task_create(&m, 2));
    assert(htmlk_task_handle(&m, 2) == 0);
    assert(htmlk_task_model_valid(&m));
    assert(htmlk_task_model_init_capacity(&m, 2));
    assert(htmlk_task_create(&m, 0));
    assert(htmlk_task_create(&m, 1));
    h0 = htmlk_task_handle(&m, 0);
    h1 = htmlk_task_handle(&m, 1);
    assert(htmlk_task_run(&m, 0));
    assert(htmlk_task_join(&m, 0, h1));
    assert(htmlk_task_run(&m, 1));
    assert(htmlk_task_wait(&m, 1));
    assert(htmlk_task_cancel(&m, h0)); /* JOINING cancellation drops dependency */
    assert(htmlk_task_cancel(&m, h1));
    assert(htmlk_task_reap(&m, 1));
    assert(htmlk_task_reap(&m, 0));
    assert(htmlk_task_schedule(&m) == HTMLK_SCHEDULE_IDLE);
    assert(htmlk_task_create(&m, 0));
    assert(htmlk_task_create(&m, 1));
    assert(htmlk_task_run(&m, 0));
    assert(htmlk_task_join(&m, 0, htmlk_task_handle(&m, 1)));
    assert(htmlk_task_run(&m, 1));
    assert(htmlk_task_wait(&m, 1));
    m.state[1] = HTMLK_TASK_JOINING;
    m.joining[1] = (m.generation[0] << 2);
    assert(htmlk_task_schedule(&m) == HTMLK_SCHEDULE_INVALID);
}

int main(void) {
    lifecycle_contract();
    stack_contract();
    mailbox_contract();
    struct htmlk_task_model m;
    htmlk_task_model_init(&m);
    assert(!htmlk_task_all_done(&m));
    assert(htmlk_task_next(&m) == -1);
    assert(!htmlk_task_create(NULL, 0));
    assert(!htmlk_task_create(&m, 2));
    assert(htmlk_task_create(&m, 0));
    assert(htmlk_task_create(&m, 1));
    assert(!htmlk_task_create(&m, 0));
    assert(!htmlk_task_run(&m, 2));
    assert(htmlk_task_next(&m) == 0);
    assert(!htmlk_task_run(&m, 1));
    assert(htmlk_task_run(&m, 0));
    assert(!htmlk_task_run(&m, 0));
    assert(!htmlk_task_run(&m, 1));
    assert(htmlk_task_next(&m) == -1);
    assert(!htmlk_task_reap(&m, 0));
    assert(!htmlk_task_complete(&m, 1));
    assert(htmlk_task_yield_state(&m, 0));
    assert(!htmlk_task_yield_state(&m, 0));
    assert(htmlk_task_next(&m) == 1);
    assert(htmlk_task_run(&m, 1));
    assert(htmlk_task_complete(&m, 1));
    assert(!htmlk_task_run(&m, 1));
    assert(htmlk_task_next(&m) == 0);
    assert(htmlk_task_run(&m, 0));
    assert(htmlk_task_complete(&m, 0));
    assert(htmlk_task_all_done(&m));
    assert(htmlk_task_next(&m) == -1);
    assert(!htmlk_task_complete(&m, 0));
    assert(!htmlk_task_yield_state(&m, 0));
    assert(!htmlk_task_create(&m, 1));
    assert(htmlk_task_reap(&m, 1));
    assert(!htmlk_task_reap(&m, 1));
    assert(htmlk_task_create(&m, 1));
    assert(htmlk_task_next(&m) == 1);
    for (unsigned i = 0; i < 32; ++i) {
        assert(htmlk_task_run(&m, 1));
        assert(htmlk_task_yield_state(&m, 1));
        assert(htmlk_task_model_valid(&m));
    }
    assert(htmlk_task_run(&m, 1));
    assert(htmlk_task_complete(&m, 1));
    assert(htmlk_task_all_done(&m));
    m.ready.count = 1;
    assert(!htmlk_task_model_valid(&m));
    assert(!htmlk_task_create(&m, 0));
    assert(!htmlk_task_reap(&m, 1));
    assert(htmlk_task_next(&m) == -1);
    puts("M4 MODEL TRANSITIONS + INVALID STATES PASS");
}
