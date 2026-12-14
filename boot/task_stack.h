#ifndef HTMLK_TASK_STACK_H
#define HTMLK_TASK_STACK_H
#include <stdbool.h>
#include <stdint.h>

#define HTMLK_STACK_GUARD_WORDS 4U
#define HTMLK_STACK_INITIAL_WORDS 8U
#define HTMLK_STACK_SAVED_WORDS 7U
#define HTMLK_STACK_GUARD UINT64_C(0x48544d4c4b53544b)

/* Trusted backing memory, exclusively owned until the scheduler retires the
 * task. This is a software boundary check, not a hardware guard page. */
struct htmlk_task_stack {
    uint64_t *base;
    unsigned words;
};

static inline bool htmlk_stack_shape(const struct htmlk_task_stack *s) {
    return s != 0 && s->base != 0 && ((uintptr_t)s->base & 15U) == 0 &&
           s->words >= HTMLK_STACK_GUARD_WORDS + HTMLK_STACK_INITIAL_WORDS &&
           (s->words & 1U) == 0 &&
           (uintptr_t)s->base <= UINTPTR_MAX - (uint64_t)s->words * sizeof(uint64_t);
}
static inline bool htmlk_stack_guard_ok(const struct htmlk_task_stack *s) {
    if (!htmlk_stack_shape(s)) return false;
    for (unsigned i = 0; i < HTMLK_STACK_GUARD_WORDS; ++i)
        if (s->base[i] != (HTMLK_STACK_GUARD ^ i)) return false;
    return true;
}
static inline bool htmlk_stack_saved_ok(const struct htmlk_task_stack *s,
                                         const uint64_t *saved) {
    if (!htmlk_stack_guard_ok(s) || saved == 0) return false;
    uintptr_t sp = (uintptr_t)saved;
    uintptr_t base = (uintptr_t)s->base;
    return (sp & 7U) == 0 &&
           sp >= base + HTMLK_STACK_GUARD_WORDS * sizeof(uint64_t) &&
           sp <= base + (s->words - HTMLK_STACK_SAVED_WORDS) * sizeof(uint64_t);
}
static inline uint64_t *htmlk_stack_init(const struct htmlk_task_stack *s,
                                          uintptr_t entry, uintptr_t trap) {
    if (!htmlk_stack_shape(s) || !entry || !trap) return 0;
    for (unsigned i = 0; i < s->words; ++i) s->base[i] = 0;
    for (unsigned i = 0; i < HTMLK_STACK_GUARD_WORDS; ++i)
        s->base[i] = HTMLK_STACK_GUARD ^ i;
    uint64_t *sp = s->base + s->words;
    *--sp = trap;
    *--sp = entry;
    for (unsigned i = 0; i < 6; ++i) *--sp = 0;
    return sp;
}
#endif
