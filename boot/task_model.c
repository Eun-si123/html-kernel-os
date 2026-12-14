#include "task_model.h"

static void clear_fifo(struct htmlk_fifo *fifo) {
    for (unsigned i = 0; i < HTMLK_FIFO_CAPACITY; ++i) fifo->items[i] = 0;
    fifo->head = fifo->count = 0;
}
void htmlk_task_model_init(struct htmlk_task_model *model) {
    if (model == 0) return;
    for (unsigned i = 0; i < HTMLK_M4_MAX_TASKS; ++i) {
        model->state[i] = HTMLK_TASK_EMPTY;
        clear_fifo(&model->inbox[i]);
    }
    clear_fifo(&model->ready);
}
bool htmlk_task_model_valid(const struct htmlk_task_model *model) {
    if (model == 0 || !htmlk_fifo_valid(&model->ready) ||
        model->ready.count > HTMLK_M4_MAX_TASKS) return false;
    unsigned seen = 0, running = 0;
    for (unsigned i = 0; i < model->ready.count; ++i) {
        uint64_t id = model->ready.items[htmlk_fifo_index(&model->ready, i)];
        if (id >= HTMLK_M4_MAX_TASKS || (seen & (1U << id)) ||
            model->state[id] != HTMLK_TASK_READY) return false;
        seen |= 1U << id;
    }
    for (unsigned i = 0; i < HTMLK_M4_MAX_TASKS; ++i) {
        if (!htmlk_fifo_valid(&model->inbox[i])) return false;
        switch (model->state[i]) {
        case HTMLK_TASK_READY:
            if (!(seen & (1U << i))) return false;
            break;
        case HTMLK_TASK_RUNNING:
            if (++running > 1) return false;
            break;
        case HTMLK_TASK_EMPTY:
        case HTMLK_TASK_DONE:
        case HTMLK_TASK_WAITING:
            if (model->inbox[i].count != 0) return false;
            break;
        default:
            return false;
        }
    }
    return true;
}
static bool no_running(const struct htmlk_task_model *model) {
    for (unsigned i = 0; i < HTMLK_M4_MAX_TASKS; ++i)
        if (model->state[i] == HTMLK_TASK_RUNNING) return false;
    return true;
}
bool htmlk_task_create(struct htmlk_task_model *model, unsigned id) {
    if (!htmlk_task_model_valid(model) || id >= HTMLK_M4_MAX_TASKS ||
        model->state[id] != HTMLK_TASK_EMPTY ||
        !htmlk_fifo_push(&model->ready, id)) return false;
    model->state[id] = HTMLK_TASK_READY;
    return true;
}
int htmlk_task_next(const struct htmlk_task_model *model) {
    uint64_t id;
    if (!htmlk_task_model_valid(model) || !no_running(model) ||
        !htmlk_fifo_peek(&model->ready, &id)) return -1;
    return (int)id;
}
bool htmlk_task_run(struct htmlk_task_model *model, unsigned id) {
    if (id >= HTMLK_M4_MAX_TASKS || htmlk_task_next(model) != (int)id)
        return false;
    uint64_t removed;
    if (!htmlk_fifo_pop(&model->ready, &removed)) return false;
    model->state[id] = HTMLK_TASK_RUNNING;
    return true;
}
bool htmlk_task_yield_state(struct htmlk_task_model *model, unsigned id) {
    if (!htmlk_task_model_valid(model) || id >= HTMLK_M4_MAX_TASKS ||
        model->state[id] != HTMLK_TASK_RUNNING ||
        !htmlk_fifo_push(&model->ready, id)) return false;
    model->state[id] = HTMLK_TASK_READY;
    return true;
}
bool htmlk_task_complete(struct htmlk_task_model *model, unsigned id) {
    if (!htmlk_task_model_valid(model) || id >= HTMLK_M4_MAX_TASKS ||
        model->state[id] != HTMLK_TASK_RUNNING) return false;
    clear_fifo(&model->inbox[id]);
    model->state[id] = HTMLK_TASK_DONE;
    return true;
}
bool htmlk_task_reap(struct htmlk_task_model *model, unsigned id) {
    if (!htmlk_task_model_valid(model) || id >= HTMLK_M4_MAX_TASKS ||
        !no_running(model) || model->state[id] != HTMLK_TASK_DONE) return false;
    model->state[id] = HTMLK_TASK_EMPTY;
    return true;
}
bool htmlk_task_send(struct htmlk_task_model *model, unsigned from,
                     unsigned to, uint64_t value) {
    if (!htmlk_task_model_valid(model) || from >= HTMLK_M4_MAX_TASKS ||
        to >= HTMLK_M4_MAX_TASKS || from == to ||
        model->state[from] != HTMLK_TASK_RUNNING ||
        (model->state[to] != HTMLK_TASK_READY &&
         model->state[to] != HTMLK_TASK_WAITING)) return false;
    if (!htmlk_fifo_push(&model->inbox[to], value)) return false;
    if (model->state[to] == HTMLK_TASK_WAITING) {
        /* The valid model has one running task and a distinct waiting
         * recipient, hence at least one free ready-queue entry. */
        (void)htmlk_fifo_push(&model->ready, to);
        model->state[to] = HTMLK_TASK_READY;
    }
    return true;
}
bool htmlk_task_receive(struct htmlk_task_model *model, unsigned id, uint64_t *out) {
    return htmlk_task_model_valid(model) && id < HTMLK_M4_MAX_TASKS &&
           model->state[id] == HTMLK_TASK_RUNNING &&
           htmlk_fifo_pop(&model->inbox[id], out);
}
bool htmlk_task_wait(struct htmlk_task_model *model, unsigned id) {
    if (!htmlk_task_model_valid(model) || id >= HTMLK_M4_MAX_TASKS ||
        model->state[id] != HTMLK_TASK_RUNNING ||
        model->inbox[id].count != 0) return false;
    model->state[id] = HTMLK_TASK_WAITING;
    return true;
}
bool htmlk_task_all_done(const struct htmlk_task_model *model) {
    if (!htmlk_task_model_valid(model)) return false;
    for (unsigned i = 0; i < HTMLK_M4_MAX_TASKS; ++i)
        if (model->state[i] != HTMLK_TASK_DONE) return false;
    return true;
}
