/* M3 bounded kernel heap scenario, shared by host sanitizer tests and the
 * native QEMU probe. No IO, no libc: the caller supplies the reporter.
 *
 * Every payload written here is a real block inside an owned frame. In the
 * native probe the frame addresses come from the Limine HHDM (or, with a
 * kernel virtual window, from the window's page table entries), so these writes
 * and reads are genuine guest RAM accesses; on the host the same code runs over
 * a page-aligned arena with a direct (base 0) view.
 */
#include "kernel_heap_selftest.h"

#include "kernel_vm.h"
#include "kernel_handle_pool.h"
#include "kernel_job_queue.h"

#define REQUIRE(condition, marker) do { \
    if (!(condition)) return marker; \
} while (0)

#define REPORT(marker) do { \
    if (reporter != 0) reporter(marker); \
} while (0)

static uint64_t heap_frame_base(const struct htmlk_heap *heap, uint32_t index) {
    return heap->vm != 0 ? heap->va[index]
                         : heap->hhdm + heap->phys[index];
}

static bool inside_owned_frame(const struct htmlk_heap *heap,
                               uint64_t address) {
    for (uint32_t i = 0; i < heap->frame_count; ++i) {
        const uint64_t base = heap_frame_base(heap, i);
        if (address >= base && address - base < HTMLK_PAGE_SIZE) return true;
    }
    return false;
}

/* Frames this heap can still claim: the smaller of its own bound and what the
 * registry has left. A window-backed heap starts with its page-table frames
 * already claimed, so the same scenario drains 16 frames on the host and 12 in
 * the guest instead of hard-coding either number. */
static uint32_t heap_capacity(const struct htmlk_heap *heap) {
    const uint32_t free_frames = (uint32_t)(HTMLK_POOL_PAGES - heap->frames->live);
    return free_frames > HTMLK_HEAP_MAX_FRAMES ? HTMLK_HEAP_MAX_FRAMES
                                               : free_frames;
}

static const char *check_zeroed(const uint64_t *payload, uint64_t words) {
    const volatile uint64_t *value =
        (const volatile uint64_t *)(uintptr_t)payload;
    for (uint64_t i = 0; i < words; ++i) {
        if (value[i] != 0) return "M3_HEAP_PAYLOAD_NOT_ZERO\n";
    }
    return 0;
}

static const char *check_pattern(const uint64_t *payload, uint64_t words,
                                 uint64_t base) {
    const volatile uint64_t *value =
        (const volatile uint64_t *)(uintptr_t)payload;
    for (uint64_t i = 0; i < words; ++i) {
        if (value[i] != base + i) return "M3_HEAP_READBACK_FAILED\n";
    }
    return 0;
}

static void write_pattern(uint64_t *payload, uint64_t words, uint64_t base) {
    volatile uint64_t *value = (volatile uint64_t *)(uintptr_t)payload;
    for (uint64_t i = 0; i < words; ++i) value[i] = base + i;
}

static const char *phase_alloc_readback(struct htmlk_heap *heap) {
    uint64_t *first = htmlk_kalloc(heap, 96, 16);
    const char *error;
    REQUIRE(first != 0, "M3_HEAP_ALLOC_NULL\n");
    const uint64_t address = (uint64_t)(uintptr_t)first;
    REQUIRE((address & 15) == 0, "M3_HEAP_ALLOC_MISALIGNED\n");
    REQUIRE(inside_owned_frame(heap, address), "M3_HEAP_ALLOC_OUTSIDE\n");
    REQUIRE(htmlk_heap_frame_count(heap) == 1, "M3_HEAP_ALLOC_FRAMES\n");
    REQUIRE(htmlk_heap_live_blocks(heap) == 1, "M3_HEAP_ACCOUNTING\n");
    REQUIRE(htmlk_heap_live_payload(heap) == 96, "M3_HEAP_ACCOUNTING\n");
    error = check_zeroed(first, 12);
    REQUIRE(error == 0, error);
    write_pattern(first, 12, UINT64_C(0x4D33484541500000));
    error = check_pattern(first, 12, UINT64_C(0x4D33484541500000));
    REQUIRE(error == 0, error);
    REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_VALIDATE_FAILED\n");
    REQUIRE(htmlk_kfree(heap, first), "M3_HEAP_FREE_FAILED\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_FRAME_LEAK\n");
    return 0;
}

static const char *phase_alignment(struct htmlk_heap *heap) {
    const uint64_t aligns[] = {1, 8, 16, 64, 256, 1024, 2048};
    for (unsigned i = 0; i < sizeof(aligns) / sizeof(aligns[0]); ++i) {
        uint64_t *block = htmlk_kalloc(heap, 64, aligns[i]);
        REQUIRE(block != 0, "M3_HEAP_ALIGN_ALLOC_NULL\n");
        REQUIRE(((uint64_t)(uintptr_t)block & (aligns[i] - 1)) == 0,
                "M3_HEAP_ALIGN_MISMATCH\n");
        write_pattern(block, 8, UINT64_C(0x4D33414C49474E00) + i);
        const char *error = check_pattern(
            block, 8, UINT64_C(0x4D33414C49474E00) + i);
        REQUIRE(error == 0, error);
        REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_ALIGN_VALIDATE\n");
        REQUIRE(htmlk_kfree(heap, block), "M3_HEAP_ALIGN_FREE\n");
        REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_ALIGN_LEAK\n");
    }
    return 0;
}

static const char *phase_reuse(struct htmlk_heap *heap) {
    uint64_t *block = htmlk_kalloc(heap, 200, 16);
    REQUIRE(block != 0, "M3_HEAP_REUSE_ALLOC\n");
    write_pattern(block, 25, UINT64_C(0x4D33524555534500));
    REQUIRE(htmlk_kfree(heap, block), "M3_HEAP_REUSE_FREE\n");
    uint64_t *again = htmlk_kalloc(heap, 200, 16);
    REQUIRE(again == block, "M3_HEAP_REUSE_ADDRESS_CHANGED\n");
    const char *error = check_zeroed(again, 25);
    REQUIRE(error == 0, error);
    REQUIRE(htmlk_heap_frame_count(heap) == 1, "M3_HEAP_REUSE_NEW_FRAME\n");
    REQUIRE(htmlk_kfree(heap, again), "M3_HEAP_REUSE_FREE2\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_REUSE_LEAK\n");
    return 0;
}

static const char *phase_coalesce(struct htmlk_heap *heap) {
    uint64_t *low = htmlk_kalloc(heap, 300, 16);
    uint64_t *mid = htmlk_kalloc(heap, 300, 16);
    uint64_t *high = htmlk_kalloc(heap, 300, 16);
    REQUIRE(low != 0 && mid != 0 && high != 0, "M3_HEAP_MERGE_ALLOC\n");
    REQUIRE(htmlk_heap_frame_count(heap) == 1, "M3_HEAP_MERGE_FRAMES\n");
    REQUIRE(htmlk_kfree(heap, mid), "M3_HEAP_MERGE_FREE\n");
    REQUIRE(htmlk_kfree(heap, high), "M3_HEAP_MERGE_FREE\n");
    REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_MERGE_VALIDATE\n");
    uint64_t *merged = htmlk_kalloc(heap, 640, 16);
    REQUIRE(merged == mid, "M3_HEAP_MERGE_NOT_REUSED\n");
    REQUIRE(htmlk_heap_frame_count(heap) == 1, "M3_HEAP_MERGE_NEW_FRAME\n");
    write_pattern(merged, 80, UINT64_C(0x4D334D4552474500));
    const char *error = check_pattern(merged, 80, UINT64_C(0x4D334D4552474500));
    REQUIRE(error == 0, error);
    REQUIRE(htmlk_kfree(heap, merged), "M3_HEAP_MERGE_DRAIN\n");
    REQUIRE(htmlk_kfree(heap, low), "M3_HEAP_MERGE_DRAIN\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_MERGE_LEAK\n");
    return 0;
}

static const char *phase_corruption(struct htmlk_heap *heap) {
    uint64_t *block = htmlk_kalloc(heap, 64, 16);
    REQUIRE(block != 0, "M3_HEAP_CORRUPT_ALLOC\n");
    const uint64_t start = (uint64_t)(uintptr_t)block - HTMLK_HEAP_HEADER_SIZE;
    volatile uint64_t *header = (volatile uint64_t *)(uintptr_t)start;
    const uint64_t saved_magic = header[0];
    header[0] = 0; /* real RAM write to the on-frame block header */
    REQUIRE(!htmlk_kfree(heap, block), "M3_HEAP_CORRUPT_MAGIC_ACCEPTED\n");
    REQUIRE(!htmlk_heap_validate(heap), "M3_HEAP_CORRUPT_VALIDATE_PASS\n");
    header[0] = saved_magic;
    REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_CORRUPT_RESTORE\n");
    const uint64_t saved_checksum = header[6];
    header[6] = saved_checksum ^ UINT64_C(0xFF);
    REQUIRE(!htmlk_kfree(heap, block), "M3_HEAP_CORRUPT_CHECK_ACCEPTED\n");
    header[6] = saved_checksum;
    REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_CORRUPT_CHECK_RESTORE\n");
    const uint64_t block_size = header[1];
    volatile unsigned char *tail = (volatile unsigned char *)(uintptr_t)
        (start + block_size - HTMLK_HEAP_TAIL_SIZE);
    const unsigned char saved_tail = *tail;
    *tail ^= 0x7F;
    REQUIRE(!htmlk_kfree(heap, block), "M3_HEAP_CORRUPT_TAIL_ACCEPTED\n");
    *tail = saved_tail;
    REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_CORRUPT_TAIL_RESTORE\n");
    REQUIRE(htmlk_kfree(heap, block), "M3_HEAP_CORRUPT_FREE\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_CORRUPT_LEAK\n");
    return 0;
}

static const char *phase_negative(struct htmlk_heap *heap) {
    uint64_t *block = htmlk_kalloc(heap, 128, 16);
    REQUIRE(block != 0, "M3_HEAP_NEG_ALLOC\n");
    REQUIRE(htmlk_kalloc(heap, 0, 16) == 0, "M3_HEAP_NEG_ZERO_ACCEPTED\n");
    REQUIRE(htmlk_kalloc(heap, HTMLK_HEAP_MAX_PAYLOAD + 1, 16) == 0,
            "M3_HEAP_NEG_OVERSIZE_ACCEPTED\n");
    REQUIRE(htmlk_kalloc(heap, 32, 3) == 0, "M3_HEAP_NEG_ALIGN_ACCEPTED\n");
    REQUIRE(htmlk_kalloc(heap, 32, HTMLK_HEAP_MAX_ALIGN * 2) == 0,
            "M3_HEAP_NEG_ALIGN_WIDE_ACCEPTED\n");
    REQUIRE(!htmlk_kfree(heap, 0), "M3_HEAP_NEG_NULL_ACCEPTED\n");
    REQUIRE(!htmlk_kfree(heap, block + 1), "M3_HEAP_NEG_MISALIGNED\n");
    REQUIRE(!htmlk_kfree(heap, (void *)(uintptr_t)HTMLK_PAGE_SIZE),
            "M3_HEAP_NEG_FOREIGN_POINTER\n");
    REQUIRE(htmlk_heap_live_blocks(heap) == 1, "M3_HEAP_NEG_DAMAGED_HEAP\n");
    REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_NEG_DAMAGED_HEAP\n");
    REQUIRE(htmlk_kfree(heap, block), "M3_HEAP_NEG_FREE\n");
    REQUIRE(!htmlk_kfree(heap, block), "M3_HEAP_NEG_DOUBLE_FREE\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_NEG_LEAK\n");
    return 0;
}

static const char *phase_exhaustion(struct htmlk_heap *heap,
                                    uint64_t **blocks) {
    const uint32_t capacity = heap_capacity(heap);
    const uint32_t baseline = heap->frames->live;
    unsigned count = 0;
    for (;;) {
        uint64_t *block = htmlk_kalloc(heap, 4000, 16);
        if (block == 0) break;
        REQUIRE(count < capacity, "M3_HEAP_OOM_OVERRUN\n");
        blocks[count++] = block;
        /* 4000 bytes == 500 real 8-byte words inside the owned frame. */
        write_pattern(block, 500, UINT64_C(0x4D334F4F4D000000));
        const char *error = check_pattern(block, 500,
                                         UINT64_C(0x4D334F4F4D000000));
        REQUIRE(error == 0, error);
        REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_OOM_VALIDATE\n");
    }
    REQUIRE(count == capacity, "M3_HEAP_OOM_EARLY\n");
    REQUIRE(htmlk_heap_frame_count(heap) == capacity,
            "M3_HEAP_OOM_FRAME_ACCOUNTING\n");
    REQUIRE(heap->frames->live == baseline + capacity,
            "M3_HEAP_OOM_FRAME_ACCOUNTING\n");
    for (unsigned i = 0; i < count; ++i) {
        REQUIRE(htmlk_kfree(heap, blocks[count - 1 - i]), "M3_HEAP_OOM_FREE\n");
        REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_OOM_DRAIN_VALIDATE\n");
    }
    REQUIRE(htmlk_heap_frame_count(heap) == 0, "M3_HEAP_OOM_LEAK\n");
    REQUIRE(htmlk_heap_live_blocks(heap) == 0, "M3_HEAP_OOM_LEAK\n");
    REQUIRE(htmlk_heap_live_payload(heap) == 0, "M3_HEAP_OOM_LEAK\n");
    REQUIRE(heap->frames->live == baseline, "M3_HEAP_OOM_LEAK\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_OOM_LEAK\n");
    /* Reclaimed frames are owned again by this heap, not lost. */
    uint64_t *last = htmlk_kalloc(heap, 128, 16);
    REQUIRE(last != 0, "M3_HEAP_REUSE_AFTER_DRAIN\n");
    REQUIRE(inside_owned_frame(heap, (uint64_t)(uintptr_t)last),
            "M3_HEAP_DRAIN_ALIAS_OUTSIDE\n");
    REQUIRE(htmlk_kfree(heap, last), "M3_HEAP_DRAIN_FINAL\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_DRAIN_FINAL\n");
    return 0;
}

/* Kernel virtual window phases: only run when the heap is backed by a window.
 * Proves that payloads are reached through the window's page table entries, that
 * every leaf is supervisor RW data (never executable, never user), that the
 * entries name exactly the frames the registry owns, and that unmapping happens
 * before ownership is dropped. The guest probe adds the hardware half (real
 * translation, HHDM alias equivalence, revoked-page #PF and NX fetch denial). */
static const char *phase_vm_window(struct htmlk_heap *heap) {
    struct htmlk_vm *vm = heap->vm;
    REQUIRE(vm != 0, "M3_VM_DESCRIPTOR_MISSING\n");
    REQUIRE(vm->frames == heap->frames, "M3_VM_REGISTRY_MISMATCH\n");
    REQUIRE(htmlk_vm_validate(vm), "M3_VM_WINDOW_INVALID\n");
    REQUIRE(htmlk_vm_idle(vm), "M3_VM_WINDOW_NOT_IDLE\n");
    const uint64_t window_end =
        vm->base + (uint64_t)HTMLK_VM_MAX_PAGES * HTMLK_PAGE_SIZE;
    uint64_t *blocks[3];
    uint64_t addresses[3];
    uint64_t frames[3];
    for (unsigned i = 0; i < 3; ++i) {
        blocks[i] = htmlk_kalloc(heap, 4000, 16);
        REQUIRE(blocks[i] != 0, "M3_VM_ALLOC_NULL\n");
        addresses[i] = (uint64_t)(uintptr_t)blocks[i];
        frames[i] = addresses[i] & ~(HTMLK_PAGE_SIZE - 1);
        REQUIRE(addresses[i] >= vm->base && addresses[i] < window_end,
                "M3_VM_ADDRESS_OUTSIDE_WINDOW\n");
        REQUIRE(htmlk_vm_translate(vm, frames[i]) != 0,
                "M3_VM_LEAF_MISSING\n");
        REQUIRE(htmlk_vm_translate(vm, frames[i]) == htmlk_vm_translate(vm, addresses[i]),
                "M3_VM_LEAF_SPLIT\n");
        REQUIRE(htmlk_vm_translate(vm, frames[i]) == heap->phys[i],
                "M3_VM_LEAF_FRAME_MISMATCH\n");
        const uint64_t entry = htmlk_vm_entry(vm, frames[i]);
        REQUIRE((entry & (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW |
                          HTMLK_VM_ENTRY_NX)) ==
                (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW |
                 HTMLK_VM_ENTRY_NX),
                "M3_VM_LEAF_FLAGS\n");
        REQUIRE((entry & HTMLK_VM_ENTRY_USER) == 0, "M3_VM_LEAF_USER\n");
        REQUIRE((entry & UINT64_C(0x80)) == 0, "M3_VM_LEAF_HUGE\n");
        for (unsigned j = 0; j < i; ++j) {
            REQUIRE(frames[i] != frames[j], "M3_VM_ALIASED_WINDOW\n");
            REQUIRE(heap->phys[i] != heap->phys[j], "M3_VM_ALIASED_FRAME\n");
        }
        write_pattern(blocks[i], 500, UINT64_C(0xA0A000) + i);
        const char *error = check_pattern(blocks[i], 500,
                                          UINT64_C(0xA0A000) + i);
        REQUIRE(error == 0, error);
        REQUIRE(htmlk_heap_validate(heap), "M3_VM_HEAP_VALIDATE\n");
    }
    REQUIRE(vm->mapped == 3, "M3_VM_WINDOW_ACCOUNTING\n");
    REQUIRE(heap->frames->live == heap->frame_baseline + 3,
            "M3_VM_FRAME_ACCOUNTING\n");
    /* Re-read every block after all three writes: a window slot that aliased
     * another slot would have clobbered an earlier pattern. */
    for (unsigned i = 0; i < 3; ++i) {
        const char *error = check_pattern(blocks[i], 500, UINT64_C(0xA0A000) + i);
        REQUIRE(error == 0, error);
    }
    for (unsigned i = 0; i < 3; ++i) {
        REQUIRE(htmlk_kfree(heap, blocks[2 - i]), "M3_VM_FREE\n");
        REQUIRE(htmlk_heap_validate(heap), "M3_VM_DRAIN_VALIDATE\n");
    }
    REQUIRE(htmlk_vm_idle(vm), "M3_VM_SLOT_LEAK\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_VM_DRAIN_LEAK\n");
    for (unsigned slot = 0; slot < HTMLK_VM_MAX_PAGES; ++slot) {
        const uint64_t address = vm->base + (uint64_t)slot * HTMLK_PAGE_SIZE;
        REQUIRE(htmlk_vm_entry(vm, address) == 0, "M3_VM_LEAF_RESIDUE\n");
        REQUIRE(htmlk_vm_translate(vm, address) == 0, "M3_VM_LEAF_RESIDUE\n");
    }

    /* Rejections must not corrupt the window or the registry. */
    uint64_t scratch = 0;
    REQUIRE(!htmlk_vm_unmap(vm, vm->base), "M3_VM_UNMAPPED_UNACCEPTED\n");
    REQUIRE(!htmlk_vm_unmap(vm, window_end), "M3_VM_OUTSIDE_UNMAP\n");
    REQUIRE(!htmlk_vm_unmap(vm, vm->base + 8), "M3_VM_UNALIGNED_UNMAP\n");
    REQUIRE(!htmlk_vm_map(vm, 0, &scratch), "M3_VM_ZERO_PHYS\n");
    REQUIRE(!htmlk_vm_map(vm, heap->frames->base + 8, &scratch),
            "M3_VM_UNALIGNED_PHYS\n");
    REQUIRE(!htmlk_vm_map(vm, heap->frames->base, &scratch),
            "M3_VM_UNOWNED_MAP\n");
    REQUIRE(!htmlk_vm_map(vm, UINT64_MAX & ~(HTMLK_PAGE_SIZE - 1), &scratch),
            "M3_VM_WIDE_PHYS\n");
    REQUIRE(htmlk_vm_validate(vm), "M3_VM_NEGATIVE_STATE\n");

    /* A mapping cannot outlive ownership: releasing the frame first makes the
     * unmap refuse, so the kernel never keeps a translation over memory it no
     * longer owns. The frame is immediately reclaimed to keep the state clean. */
    uint64_t orphan = 0;
    REQUIRE(htmlk_frame_claim(heap->frames, HTMLK_FRAME_DATA, &orphan),
            "M3_VM_ORPHAN_CLAIM\n");
    uint64_t orphan_va = 0;
    REQUIRE(htmlk_vm_map(vm, orphan, &orphan_va), "M3_VM_ORPHAN_MAP\n");
    uint64_t duplicate = UINT64_MAX;
    REQUIRE(!htmlk_vm_map(vm, orphan, &duplicate), "M3_VM_DUPLICATE_MASKED\n");
    REQUIRE(duplicate == UINT64_MAX, "M3_VM_DUPLICATE_MASKED\n");
    REQUIRE(vm->mapped == 1 && htmlk_vm_validate(vm), "M3_VM_ORPHAN_STATE\n");
    REQUIRE(htmlk_frame_release(heap->frames, HTMLK_FRAME_DATA, orphan),
            "M3_VM_ORPHAN_RELEASE\n");
    REQUIRE(!htmlk_vm_unmap(vm, orphan_va), "M3_VM_STALE_UNMAP_ACCEPTED\n");
    REQUIRE(!htmlk_vm_validate(vm), "M3_VM_STALE_MAPPING_VALIDATED\n");
    uint64_t reclaimed = 0;
    REQUIRE(htmlk_frame_claim(heap->frames, HTMLK_FRAME_DATA, &reclaimed),
            "M3_VM_ORPHAN_RECLAIM\n");
    REQUIRE(reclaimed == orphan, "M3_VM_ORPHAN_RECLAIM_FRAME\n");
    REQUIRE(htmlk_vm_unmap(vm, orphan_va), "M3_VM_ORPHAN_UNMAP\n");
    REQUIRE(htmlk_vm_validate(vm) && htmlk_vm_idle(vm), "M3_VM_ORPHAN_LEAK\n");
    REQUIRE(htmlk_frame_release(heap->frames, HTMLK_FRAME_DATA, reclaimed),
            "M3_VM_ORPHAN_FINAL\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_VM_ORPHAN_LEAK\n");
    return 0;
}

/* Use the real allocator, not a shadow u64 array. Every live handle owns
 * one eight-byte heap block, including when the heap maps a private window. */
static const char *phase_handles(struct htmlk_heap *heap) {
    struct htmlk_handle_pool pool = { .heap = heap };
    const uint32_t baseline = heap->frames->live;
    uint64_t handles[HTMLK_HANDLE_SLOTS];
    uint64_t value = UINT64_MAX;
    REQUIRE(!htmlk_handle_read(&pool, 0, &value) && value == UINT64_MAX,
            "M3_HANDLE_ZERO_ACCEPTED\n");
    REQUIRE(htmlk_handle_alloc(0, 1) == 0, "M3_HANDLE_NULL_ACCEPTED\n");
    for (unsigned i = 0; i < HTMLK_HANDLE_SLOTS; ++i) {
        handles[i] = htmlk_handle_alloc(&pool, i);
        REQUIRE(handles[i] == 8U + i, "M3_HANDLE_ALLOC\n");
        REQUIRE(inside_owned_frame(heap,
                    (uint64_t)(uintptr_t)pool.slots[i].payload),
                "M3_HANDLE_NOT_HEAP_BACKED\n");
    }
    REQUIRE(htmlk_heap_live_blocks(heap) == HTMLK_HANDLE_SLOTS &&
            htmlk_heap_live_payload(heap) == 8U * HTMLK_HANDLE_SLOTS &&
            htmlk_heap_validate(heap), "M3_HANDLE_ACCOUNTING\n");
    REQUIRE(htmlk_handle_alloc(&pool, 99) == 0,
            "M3_HANDLE_FULL_ACCEPTED\n");
    for (unsigned i = 0; i < HTMLK_HANDLE_SLOTS; ++i) {
        REQUIRE(htmlk_handle_read(&pool, handles[i], &value) && value == i,
                "M3_HANDLE_READBACK\n");
    }

    const uintptr_t old_address = (uintptr_t)pool.slots[0].payload;
    REQUIRE(htmlk_handle_free(&pool, handles[0]), "M3_HANDLE_FREE\n");
    REQUIRE(!htmlk_handle_free(&pool, handles[0]), "M3_HANDLE_DOUBLE_FREE\n");
    const uint64_t fresh = htmlk_handle_alloc(&pool, UINT64_MAX);
    REQUIRE(fresh == 16 && (uintptr_t)pool.slots[0].payload == old_address,
            "M3_HANDLE_REUSE\n");
    value = 123;
    REQUIRE(!htmlk_handle_read(&pool, handles[0], &value) && value == 123 &&
            !htmlk_handle_write(&pool, handles[0], 7) &&
            !htmlk_handle_free(&pool, handles[0]), "M3_HANDLE_STALE_ACCEPTED\n");
    REQUIRE(htmlk_handle_read(&pool, fresh, &value) && value == UINT64_MAX &&
            htmlk_handle_write(&pool, fresh, 42) &&
            htmlk_handle_read(&pool, fresh, &value) && value == 42,
            "M3_HANDLE_FRESH_READBACK\n");
    REQUIRE(!htmlk_handle_read(&pool, fresh, 0), "M3_HANDLE_NULL_OUTPUT\n");

    /* Corrupt then restore a real header; a refused free must not discard
     * the only reference to the live allocation. */
    volatile uint64_t *header = (volatile uint64_t *)
        ((uintptr_t)pool.slots[0].payload - HTMLK_HEAP_HEADER_SIZE);
    const uint64_t magic = header[0];
    REQUIRE(htmlk_handle_free(&pool, handles[7]), "M3_HANDLE_FREE_ROOM\n");
    const uint64_t gen7 = pool.slots[7].generation;
    const uint32_t live_before = htmlk_heap_live_blocks(heap);
    header[0] = 0;
    REQUIRE(htmlk_handle_alloc(&pool, 9) == 0 &&
            pool.slots[7].generation == gen7 && pool.slots[7].payload == 0 &&
            htmlk_heap_live_blocks(heap) == live_before &&
            !htmlk_handle_free(&pool, fresh) &&
            !htmlk_handle_write(&pool, fresh, 1) &&
            !htmlk_handle_read(&pool, fresh, &value) &&
            pool.slots[0].payload != 0, "M3_HANDLE_CORRUPT_ACCEPTED\n");
    header[0] = magic;
    REQUIRE(htmlk_handle_read(&pool, fresh, &value) && value == 42,
            "M3_HANDLE_RESTORE\n");
    REQUIRE(htmlk_handle_free(&pool, fresh), "M3_HANDLE_DRAIN\n");
    for (unsigned i = 1; i < HTMLK_HANDLE_SLOTS - 1; ++i)
        REQUIRE(htmlk_handle_free(&pool, handles[i]), "M3_HANDLE_DRAIN\n");
    REQUIRE(htmlk_heap_idle(heap) && heap->frames->live == baseline,
            "M3_HANDLE_LEAK\n");

    /* Test-only seed of a free slot just below saturation. Never wrap to
     * generation zero or revive a prior handle. */
    pool.slots[0].generation = HTMLK_HANDLE_MAX_GENERATION - 1;
    const uint64_t final = htmlk_handle_alloc(&pool, 5);
    REQUIRE(final == (UINT64_MAX & ~UINT64_C(7)) &&
            htmlk_handle_free(&pool, final), "M3_HANDLE_GENERATION_LIMIT\n");
    const uint64_t next = htmlk_handle_alloc(&pool, 6);
    REQUIRE((next & 7U) == 1 && !htmlk_handle_free(&pool, final) &&
            htmlk_handle_free(&pool, next), "M3_HANDLE_GENERATION_WRAP\n");

    /* Exhaust the underlying registry with raw blocks, leaving no
     * space even for an eight-byte payload. The failed handle allocation
     * must leave all generations and heap accounting unchanged. */
    uint64_t *blocks[HTMLK_HEAP_MAX_FRAMES];
    const uint32_t capacity = heap_capacity(heap);
    for (uint32_t i = 0; i < capacity; ++i) {
        blocks[i] = htmlk_kalloc(heap, HTMLK_HEAP_MAX_PAYLOAD, 16);
        REQUIRE(blocks[i] != 0, "M3_HANDLE_OOM_SETUP\n");
    }
    const uint64_t before = pool.slots[1].generation;
    REQUIRE(htmlk_handle_alloc(&pool, 1) == 0 &&
            pool.slots[1].generation == before &&
            pool.slots[1].payload == 0 &&
            htmlk_heap_live_blocks(heap) == capacity &&
            htmlk_heap_validate(heap), "M3_HANDLE_OOM_STATE\n");
    for (uint32_t i = capacity; i > 0; --i)
        REQUIRE(htmlk_kfree(heap, blocks[i - 1]), "M3_HANDLE_OOM_DRAIN\n");
    const uint64_t recovered = htmlk_handle_alloc(&pool, 7);
    REQUIRE(recovered == ((before + 1) << 3 | 1U) &&
            htmlk_handle_free(&pool, recovered), "M3_HANDLE_OOM_RECOVERY\n");
    for (unsigned i = 0; i < HTMLK_HANDLE_SLOTS; ++i)
        pool.slots[i].generation = HTMLK_HANDLE_MAX_GENERATION;
    REQUIRE(htmlk_handle_alloc(&pool, 1) == 0, "M3_HANDLE_ALL_SATURATED\n");
    REQUIRE(htmlk_heap_idle(heap) && htmlk_heap_validate(heap) &&
            heap->frames->live == baseline, "M3_HANDLE_FINAL_LEAK\n");
    return 0;
}

/* Queue entries own real heap objects; test cancellation, wraparound,
 * stale handles, invalid metadata, OOM rollback and leak-free drain. */
static const char *phase_jobs(struct htmlk_heap *heap) {
    struct htmlk_job_queue jobs = { .pool.heap = heap };
    const uint32_t baseline = heap->frames->live;
    uint64_t handles[HTMLK_FIFO_CAPACITY], value = 123;
    REQUIRE(htmlk_jobs_valid(&jobs) && !htmlk_jobs_take(&jobs, &value) &&
            value == 123 && !htmlk_jobs_cancel(&jobs, 0), "M3_JOBS_EMPTY\n");
    for (unsigned i = 0; i < HTMLK_FIFO_CAPACITY; ++i) {
        handles[i] = htmlk_jobs_submit(&jobs, i);
        REQUIRE(handles[i] != 0 && htmlk_jobs_valid(&jobs), "M3_JOBS_SUBMIT\n");
    }
    REQUIRE(htmlk_jobs_submit(&jobs, 100) == 0 &&
            htmlk_heap_live_blocks(heap) == HTMLK_FIFO_CAPACITY,
            "M3_JOBS_FULL\n");
    for (unsigned i = 0; i < 3; ++i) {
        REQUIRE(htmlk_jobs_take(&jobs, &value) && value == i &&
                !htmlk_jobs_cancel(&jobs, handles[i]), "M3_JOBS_FIFO\n");
    }
    uint64_t first = htmlk_jobs_submit(&jobs, 80);
    uint64_t middle = htmlk_jobs_submit(&jobs, 81);
    uint64_t last = htmlk_jobs_submit(&jobs, UINT64_MAX);
    REQUIRE(first && middle && last && first != handles[0] &&
            htmlk_jobs_cancel(&jobs, middle) &&
            !htmlk_jobs_cancel(&jobs, middle) &&
            !htmlk_jobs_cancel(&jobs, handles[0]), "M3_JOBS_WRAP_CANCEL\n");

    /* A duplicate queue entry is rejected before any heap mutation. */
    unsigned second = htmlk_fifo_index(&jobs.ready, 1);
    uint64_t saved = jobs.ready.items[second];
    jobs.ready.items[second] = jobs.ready.items[jobs.ready.head];
    value = 123;
    REQUIRE(!htmlk_jobs_valid(&jobs) && !htmlk_jobs_take(&jobs, &value) &&
            value == 123 && !htmlk_jobs_submit(&jobs, 90) &&
            !htmlk_jobs_cancel(&jobs, first), "M3_JOBS_DUPLICATE\n");
    jobs.ready.items[second] = saved;
    REQUIRE(htmlk_jobs_valid(&jobs), "M3_JOBS_RESTORE\n");

    /* Refused heap release must leave both the head and its value intact. */
    const uint64_t head = jobs.ready.items[jobs.ready.head];
    volatile uint64_t *header = (volatile uint64_t *)
        ((uintptr_t)jobs.pool.slots[head & 7U].payload - HTMLK_HEAP_HEADER_SIZE);
    const uint64_t magic = header[0];
    unsigned count = jobs.ready.count;
    header[0] = 0;
    REQUIRE(!htmlk_jobs_take(&jobs, &value) && value == 123 &&
            !htmlk_jobs_cancel(&jobs, head) && !htmlk_jobs_submit(&jobs, 91) &&
            jobs.ready.count == count && jobs.ready.items[jobs.ready.head] == head,
            "M3_JOBS_CORRUPTION\n");
    header[0] = magic;
    REQUIRE(!htmlk_jobs_take(&jobs, 0), "M3_JOBS_NULL_OUTPUT\n");
    for (unsigned i = 3; i < HTMLK_FIFO_CAPACITY; ++i)
        REQUIRE(htmlk_jobs_take(&jobs, &value) && value == i, "M3_JOBS_ORDER\n");
    REQUIRE(htmlk_jobs_take(&jobs, &value) && value == 80 &&
            htmlk_jobs_take(&jobs, &value) && value == UINT64_MAX &&
            !htmlk_jobs_cancel(&jobs, last) && htmlk_jobs_valid(&jobs) &&
            htmlk_heap_idle(heap), "M3_JOBS_DRAIN\n");

    /* Repeat wraparound far beyond the ring's capacity. */
    for (unsigned i = 0; i < 32; ++i) {
        REQUIRE(htmlk_jobs_submit(&jobs, i) != 0 &&
                htmlk_jobs_take(&jobs, &value) && value == i &&
                htmlk_jobs_valid(&jobs), "M3_JOBS_REPEATED_WRAP\n");
    }
    uint64_t *blocks[HTMLK_HEAP_MAX_FRAMES];
    const uint32_t capacity = heap_capacity(heap);
    for (uint32_t i = 0; i < capacity; ++i) {
        blocks[i] = htmlk_kalloc(heap, HTMLK_HEAP_MAX_PAYLOAD, 16);
        REQUIRE(blocks[i] != 0, "M3_JOBS_OOM_SETUP\n");
    }
    const uint64_t gen = jobs.pool.slots[0].generation;
    REQUIRE(htmlk_jobs_submit(&jobs, 7) == 0 &&
            jobs.ready.count == 0 && jobs.pool.slots[0].generation == gen &&
            htmlk_jobs_valid(&jobs), "M3_JOBS_OOM_ROLLBACK\n");
    for (uint32_t i = capacity; i > 0; --i)
        REQUIRE(htmlk_kfree(heap, blocks[i - 1]), "M3_JOBS_OOM_DRAIN\n");
    REQUIRE(htmlk_jobs_submit(&jobs, 7) == ((gen + 1) << 3) &&
            htmlk_jobs_take(&jobs, &value) && value == 7 &&
            htmlk_jobs_valid(&jobs) && htmlk_heap_idle(heap) &&
            heap->frames->live == baseline, "M3_JOBS_FINAL_LEAK\n");
    return 0;
}

const char *htmlk_kernel_heap_selftest(struct htmlk_heap *heap,
                                       htmlk_heap_report_fn reporter) {
    const char *error;
    REQUIRE(heap != 0, "M3_HEAP_NULL_HEAP\n");
    REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_INIT_STATE_INVALID\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_INIT_STATE_INVALID\n");

    error = phase_alloc_readback(heap);
    REQUIRE(error == 0, error);
    REPORT("M3_HEAP_ALLOC_OK\n");

    error = phase_alignment(heap);
    REQUIRE(error == 0, error);
    REPORT("M3_HEAP_ALIGN_OK\n");

    error = phase_reuse(heap);
    REQUIRE(error == 0, error);
    REPORT("M3_HEAP_REUSE_OK\n");

    error = phase_coalesce(heap);
    REQUIRE(error == 0, error);
    REPORT("M3_HEAP_COALESCE_OK\n");

    error = phase_corruption(heap);
    REQUIRE(error == 0, error);
    REPORT("M3_HEAP_CORRUPTION_OK\n");

    error = phase_negative(heap);
    REQUIRE(error == 0, error);
    REPORT("M3_HEAP_NEGATIVE_OK\n");

    uint64_t *blocks[HTMLK_HEAP_MAX_FRAMES];
    error = phase_exhaustion(heap, blocks);
    REQUIRE(error == 0, error);
    REPORT("M3_HEAP_OOM_HANDLED\n");

    error = phase_handles(heap);
    REQUIRE(error == 0, error);
    REPORT("M3_HEAP_HANDLES_OK\n");

    error = phase_jobs(heap);
    REQUIRE(error == 0, error);
    REPORT("M3_HEAP_JOBS_OK\n");

    if (heap->vm != 0) {
        error = phase_vm_window(heap);
        REQUIRE(error == 0, error);
        REPORT("M3_VM_WINDOW_OK\n");
    }

    REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_FINAL_STATE_INVALID\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_NO_LEAK_FAILED\n");
    REPORT("M3_HEAP_NO_LEAK\n");
    return 0;
}
