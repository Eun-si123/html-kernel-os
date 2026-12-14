#ifndef HTMLK_KERNEL_FIFO_H
#define HTMLK_KERNEL_FIFO_H
#include <stdbool.h>
#include <stdint.h>

#define HTMLK_FIFO_CAPACITY 8U
/* Sequential bounded FIFO. Zero initialization gives an empty queue.
 * No implicit overwrite, allocation or synchronization. */
struct htmlk_fifo {
    uint64_t items[HTMLK_FIFO_CAPACITY];
    unsigned head, count;
};
static inline bool htmlk_fifo_valid(const struct htmlk_fifo *q) {
    return q != 0 && q->head < HTMLK_FIFO_CAPACITY &&
           q->count <= HTMLK_FIFO_CAPACITY;
}
static inline unsigned htmlk_fifo_index(const struct htmlk_fifo *q, unsigned i) {
    return (q->head + i) % HTMLK_FIFO_CAPACITY;
}
static inline bool htmlk_fifo_push(struct htmlk_fifo *q, uint64_t value) {
    if (!htmlk_fifo_valid(q) || q->count == HTMLK_FIFO_CAPACITY) return false;
    q->items[htmlk_fifo_index(q, q->count)] = value;
    ++q->count;
    return true;
}
static inline bool htmlk_fifo_peek(const struct htmlk_fifo *q, uint64_t *out) {
    if (!htmlk_fifo_valid(q) || q->count == 0 || out == 0) return false;
    *out = q->items[q->head];
    return true;
}
static inline bool htmlk_fifo_pop(struct htmlk_fifo *q, uint64_t *out) {
    if (!htmlk_fifo_peek(q, out)) return false;
    q->items[q->head] = 0;
    q->head = (q->head + 1) % HTMLK_FIFO_CAPACITY;
    --q->count;
    return true;
}
/* Remove the first matching entry without changing relative FIFO order. */
static inline bool htmlk_fifo_remove(struct htmlk_fifo *q, uint64_t value) {
    if (!htmlk_fifo_valid(q)) return false;
    for (unsigned i = 0; i < q->count; ++i) {
        if (q->items[htmlk_fifo_index(q, i)] != value) continue;
        for (unsigned j = i; j + 1 < q->count; ++j)
            q->items[htmlk_fifo_index(q, j)] = q->items[htmlk_fifo_index(q, j + 1)];
        --q->count;
        q->items[htmlk_fifo_index(q, q->count)] = 0;
        return true;
    }
    return false;
}
#endif
