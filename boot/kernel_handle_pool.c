#include "kernel_handle_pool.h"

static const struct htmlk_handle_slot *resolve(
    const struct htmlk_handle_pool *pool, uint64_t handle) {
    if (pool == 0 || pool->heap == 0 || handle == 0) return 0;
    const struct htmlk_handle_slot *slot = &pool->slots[handle & 7U];
    if (slot->payload == 0 || slot->generation == 0 ||
        slot->generation != (handle >> 3)) return 0;
    return slot;
}

uint64_t htmlk_handle_alloc(struct htmlk_handle_pool *pool, uint64_t value) {
    if (pool == 0 || pool->heap == 0 || !htmlk_heap_validate(pool->heap)) return 0;
    for (unsigned i = 0; i < HTMLK_HANDLE_SLOTS; ++i) {
        struct htmlk_handle_slot *slot = &pool->slots[i];
        if (slot->payload != 0 ||
            slot->generation >= HTMLK_HANDLE_MAX_GENERATION) continue;
        uint64_t *payload = htmlk_kalloc(pool->heap, sizeof(*payload), 8);
        if (payload == 0) return 0;
        *payload = value;
        slot->payload = payload;
        ++slot->generation;
        return (slot->generation << 3) | i;
    }
    return 0;
}

bool htmlk_handle_read(const struct htmlk_handle_pool *pool,
                       uint64_t handle, uint64_t *out) {
    const struct htmlk_handle_slot *slot = resolve(pool, handle);
    if (slot == 0 || out == 0 || !htmlk_heap_validate(pool->heap)) return false;
    *out = *slot->payload;
    return true;
}

bool htmlk_handle_write(struct htmlk_handle_pool *pool,
                        uint64_t handle, uint64_t value) {
    const struct htmlk_handle_slot *slot = resolve(pool, handle);
    if (slot == 0 || !htmlk_heap_validate(pool->heap)) return false;
    *slot->payload = value;
    return true;
}

bool htmlk_handle_free(struct htmlk_handle_pool *pool, uint64_t handle) {
    if (resolve(pool, handle) == 0 || !htmlk_heap_validate(pool->heap)) return false;
    struct htmlk_handle_slot *slot = &pool->slots[handle & 7U];
    if (!htmlk_kfree(pool->heap, slot->payload)) return false;
    slot->payload = 0;
    return true;
}
