#include "task_model.h"

_Static_assert(HTMLK_M4_MAX_TASKS == 4U, "handle layout");
_Static_assert(HTMLK_M4_MAX_TASKS <= HTMLK_FIFO_CAPACITY, "ready capacity");
static void clear_fifo(struct htmlk_fifo *fifo) {
    for (unsigned i = 0; i < HTMLK_FIFO_CAPACITY; ++i) fifo->items[i] = 0;
    fifo->head = fifo->count = 0;
}
bool htmlk_task_model_init_capacity(struct htmlk_task_model *model, unsigned capacity) {
    if (model == 0 || capacity == 0 || capacity > HTMLK_M4_MAX_TASKS) return false;
    model->capacity = capacity;
    for (unsigned i = 0; i < HTMLK_M4_MAX_TASKS; ++i) {
        model->state[i] = HTMLK_TASK_EMPTY;
        model->generation[i] = model->joining[i] = 0;
        model->cancelled[i] = false;
        clear_fifo(&model->inbox[i]);
    }
    clear_fifo(&model->ready);
    return true;
}
void htmlk_task_model_init(struct htmlk_task_model *model) {
    (void)htmlk_task_model_init_capacity(model, HTMLK_M4_DEFAULT_TASKS);
}
static int resolve(const struct htmlk_task_model *m, uint64_t handle) {
    unsigned id = handle & 3U;
    return handle != 0 && id < m->capacity && m->state[id] != HTMLK_TASK_EMPTY &&
           m->generation[id] == (handle >> 2) ? (int)id : -1;
}
bool htmlk_task_model_valid(const struct htmlk_task_model *m) {
    if (m == 0 || m->capacity == 0 || m->capacity > HTMLK_M4_MAX_TASKS ||
        !htmlk_fifo_valid(&m->ready) || m->ready.count > m->capacity) return false;
    unsigned seen = 0, running = 0;
    for (unsigned i = 0; i < m->ready.count; ++i) {
        uint64_t id = m->ready.items[htmlk_fifo_index(&m->ready, i)];
        if (id >= m->capacity || (seen & (1U << id)) ||
            m->state[id] != HTMLK_TASK_READY) return false;
        seen |= 1U << id;
    }
    for (unsigned i = 0; i < HTMLK_M4_MAX_TASKS; ++i) {
        if (!htmlk_fifo_valid(&m->inbox[i]) ||
            m->generation[i] > HTMLK_TASK_MAX_GENERATION) return false;
        if (i >= m->capacity && (m->state[i] != HTMLK_TASK_EMPTY ||
            m->generation[i] || m->joining[i] || m->cancelled[i])) return false;
        if (m->state[i] != HTMLK_TASK_EMPTY && m->generation[i] == 0) return false;
        if (m->cancelled[i] && m->state[i] != HTMLK_TASK_DONE) return false;
        if (m->joining[i]) {
            int target = resolve(m, m->joining[i]);
            if (target < 0 || (unsigned)target == i) return false;
            if (m->state[i] == HTMLK_TASK_JOINING) {
                if (m->state[target] == HTMLK_TASK_DONE) return false;
            } else if ((m->state[i] != HTMLK_TASK_READY &&
                        m->state[i] != HTMLK_TASK_RUNNING) ||
                        m->state[target] != HTMLK_TASK_DONE) return false;
        } else if (m->state[i] == HTMLK_TASK_JOINING) return false;
        switch (m->state[i]) {
        case HTMLK_TASK_READY:
            if (!(seen & (1U << i))) return false;
            break;
        case HTMLK_TASK_RUNNING:
            if (++running > 1) return false;
            break;
        case HTMLK_TASK_EMPTY:
        case HTMLK_TASK_DONE:
        case HTMLK_TASK_WAITING:
            if (m->inbox[i].count != 0) return false;
            break;
        case HTMLK_TASK_JOINING:
            break; /* pending messages do not wake an exit waiter */
        default:
            return false;
        }
    }
    /* Detect even externally corrupted dependency cycles. */
    for (unsigned i = 0; i < m->capacity; ++i) {
        unsigned current = i, visited = 0;
        while (m->state[current] == HTMLK_TASK_JOINING) {
            if (visited & (1U << current)) return false;
            visited |= 1U << current;
            current = (unsigned)resolve(m, m->joining[current]);
        }
    }
    return true;
}
static bool no_running(const struct htmlk_task_model *m) {
    for (unsigned i = 0; i < m->capacity; ++i)
        if (m->state[i] == HTMLK_TASK_RUNNING) return false;
    return true;
}
bool htmlk_task_create(struct htmlk_task_model *m, unsigned id) {
    if (!htmlk_task_model_valid(m) || id >= m->capacity ||
        m->state[id] != HTMLK_TASK_EMPTY ||
        m->generation[id] == HTMLK_TASK_MAX_GENERATION ||
        !htmlk_fifo_push(&m->ready, id)) return false;
    ++m->generation[id];
    m->state[id] = HTMLK_TASK_READY;
    return true;
}
int htmlk_task_next(const struct htmlk_task_model *m) {
    uint64_t id;
    if (!htmlk_task_model_valid(m) || !no_running(m) ||
        !htmlk_fifo_peek(&m->ready, &id)) return -1;
    return (int)id;
}
bool htmlk_task_run(struct htmlk_task_model *m, unsigned id) {
    if (id >= HTMLK_M4_MAX_TASKS || htmlk_task_next(m) != (int)id) return false;
    uint64_t removed;
    if (!htmlk_fifo_pop(&m->ready, &removed)) return false;
    m->state[id] = HTMLK_TASK_RUNNING;
    return true;
}
bool htmlk_task_yield_state(struct htmlk_task_model *m, unsigned id) {
    if (!htmlk_task_model_valid(m) || id >= m->capacity ||
        m->state[id] != HTMLK_TASK_RUNNING || !htmlk_fifo_push(&m->ready, id))
        return false;
    m->state[id] = HTMLK_TASK_READY;
    return true;
}
static void finish(struct htmlk_task_model *m, unsigned id, bool cancelled) {
    clear_fifo(&m->inbox[id]);
    m->joining[id] = 0;
    m->cancelled[id] = cancelled;
    m->state[id] = HTMLK_TASK_DONE;
    uint64_t handle = (m->generation[id] << 2) | id;
    for (unsigned i = 0; i < m->capacity; ++i) {
        if (m->state[i] == HTMLK_TASK_JOINING && m->joining[i] == handle) {
            (void)htmlk_fifo_push(&m->ready, i);
            m->state[i] = HTMLK_TASK_READY;
        }
    }
}
bool htmlk_task_complete(struct htmlk_task_model *m, unsigned id) {
    if (!htmlk_task_model_valid(m) || id >= m->capacity ||
        m->state[id] != HTMLK_TASK_RUNNING) return false;
    finish(m, id, false);
    return true;
}
bool htmlk_task_reap(struct htmlk_task_model *m, unsigned id) {
    if (!htmlk_task_model_valid(m) || id >= m->capacity ||
        !no_running(m) || m->state[id] != HTMLK_TASK_DONE) return false;
    uint64_t handle = (m->generation[id] << 2) | id;
    for (unsigned i = 0; i < m->capacity; ++i)
        if (m->joining[i] == handle) return false;
    m->cancelled[id] = false;
    m->state[id] = HTMLK_TASK_EMPTY;
    return true;
}
bool htmlk_task_send(struct htmlk_task_model *m, unsigned from,
                     unsigned to, uint64_t value) {
    if (!htmlk_task_model_valid(m) || from >= m->capacity ||
        to >= m->capacity || from == to || m->state[from] != HTMLK_TASK_RUNNING ||
        (m->state[to] != HTMLK_TASK_READY && m->state[to] != HTMLK_TASK_WAITING &&
         m->state[to] != HTMLK_TASK_JOINING)) return false;
    if (!htmlk_fifo_push(&m->inbox[to], value)) return false;
    if (m->state[to] == HTMLK_TASK_WAITING) {
        (void)htmlk_fifo_push(&m->ready, to);
        m->state[to] = HTMLK_TASK_READY;
    }
    return true;
}
bool htmlk_task_receive(struct htmlk_task_model *m, unsigned id, uint64_t *out) {
    return htmlk_task_model_valid(m) && id < m->capacity &&
           m->state[id] == HTMLK_TASK_RUNNING && htmlk_fifo_pop(&m->inbox[id], out);
}
bool htmlk_task_wait(struct htmlk_task_model *m, unsigned id) {
    if (!htmlk_task_model_valid(m) || id >= m->capacity ||
        m->state[id] != HTMLK_TASK_RUNNING || m->inbox[id].count || m->joining[id])
        return false;
    m->state[id] = HTMLK_TASK_WAITING;
    return true;
}
uint64_t htmlk_task_handle(const struct htmlk_task_model *m, unsigned id) {
    if (!htmlk_task_model_valid(m) || id >= m->capacity || m->state[id] == HTMLK_TASK_EMPTY)
        return 0;
    return (m->generation[id] << 2) | id;
}
bool htmlk_task_send_handle(struct htmlk_task_model *m, unsigned from,
                            uint64_t target, uint64_t value) {
    if (!htmlk_task_model_valid(m)) return false;
    int to = resolve(m, target);
    return to >= 0 && htmlk_task_send(m, from, (unsigned)to, value);
}
bool htmlk_task_join(struct htmlk_task_model *m, unsigned id, uint64_t target) {
    if (!htmlk_task_model_valid(m) || id >= m->capacity ||
        m->state[id] != HTMLK_TASK_RUNNING || m->joining[id]) return false;
    int to = resolve(m, target);
    if (to < 0 || (unsigned)to == id) return false;
    unsigned current = (unsigned)to;
    while (m->state[current] == HTMLK_TASK_JOINING) {
        current = (unsigned)resolve(m, m->joining[current]);
        if (current == id) return false;
    }
    m->joining[id] = target;
    if (m->state[to] != HTMLK_TASK_DONE) m->state[id] = HTMLK_TASK_JOINING;
    return true;
}
bool htmlk_task_join_result(struct htmlk_task_model *m, unsigned id,
                            uint64_t target, bool *cancelled) {
    if (!htmlk_task_model_valid(m) || id >= m->capacity || cancelled == 0 ||
        m->state[id] != HTMLK_TASK_RUNNING || m->joining[id] != target) return false;
    int to = resolve(m, target);
    if (to < 0 || m->state[to] != HTMLK_TASK_DONE) return false;
    *cancelled = m->cancelled[to];
    m->joining[id] = 0;
    return true;
}
bool htmlk_task_cancel(struct htmlk_task_model *m, uint64_t target) {
    if (!htmlk_task_model_valid(m) || !no_running(m)) return false;
    int to = resolve(m, target);
    if (to < 0 || m->state[to] == HTMLK_TASK_DONE) return false;
    if (m->state[to] == HTMLK_TASK_READY && !htmlk_fifo_remove(&m->ready, (unsigned)to))
        return false;
    finish(m, (unsigned)to, true);
    return true;
}
enum htmlk_task_schedule_status htmlk_task_schedule(const struct htmlk_task_model *m) {
    if (!htmlk_task_model_valid(m)) return HTMLK_SCHEDULE_INVALID;
    if (!no_running(m)) return HTMLK_SCHEDULE_RUNNING;
    if (m->ready.count) return HTMLK_SCHEDULE_READY;
    for (unsigned i = 0; i < m->capacity; ++i)
        if (m->state[i] == HTMLK_TASK_WAITING || m->state[i] == HTMLK_TASK_JOINING)
            return HTMLK_SCHEDULE_STALLED;
    return HTMLK_SCHEDULE_IDLE;
}
bool htmlk_task_all_done(const struct htmlk_task_model *m) {
    if (!htmlk_task_model_valid(m)) return false;
    for (unsigned i = 0; i < m->capacity; ++i)
        if (m->state[i] != HTMLK_TASK_DONE) return false;
    return true;
}
