/* Host-side C11 boundary oracle for the bounded M3 kernel heap.
 * Built and run by tests/test_kernel_heap.py and scripts/test_m3_heap.py under
 * GCC UBSan/ASan -O0 and -O3. The arena is a real 16 x 4KiB page-aligned host
 * block, so the allocator walks genuine memory through the same HHDM arithmetic
 * the native probe uses (HHDM base 0 == direct pointer).
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include "frame_owner.h"
#include "kernel_heap.h"
#include "kernel_heap_selftest.h"
#include "page_pool.h"

#define CHECK(value) do { \
    if (!(value)) { \
        (void)fprintf(stderr, "kernel heap check failed at line %d: %s\n", \
                      __LINE__, #value); \
        return 1; \
    } \
} while (0)

#define ARENA_BYTES (HTMLK_PAGE_SIZE * HTMLK_POOL_PAGES)

/* The deterministic stress loop is a fixed 4000 steps in CI; a larger value can
 * be supplied with -DSTRESS_STEPS for deeper local soak runs. */
#ifndef STRESS_STEPS
#define STRESS_STEPS 4000
#endif
#ifndef STRESS_SEED
#define STRESS_SEED UINT64_C(0x123456789ABCDEF0)
#endif

/* Documented on-block header words: magic, block_size, payload_size,
 * payload_offset, align, flags, checksum, reserved. These helpers read the
 * header of a block allocated with alignment <= 16, where the payload starts
 * exactly HTMLK_HEAP_HEADER_SIZE bytes after the block. */
static uint64_t header_word(const void *payload, unsigned index) {
    const volatile uint64_t *header = (const volatile uint64_t *)
        ((const unsigned char *)payload - HTMLK_HEAP_HEADER_SIZE);
    return header[index];
}

static uint64_t block_size_of(const void *payload) {
    return header_word(payload, 1);
}

static unsigned char *block_of(const void *payload) {
    return (unsigned char *)payload - HTMLK_HEAP_HEADER_SIZE;
}

static unsigned char *tail_of(const void *payload) {
    return block_of(payload) + block_size_of(payload) - HTMLK_HEAP_TAIL_SIZE;
}

static void fill(unsigned char *bytes, uint64_t size, unsigned char value) {
    for (uint64_t i = 0; i < size; ++i) bytes[i] = value;
}

static int all_bytes(const unsigned char *bytes, uint64_t size,
                     unsigned char value) {
    for (uint64_t i = 0; i < size; ++i) {
        if (bytes[i] != value) return 0;
    }
    return 1;
}

static int setup(unsigned char *arena, struct htmlk_page_pool *pool,
                 struct htmlk_frame_registry *registry,
                 struct htmlk_heap *heap) {
    const uint64_t base = (uint64_t)(uintptr_t)arena;
    pool->first_phys = base;
    pool->next_phys = base;
    pool->end_phys = base + ARENA_BYTES;
    if (!htmlk_frames_init(registry, pool)) return 0;
    return htmlk_heap_init(heap, registry, 0);
}

int main(void) {
    unsigned char *arena = aligned_alloc(HTMLK_PAGE_SIZE, ARENA_BYTES);
    if (arena == NULL) {
        (void)fprintf(stderr, "arena allocation failed\n");
        return 1;
    }
    struct htmlk_page_pool pool = {0};
    struct htmlk_frame_registry registry = {0};
    struct htmlk_heap heap = {0};

    /* --- initialization is fail-closed -------------------------------- */
    CHECK(!htmlk_heap_init(0, &registry, 0));
    CHECK(setup(arena, &pool, &registry, &heap));
    {
        /* A failed initialization never leaves a half-built arena behind. */
        struct htmlk_heap bogus = {0};
        CHECK(!htmlk_heap_init(&bogus, 0, 0));
        CHECK(bogus.frames == 0 && bogus.frame_count == 0);
    }
    {
        struct htmlk_frame_registry claimed = {0};
        struct htmlk_heap rejected = {0};
        uint64_t frame = 0;
        CHECK(htmlk_frames_init(&claimed, &pool));
        CHECK(htmlk_frame_claim(&claimed, HTMLK_FRAME_DATA, &frame));
        CHECK(!htmlk_heap_init(&rejected, &claimed, 0)); /* not a clean registry */
        CHECK(htmlk_frame_release(&claimed, HTMLK_FRAME_DATA, frame));
        CHECK(!htmlk_heap_init(&rejected, &claimed, 8)); /* misaligned HHDM */
        CHECK(rejected.frames == 0 && rejected.frame_count == 0);
    }
    CHECK(htmlk_heap_frame_count(&heap) == 0);
    CHECK(htmlk_heap_live_blocks(&heap) == 0);
    CHECK(htmlk_heap_idle(&heap));
    CHECK(htmlk_heap_validate(&heap));

    /* --- rejected requests claim no frame ----------------------------- */
    CHECK(htmlk_kalloc(&heap, 0, 16) == 0);
    CHECK(htmlk_kalloc(&heap, HTMLK_HEAP_MAX_PAYLOAD + 1, 16) == 0);
    CHECK(htmlk_kalloc(&heap, UINT64_MAX, 16) == 0);
    CHECK(htmlk_kalloc(&heap, 32, 0) == 0);
    CHECK(htmlk_kalloc(&heap, 32, 3) == 0);
    CHECK(htmlk_kalloc(&heap, 32, HTMLK_HEAP_MAX_ALIGN * 2) == 0);
    CHECK(htmlk_kalloc(0, 32, 16) == 0);
    CHECK(htmlk_kalloc(&heap, 32, 24) == 0); /* not a power of two */
    CHECK(htmlk_heap_frame_count(&heap) == 0);
    CHECK(htmlk_heap_idle(&heap));

    /* --- real allocation, write/read, exact release ------------------- */
    {
        unsigned char *a = htmlk_kalloc(&heap, 64, 16);
        CHECK(a != 0);
        CHECK(((uintptr_t)a & 15) == 0);
        CHECK(htmlk_heap_frame_count(&heap) == 1);
        CHECK(htmlk_heap_live_blocks(&heap) == 1);
        CHECK(htmlk_heap_live_payload(&heap) == 64);
        CHECK(all_bytes(a, 64, 0)); /* fresh payload is zeroed */
        fill(a, 64, 0xA5);
        CHECK(all_bytes(a, 64, 0xA5));
        CHECK(header_word(a, 0) == HTMLK_HEAP_BLOCK_MAGIC);
        CHECK(header_word(a, 5) == HTMLK_HEAP_FLAG_USED);
        CHECK(htmlk_heap_validate(&heap));
        /* misaligned/interior/NULL/outside pointers are rejected */
        CHECK(!htmlk_kfree(&heap, a + 1));
        CHECK(!htmlk_kfree(&heap, a + 16));
        CHECK(!htmlk_kfree(&heap, (void *)(uintptr_t)(arena + 8)));
        CHECK(!htmlk_kfree(&heap, 0));
        CHECK(!htmlk_kfree(&heap, (void *)(uintptr_t)(arena + ARENA_BYTES)));
        CHECK(!htmlk_kfree(0, a));
        CHECK(htmlk_heap_live_blocks(&heap) == 1);
        CHECK(htmlk_kfree(&heap, a));
        CHECK(htmlk_heap_live_blocks(&heap) == 0);
        CHECK(htmlk_heap_frame_count(&heap) == 0);
        CHECK(registry.live == 0);
        CHECK(htmlk_heap_idle(&heap));
        /* double free of an already returned block is rejected */
        CHECK(!htmlk_kfree(&heap, a));
        CHECK(htmlk_heap_validate(&heap));
    }

    /* --- every supported alignment, and real in-frame reuse ----------- */
    {
        const uint64_t aligns[] = {1, 2, 4, 8, 16, 32, 64, 128, 256,
                                   512, 1024, 2048};
        for (unsigned i = 0; i < sizeof(aligns) / sizeof(aligns[0]); ++i) {
            const uint64_t align = aligns[i];
            unsigned char *block = htmlk_kalloc(&heap, 100, align);
            CHECK(block != 0);
            CHECK(((uintptr_t)block & (align - 1)) == 0);
            CHECK(htmlk_heap_validate(&heap));
            fill(block, 100, 0x5A);
            CHECK(all_bytes(block, 100, 0x5A));
            CHECK(htmlk_kfree(&heap, block));
            CHECK(htmlk_heap_idle(&heap));
        }
        unsigned char *first = htmlk_kalloc(&heap, 100, 16);
        CHECK(first != 0);
        fill(first, 100, 0xCC);
        CHECK(htmlk_kfree(&heap, first));
        unsigned char *again = htmlk_kalloc(&heap, 100, 16);
        CHECK(again == first);          /* deterministic first fit reuse */
        CHECK(all_bytes(again, 100, 0)); /* no stale owner data */
        CHECK(htmlk_heap_frame_count(&heap) == 1);
        CHECK(htmlk_kfree(&heap, again));
        CHECK(htmlk_heap_idle(&heap));
    }

    /* --- coalescing: next-block merge makes a larger request fit ------ */
    {
        unsigned char *a = htmlk_kalloc(&heap, 300, 16);
        unsigned char *b = htmlk_kalloc(&heap, 300, 16);
        unsigned char *c = htmlk_kalloc(&heap, 300, 16);
        CHECK(a != 0 && b != 0 && c != 0);
        CHECK(htmlk_heap_frame_count(&heap) == 1);
        CHECK(htmlk_kfree(&heap, b));
        CHECK(htmlk_heap_validate(&heap));
        CHECK(htmlk_kfree(&heap, c));
        CHECK(htmlk_heap_validate(&heap));
        unsigned char *merged = htmlk_kalloc(&heap, 640, 16);
        CHECK(merged != 0);
        CHECK(merged == b); /* the merged b+c region serves the new block */
        CHECK(htmlk_heap_frame_count(&heap) == 1);
        fill(merged, 640, 0x11);
        CHECK(htmlk_kfree(&heap, merged));
        CHECK(htmlk_kfree(&heap, a));
        CHECK(htmlk_heap_idle(&heap));
        CHECK(registry.live == 0);
    }
    /* --- coalescing: previous-block merge ----------------------------- */
    {
        unsigned char *a = htmlk_kalloc(&heap, 400, 16);
        unsigned char *b = htmlk_kalloc(&heap, 400, 16);
        CHECK(a != 0 && b != 0);
        CHECK(htmlk_kfree(&heap, b)); /* free the later block first */
        CHECK(htmlk_kfree(&heap, a)); /* then merge backwards */
        CHECK(htmlk_heap_idle(&heap));
        unsigned char *big = htmlk_kalloc(&heap, 900, 16);
        CHECK(big != 0); /* needs the whole coalesced frame */
        CHECK(htmlk_heap_frame_count(&heap) == 1);
        CHECK(htmlk_kfree(&heap, big));
        CHECK(htmlk_heap_idle(&heap));
    }

    /* --- header magic, header checksum and tail canary corruption ----- */
    {
        unsigned char *a = htmlk_kalloc(&heap, 64, 16);
        unsigned char *b = htmlk_kalloc(&heap, 64, 16);
        unsigned char *c = htmlk_kalloc(&heap, 64, 16);
        CHECK(a != 0 && b != 0 && c != 0);
        volatile uint64_t *header = (volatile uint64_t *)block_of(a);
        const uint64_t saved_magic = header[0];
        header[0] = 0;
        CHECK(!htmlk_kfree(&heap, a));
        CHECK(!htmlk_heap_validate(&heap));
        header[0] = saved_magic;
        CHECK(htmlk_heap_validate(&heap));

        const uint64_t saved_checksum = header[6];
        header[6] = saved_checksum ^ UINT64_C(0xFF);
        CHECK(!htmlk_kfree(&heap, a));
        CHECK(!htmlk_heap_validate(&heap));
        header[6] = saved_checksum;
        CHECK(htmlk_heap_validate(&heap));

        volatile unsigned char *tail = tail_of(a);
        const unsigned char saved_tail = *tail;
        *tail ^= 0x7F;
        CHECK(!htmlk_kfree(&heap, a));
        CHECK(!htmlk_heap_validate(&heap));
        *tail = saved_tail;
        CHECK(htmlk_heap_validate(&heap));

        CHECK(htmlk_kfree(&heap, a));
        CHECK(htmlk_kfree(&heap, b));
        CHECK(htmlk_kfree(&heap, c));
        CHECK(htmlk_heap_idle(&heap));
    }

    /* --- maximum payload, per-frame OOM and a leak-free drain --------- */
    {
        unsigned char *max = htmlk_kalloc(&heap, HTMLK_HEAP_MAX_PAYLOAD, 16);
        CHECK(max != 0);
        CHECK(htmlk_heap_frame_count(&heap) == 1);
        fill(max, HTMLK_HEAP_MAX_PAYLOAD, 0x77);
        CHECK(htmlk_kfree(&heap, max));
        CHECK(htmlk_heap_idle(&heap));

        unsigned char *blocks[HTMLK_HEAP_MAX_FRAMES + 1];
        unsigned count = 0;
        for (;;) {
            unsigned char *next = htmlk_kalloc(&heap, 4000, 16);
            if (next == 0) break;
            CHECK(count < HTMLK_HEAP_MAX_FRAMES + 1);
            blocks[count++] = next;
            fill(next, 4000, (unsigned char)(0x30 + count));
            CHECK(htmlk_heap_validate(&heap));
        }
        CHECK(count == HTMLK_HEAP_MAX_FRAMES);
        CHECK(htmlk_heap_frame_count(&heap) == HTMLK_HEAP_MAX_FRAMES);
        CHECK(registry.live == HTMLK_HEAP_MAX_FRAMES);
        for (unsigned i = 0; i < count; ++i) {
            CHECK(htmlk_kfree(&heap, blocks[count - 1 - i]));
            CHECK(htmlk_heap_validate(&heap));
        }
        CHECK(htmlk_heap_frame_count(&heap) == 0);
        CHECK(htmlk_heap_live_blocks(&heap) == 0);
        CHECK(htmlk_heap_live_payload(&heap) == 0);
        CHECK(registry.live == 0);
        CHECK(htmlk_heap_idle(&heap));
        /* the frame registry is fully reusable after the drain */
        unsigned char *last = htmlk_kalloc(&heap, 128, 16);
        CHECK(last != 0);
        CHECK(htmlk_kfree(&heap, last));
        CHECK(htmlk_heap_idle(&heap));
    }

    /* --- deterministic pseudo-random alloc/free stress ----------------- */
    {
        enum { SLOTS = 8 };
        unsigned char *slots[SLOTS] = {0};
        uint64_t sizes[SLOTS] = {0};
        uint64_t state = STRESS_SEED;
        for (unsigned step = 0; step < STRESS_STEPS; ++step) {
            state = state * UINT64_C(6364136223846793005) +
                    UINT64_C(1442695040888963407);
            const unsigned index = (unsigned)((state >> 33) % SLOTS);
            if (slots[index] != 0) {
                CHECK(all_bytes(slots[index], sizes[index],
                                (unsigned char)(0x40 + index)));
                CHECK(htmlk_kfree(&heap, slots[index]));
                slots[index] = 0;
                sizes[index] = 0;
            } else {
                const uint64_t size = 8 + ((state >> 20) % 2400);
                const uint64_t align = UINT64_C(1) << ((state >> 12) % 8);
                unsigned char *block = htmlk_kalloc(&heap, size, align);
                if (block == 0) continue; /* registry exhaustion is allowed */
                CHECK(((uintptr_t)block & (align - 1)) == 0);
                fill(block, size, (unsigned char)(0x40 + index));
                slots[index] = block;
                sizes[index] = size;
            }
            CHECK(htmlk_heap_validate(&heap));
        }
        for (unsigned i = 0; i < SLOTS; ++i) {
            if (slots[i] != 0) CHECK(htmlk_kfree(&heap, slots[i]));
        }
        CHECK(htmlk_heap_idle(&heap));
        CHECK(registry.live == 0);
    }

    /* --- the exact native-probe scenario over the same arena --------- */
    {
        struct htmlk_page_pool probe_pool = {0};
        struct htmlk_frame_registry probe_registry = {0};
        struct htmlk_heap probe_heap = {0};
        const char *failure;
        CHECK(setup(arena, &probe_pool, &probe_registry, &probe_heap));
        failure = htmlk_kernel_heap_selftest(&probe_heap, 0);
        if (failure != 0) {
            (void)fprintf(stderr, "kernel heap selftest: %s", failure);
            return 1;
        }
        CHECK(probe_heap.frame_count == 0);
        CHECK(probe_registry.live == 0);
        CHECK(htmlk_heap_idle(&probe_heap));
    }

    free(arena);
    (void)puts("M3 KERNEL HEAP HOST CONTRACT PASS");
    return 0;
}
