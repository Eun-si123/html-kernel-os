/* M3 bounded kernel heap scenario, shared by host sanitizer tests and the
 * native QEMU probe. No IO, no libc: the caller supplies the reporter.
 *
 * Every payload written here is a real block inside an owned frame. In the
 * native probe the frame addresses come from the Limine HHDM, so these writes
 * and reads are genuine guest RAM accesses; on the host the same code runs over
 * a page-aligned arena with a direct (base 0) view.
 */
#include "kernel_heap_selftest.h"

#define REQUIRE(condition, marker) do { \
    if (!(condition)) return marker; \
} while (0)

#define REPORT(marker) do { \
    if (reporter != 0) reporter(marker); \
} while (0)

static bool inside_owned_frame(const struct htmlk_heap *heap,
                               uint64_t address) {
    for (uint32_t i = 0; i < heap->frame_count; ++i) {
        const uint64_t base = heap->hhdm + heap->phys[i];
        if (address >= base && address - base < HTMLK_PAGE_SIZE) return true;
    }
    return false;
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
    unsigned count = 0;
    for (;;) {
        uint64_t *block = htmlk_kalloc(heap, 4000, 16);
        if (block == 0) break;
        REQUIRE(count < HTMLK_HEAP_MAX_FRAMES, "M3_HEAP_OOM_OVERRUN\n");
        blocks[count++] = block;
        /* 4000 bytes == 500 real 8-byte words inside the owned frame. */
        write_pattern(block, 500, UINT64_C(0x4D334F4F4D000000));
        const char *error = check_pattern(block, 500,
                                         UINT64_C(0x4D334F4F4D000000));
        REQUIRE(error == 0, error);
        REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_OOM_VALIDATE\n");
    }
    REQUIRE(count == HTMLK_HEAP_MAX_FRAMES, "M3_HEAP_OOM_EARLY\n");
    REQUIRE(htmlk_heap_frame_count(heap) == HTMLK_HEAP_MAX_FRAMES,
            "M3_HEAP_OOM_FRAME_ACCOUNTING\n");
    REQUIRE(heap->frames->live == HTMLK_HEAP_MAX_FRAMES,
            "M3_HEAP_OOM_FRAME_ACCOUNTING\n");
    for (unsigned i = 0; i < count; ++i) {
        REQUIRE(htmlk_kfree(heap, blocks[count - 1 - i]), "M3_HEAP_OOM_FREE\n");
        REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_OOM_DRAIN_VALIDATE\n");
    }
    REQUIRE(htmlk_heap_frame_count(heap) == 0, "M3_HEAP_OOM_LEAK\n");
    REQUIRE(htmlk_heap_live_blocks(heap) == 0, "M3_HEAP_OOM_LEAK\n");
    REQUIRE(htmlk_heap_live_payload(heap) == 0, "M3_HEAP_OOM_LEAK\n");
    REQUIRE(heap->frames->live == 0, "M3_HEAP_OOM_LEAK\n");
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

    REQUIRE(htmlk_heap_validate(heap), "M3_HEAP_FINAL_STATE_INVALID\n");
    REQUIRE(htmlk_heap_idle(heap), "M3_HEAP_NO_LEAK_FAILED\n");
    REPORT("M3_HEAP_NO_LEAK\n");
    return 0;
}
