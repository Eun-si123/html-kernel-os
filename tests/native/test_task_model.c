#include "task_model.h"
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

int main(void) {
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
