/* Host-side C11 oracle for the M3 kernel heap over a bounded kernel virtual
 * window. Built and run by tests/test_kernel_heap_vm.py and
 * scripts/test_m3_heap.py under GCC UBSan/ASan -O0 and -O3.
 *
 * The window is a real mapped 16-page host region, so the heap's payload writes
 * go through genuine memory at the virtual addresses the page-table entries
 * describe; the page table itself is a real 512-entry array the same code fills.
 * The physical frame numbers are synthetic because the host cannot reprogram
 * CR3 - the guest probe in boot/kernel_vm_probe.c is what proves the CPU and the
 * TLB honour those entries.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "frame_owner.h"
#include "kernel_heap.h"
#include "kernel_heap_selftest.h"
#include "kernel_vm.h"
#include "page_pool.h"

#define CHECK(value) do { \
    if (!(value)) { \
        (void)fprintf(stderr, "kernel heap vm check failed at line %d: %s\n", \
                      __LINE__, #value); \
        return 1; \
    } \
} while (0)

#define POOL_BASE UINT64_C(0x1000)
#define PT_PHYS UINT64_C(0x5000)
#define WINDOW_BYTES ((uint64_t)HTMLK_VM_MAX_PAGES * HTMLK_PAGE_SIZE)

static uint64_t page_table[512] __attribute__((aligned(HTMLK_PAGE_SIZE)));

static void setup_pool(struct htmlk_page_pool *pool) {
    pool->first_phys = POOL_BASE;
    pool->next_phys = POOL_BASE;
    pool->end_phys = POOL_BASE + HTMLK_POOL_PAGES * HTMLK_PAGE_SIZE;
}

/* Claims the four TABLE frames a private PML4 copy needs in the guest, so the
 * host oracle sees the same registry state (and the same 12 usable DATA
 * frames) the native probe has. */
static int claim_tables(struct htmlk_frame_registry *registry) {
    for (unsigned i = 0; i < HTMLK_HEAP_VM_TABLE_FRAMES; ++i) {
        uint64_t frame = 0;
        if (!htmlk_frame_claim(registry, HTMLK_FRAME_TABLE, &frame)) return 0;
        if (frame != POOL_BASE + (uint64_t)i * HTMLK_PAGE_SIZE) return 0;
    }
    return 1;
}

static int release_tables(struct htmlk_frame_registry *registry) {
    for (unsigned i = 0; i < HTMLK_HEAP_VM_TABLE_FRAMES; ++i) {
        if (!htmlk_frame_release(registry, HTMLK_FRAME_TABLE,
                                 POOL_BASE + (uint64_t)i * HTMLK_PAGE_SIZE)) {
            return 0;
        }
    }
    return registry->live == 0;
}

int main(void) {
    unsigned char *window = aligned_alloc((size_t)WINDOW_BYTES,
                                          (size_t)WINDOW_BYTES);
    if (window == NULL) {
        (void)fprintf(stderr, "window allocation failed\n");
        return 1;
    }
    const uint64_t base = (uint64_t)(uintptr_t)window;
    struct htmlk_page_pool pool = {0};
    struct htmlk_frame_registry registry = {0};
    struct htmlk_vm vm = {0};
    struct htmlk_heap heap = {0};
    setup_pool(&pool);
    CHECK(htmlk_frames_init(&registry, &pool));
    memset(page_table, 0xFF, sizeof(page_table));

    /* --- initialization is fail-closed -------------------------------- */
    CHECK(!htmlk_vm_init(0, &registry, page_table, PT_PHYS, base, 0));
    CHECK(!htmlk_vm_init(&vm, 0, page_table, PT_PHYS, base, 0));
    CHECK(!htmlk_vm_init(&vm, &registry, 0, PT_PHYS, base, 0));
    CHECK(!htmlk_vm_init(&vm, &registry, page_table, 0, base, 0));
    CHECK(!htmlk_vm_init(&vm, &registry, page_table, PT_PHYS + 8, base, 0));
    CHECK(!htmlk_vm_init(&vm, &registry, page_table, PT_PHYS, base + 8, 0));
    CHECK(!htmlk_vm_init(&vm, &registry, page_table, PT_PHYS,
                         UINT64_C(0x0000800000000000), 0)); /* non-canonical */
    CHECK(htmlk_vm_init(&vm, &registry, page_table, PT_PHYS, base, 0));
    for (unsigned i = 0; i < 512; ++i) CHECK(page_table[i] == 0);
    CHECK(htmlk_vm_idle(&vm));
    CHECK(htmlk_vm_validate(&vm));

    /* --- a heap adopts only its own, empty window --------------------- */
    {
        struct htmlk_frame_registry other = {0};
        struct htmlk_heap rejected = {0};
        uint64_t frame = 0;
        uint64_t va = 0;
        CHECK(htmlk_frames_init(&other, &pool));
        CHECK(!htmlk_heap_init_vm(&rejected, &other, 0, &vm));
        CHECK(rejected.frames == 0 && rejected.vm == 0);
        /* A window that already maps a frame cannot back a fresh heap. */
        CHECK(htmlk_frame_claim(&registry, HTMLK_FRAME_DATA, &frame));
        CHECK(htmlk_vm_map(&vm, frame, &va));
        CHECK(!htmlk_heap_init_vm(&rejected, &registry, 0, &vm));
        CHECK(htmlk_vm_unmap(&vm, va));
        CHECK(htmlk_frame_release(&registry, HTMLK_FRAME_DATA, frame));
        /* A DATA frame that is still handed out cannot back a fresh heap. */
        CHECK(htmlk_frame_claim(&registry, HTMLK_FRAME_DATA, &frame));
        CHECK(!htmlk_heap_init_vm(&rejected, &registry, 0, &vm));
        CHECK(htmlk_frame_release(&registry, HTMLK_FRAME_DATA, frame));
        /* Misaligned HHDM base. */
        CHECK(!htmlk_heap_init_vm(&rejected, &registry, 8, &vm));
        CHECK(rejected.frames == 0 && rejected.vm == 0);
    }
    CHECK(claim_tables(&registry));
    CHECK(htmlk_heap_init_vm(&heap, &registry, 0, &vm));
    CHECK(htmlk_heap_idle(&heap));
    CHECK(htmlk_heap_validate(&heap));
    CHECK(htmlk_vm_validate(&vm));

    /* --- the shared heap scenario, now through the window -------------- */
    CHECK(htmlk_kernel_heap_selftest(&heap, 0) == 0);
    CHECK(htmlk_heap_idle(&heap));
    CHECK(htmlk_vm_idle(&vm));
    CHECK(htmlk_vm_validate(&vm));
    CHECK(registry.live == HTMLK_HEAP_VM_TABLE_FRAMES);

    /* --- window-specific boundary behaviour -------------------------- */
    {
        uint64_t *block = htmlk_kalloc(&heap, 4000, 16);
        uint64_t out = UINT64_MAX;
        CHECK(block != 0);
        const uint64_t address = (uint64_t)(uintptr_t)block;
        const uint64_t page = address & ~(HTMLK_PAGE_SIZE - 1);
        CHECK(address >= base && address < base + WINDOW_BYTES);
        CHECK(page >= base && page < base + WINDOW_BYTES);
        const uint64_t phys = htmlk_vm_translate(&vm, page);
        CHECK(phys == htmlk_vm_translate(&vm, address));
        CHECK(phys != 0);
        const uint64_t entry = htmlk_vm_entry(&vm, page);
        CHECK((entry & (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW |
                        HTMLK_VM_ENTRY_NX)) ==
              (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW | HTMLK_VM_ENTRY_NX));
        CHECK((entry & HTMLK_VM_ENTRY_USER) == 0);
        CHECK((entry & HTMLK_VM_PHYS_MASK) == phys);
        CHECK(vm.mapped == 1);
        CHECK(!htmlk_vm_map(&vm, phys, &out)); /* duplicate frame rejected */
        CHECK(out == UINT64_MAX);
        CHECK(!htmlk_vm_map(&vm, page, &out)); /* window VA is not a frame */
        CHECK(out == UINT64_MAX);
        CHECK(htmlk_kfree(&heap, block));
        CHECK(htmlk_vm_entry(&vm, page) == 0);
        CHECK(htmlk_vm_translate(&vm, page) == 0);
        CHECK(htmlk_vm_idle(&vm));
        CHECK(htmlk_heap_idle(&heap));
    }

    /* --- a mapping cannot outlive the ownership behind it ------------- */
    {
        uint64_t orphan = 0;
        uint64_t va = 0;
        CHECK(htmlk_frame_claim(&registry, HTMLK_FRAME_DATA, &orphan));
        CHECK(htmlk_vm_map(&vm, orphan, &va));
        CHECK(htmlk_vm_validate(&vm));
        CHECK(htmlk_frame_release(&registry, HTMLK_FRAME_DATA, orphan));
        CHECK(!htmlk_vm_unmap(&vm, va));      /* ordering is enforced */
        CHECK(!htmlk_vm_validate(&vm));       /* damaged state is visible */
        uint64_t again = 0;
        CHECK(htmlk_frame_claim(&registry, HTMLK_FRAME_DATA, &again));
        CHECK(again == orphan);
        CHECK(htmlk_vm_unmap(&vm, va));
        CHECK(htmlk_vm_idle(&vm));
        CHECK(htmlk_vm_validate(&vm));
        CHECK(htmlk_frame_release(&registry, HTMLK_FRAME_DATA, again));
    }

    /* --- a TABLE frame is not heap memory ----------------------------- */
    {
        uint64_t out = 0;
        CHECK(!htmlk_vm_map(&vm, POOL_BASE, &out)); /* owned TABLE, not DATA */
        CHECK(out == 0);
    }

    /* Guarded stack pairs use two virtual slots but just one DATA frame.
     * The host verifies metadata/entries; only QEMU enforces translations. */
    {
        uint64_t frames[8], addresses[8], extra = 0, out = UINT64_MAX;
        for (unsigned i = 0; i < 8; ++i) {
            CHECK(htmlk_frame_claim(&registry, HTMLK_FRAME_DATA, &frames[i]));
            CHECK(htmlk_vm_map_guarded(&vm, frames[i], &addresses[i]));
            CHECK(addresses[i] == base + (2U * i + 1U) * HTMLK_PAGE_SIZE);
            CHECK(htmlk_vm_entry(&vm, addresses[i] - HTMLK_PAGE_SIZE) == 0);
            CHECK(htmlk_vm_translate(&vm, addresses[i]) == frames[i]);
            CHECK(!htmlk_vm_unmap(&vm, addresses[i]));
            CHECK(!htmlk_vm_unmap_guarded(&vm, addresses[i] - HTMLK_PAGE_SIZE));
            CHECK(!htmlk_vm_map_guarded(&vm, frames[i], &out));
            CHECK(out == UINT64_MAX && htmlk_vm_validate(&vm));
        }
        CHECK(vm.guards == 0x5555U && vm.mapped == 8);
        CHECK(htmlk_frame_claim(&registry, HTMLK_FRAME_DATA, &extra));
        CHECK(!htmlk_vm_map_guarded(&vm, extra, &out));
        CHECK(!htmlk_vm_map(&vm, extra, &out));
        CHECK(out == UINT64_MAX && htmlk_vm_validate(&vm));
        /* Corrupted guard entries must be visible and guarded operations
         * must refuse to mutate until the trusted caller restores them. */
        page_table[vm.first_index] = extra | HTMLK_VM_LEAF_FLAGS;
        CHECK(!htmlk_vm_validate(&vm));
        CHECK(!htmlk_vm_unmap_guarded(&vm, addresses[0]));
        page_table[vm.first_index] = 0;
        CHECK(htmlk_vm_validate(&vm));
        vm.guards |= 1U << 15;
        CHECK(!htmlk_vm_validate(&vm));
        vm.guards &= ~(1U << 15);
        CHECK(htmlk_vm_unmap_guarded(&vm, addresses[3]));
        CHECK(!htmlk_vm_unmap_guarded(&vm, addresses[3]));
        CHECK(htmlk_frame_release(&registry, HTMLK_FRAME_DATA, frames[3]));
        CHECK(htmlk_vm_map_guarded(&vm, extra, &out) && out == addresses[3]);
        frames[3] = extra;
        for (unsigned i = 0; i < 8; ++i) {
            CHECK(htmlk_vm_unmap_guarded(&vm, addresses[i]));
            CHECK(htmlk_frame_release(&registry, HTMLK_FRAME_DATA, frames[i]));
        }
        CHECK(htmlk_vm_validate(&vm) && htmlk_vm_idle(&vm) && htmlk_heap_idle(&heap));
        /* An ordinary mapping between free slots prevents pair allocation
         * from stealing either occupied page. */
        CHECK(htmlk_frame_claim(&registry, HTMLK_FRAME_DATA, &frames[0]));
        CHECK(htmlk_frame_claim(&registry, HTMLK_FRAME_DATA, &frames[1]));
        CHECK(htmlk_vm_map(&vm, frames[0], &out) && out == base);
        CHECK(htmlk_vm_map_guarded(&vm, frames[1], &out));
        CHECK(out == base + 2U * HTMLK_PAGE_SIZE);
        CHECK(!htmlk_vm_unmap_guarded(&vm, base));
        CHECK(htmlk_vm_unmap_guarded(&vm, out));
        CHECK(htmlk_vm_unmap(&vm, base));
        CHECK(htmlk_frame_release(&registry, HTMLK_FRAME_DATA, frames[0]));
        CHECK(htmlk_frame_release(&registry, HTMLK_FRAME_DATA, frames[1]));
        CHECK(htmlk_vm_validate(&vm) && htmlk_heap_idle(&heap));
    }

    /* --- the window is bounded by the registry it draws from ---------- */
    {
        uint64_t phys[HTMLK_VM_MAX_PAGES];
        uint64_t va[HTMLK_VM_MAX_PAGES];
        unsigned mapped = 0;
        for (unsigned i = 0; i < HTMLK_VM_MAX_PAGES; ++i) {
            if (!htmlk_frame_claim(&registry, HTMLK_FRAME_DATA, &phys[i])) break;
            if (!htmlk_vm_map(&vm, phys[i], &va[i])) break;
            /* Every slot is distinct, inside the window and supervisor RW NX. */
            CHECK(va[i] == base + (uint64_t)i * HTMLK_PAGE_SIZE);
            CHECK((htmlk_vm_entry(&vm, va[i]) &
                   (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW |
                    HTMLK_VM_ENTRY_NX | HTMLK_VM_ENTRY_USER)) ==
                  (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW |
                   HTMLK_VM_ENTRY_NX));
            mapped++;
        }
        /* 16 slots, 16 registry pages, 4 of them already page tables. */
        CHECK(mapped == HTMLK_POOL_PAGES - HTMLK_HEAP_VM_TABLE_FRAMES);
        CHECK(vm.mapped == mapped);
        CHECK(htmlk_vm_validate(&vm));
        for (unsigned i = 0; i < mapped; ++i) {
            CHECK(htmlk_vm_unmap(&vm, va[i]));
            CHECK(htmlk_frame_release(&registry, HTMLK_FRAME_DATA, phys[i]));
        }
        CHECK(htmlk_vm_idle(&vm));
        CHECK(htmlk_vm_validate(&vm));
        CHECK(htmlk_heap_idle(&heap));
    }

    CHECK(registry.live == HTMLK_HEAP_VM_TABLE_FRAMES);
    CHECK(release_tables(&registry));
    (void)printf("M3 KERNEL HEAP VM HOST CONTRACT PASS\n");
    free(window);
    return 0;
}
