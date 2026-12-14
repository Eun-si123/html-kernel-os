/* M3 opt-in boot probe: the bounded kernel heap on real Limine HHDM frames.
 *
 * The environment (Limine map -> page pool -> owned frames -> heap) is
 * established here; the allocator scenario itself lives in
 * boot/kernel_heap_selftest.c so that the exact same code also runs under host
 * UBSan/ASan over a page-aligned arena. Payload addresses are HHDM virtual
 * addresses of genuinely owned physical frames, so every write and read below
 * is real guest RAM. The probe must leave no owned frame behind before the
 * unchanged HTML-derived kernel runs.
 */
#include <stdint.h>

#include "kernel_heap_probe.h"
#include "frame_owner.h"
#include "kernel_heap.h"
#include "kernel_heap_selftest.h"
#include "task_runtime.h"
#include "limine.h"
#include "page_pool.h"

static void report(const char *message) {
    while (*message != 0) {
        const unsigned char byte = (unsigned char)*message++;
        __asm__ volatile ("outb %0, %1" : :
                          "a"(byte), "Nd"((unsigned short)0xe9));
    }
}

__attribute__((noreturn))
static void failed(const char *marker) {
    report(marker);
#ifdef HTMLK_QEMU_TEST_EXIT
    /* Fail = (0x1d << 1) | 1 = 59, never the test PASS status 33. */
    __asm__ volatile ("outb %0, %1" : :
                      "a"((unsigned char)0x1d), "Nd"((unsigned short)0xf4));
#endif
    __asm__ volatile ("cli");
    for (;;) __asm__ volatile ("hlt");
}

static struct htmlk_page_pool heap_pool;
static struct htmlk_frame_registry heap_registry;
static struct htmlk_heap heap;

void htmlk_kernel_heap_probe(const struct limine_memmap_response *map,
                             const struct limine_hhdm_response *hhdm) {
    if (map == 0 || hhdm == 0 || map->entries == 0 ||
        map->entry_count == 0 || map->entry_count > HTMLK_MAX_MEMORY_REGIONS) {
        failed("M3_HEAP_NO_MAP\n");
    }
    struct htmlk_phys_range ranges[HTMLK_MAX_MEMORY_REGIONS];
    for (uint64_t i = 0; i < map->entry_count; ++i) {
        if (map->entries[i] == 0) failed("M3_HEAP_NULL_REGION\n");
        ranges[i].base = map->entries[i]->base;
        ranges[i].length = map->entries[i]->length;
        ranges[i].type = map->entries[i]->type;
    }
    if (!htmlk_page_pool_init(ranges, map->entry_count, &heap_pool)) {
        failed("M3_HEAP_NO_USABLE_POOL\n");
    }
    if (hhdm->offset == 0 || (hhdm->offset & (HTMLK_PAGE_SIZE - 1)) != 0 ||
        hhdm->offset > UINT64_MAX - heap_pool.end_phys) {
        failed("M3_HEAP_BAD_HHDM\n");
    }
    if (!htmlk_frames_init(&heap_registry, &heap_pool)) {
        failed("M3_HEAP_OWNER_INIT_FAILED\n");
    }
    if (!htmlk_heap_init(&heap, &heap_registry, hhdm->offset)) {
        failed("M3_HEAP_INIT_FAILED\n");
    }
    if (!htmlk_heap_idle(&heap) || !htmlk_heap_validate(&heap)) {
        failed("M3_HEAP_INIT_STATE_INVALID\n");
    }
    report("M3_HEAP_READY\n");
    const char *failure = htmlk_kernel_heap_selftest(&heap, report);
    if (failure != 0) failed(failure);
    htmlk_m3_job_worker_probe(&heap);
}
