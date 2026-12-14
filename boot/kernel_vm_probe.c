/* M3 opt-in boot probe: the bounded kernel heap over a kernel virtual window.
 *
 * The heap above this file is unchanged in spirit: it claims owned 4KiB DATA
 * frames. What changes is how those frames are addressed. The probe builds a
 * private copy of the active PML4, wires one bounded 16-slot leaf window into
 * it (the four page-table frames are themselves owned TABLE frames), switches
 * CR3 to that copy and then lets the same selftest run. Every payload address is
 * a window address, so each heap write and read is translated by the CPU through
 * the entries this kernel wrote; the HHDM alias of the same frame is compared
 * against the window to prove both views name one frame.
 *
 * Ordering that matters (see docs/M3_KERNEL_HEAP_VM.md): the page table entry is
 * cleared and the TLB entry invalidated *before* the frame returns to the frame
 * registry, so the kernel never keeps a stale translation over memory another
 * owner may now hold.
 */
#include <stdint.h>

#include "kernel_vm_probe.h"
#include "frame_owner.h"
#include "kernel_heap.h"
#include "kernel_heap_selftest.h"
#include "task_runtime.h"
#include "kernel_vm.h"
#include "limine.h"
#include "page_pool.h"

#if defined(HTMLK_M3_HEAP_VM_REVOKE_FAULT) || defined(HTMLK_M3_HEAP_VM_NX_FAULT) || defined(HTMLK_M3_HEAP_VM_GUARD_FAULT)
#ifndef HTMLK_M3_EXCEPTION_IDT
#error "a kernel-window fault image requires the installed M3 exception IDT"
#endif
#endif
#if (defined(HTMLK_M3_HEAP_VM_REVOKE_FAULT) + defined(HTMLK_M3_HEAP_VM_NX_FAULT) + defined(HTMLK_M3_HEAP_VM_GUARD_FAULT)) > 1
#error "revoked-page and NX-fetch fault images are mutually exclusive"
#endif

#define M3_VM_EFER_MSR UINT64_C(0xC0000080)
#define M3_VM_EFER_NXE (UINT64_C(1) << 11)
#define M3_VM_TABLE_RW (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW)

static struct htmlk_page_pool vm_pool;
static struct htmlk_frame_registry vm_registry;
static struct htmlk_heap vm_heap;
static struct htmlk_vm vm_window;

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
    /* Fail = (0x21 << 1) | 1 = 67, never the PASS status 33 or the M3
     * exception panic status 45. */
    __asm__ volatile ("outb %0, %1" : :
                      "a"((unsigned char)0x21), "Nd"((unsigned short)0xf4));
#endif
    __asm__ volatile ("cli");
    for (;;) __asm__ volatile ("hlt");
}

static uint64_t read_msr(uint32_t index) {
    uint32_t low = 0;
    uint32_t high = 0;
    __asm__ volatile ("rdmsr" : "=a"(low), "=d"(high) : "c"(index));
    return ((uint64_t)high << 32) | low;
}

static void write_msr(uint32_t index, uint64_t value) {
    __asm__ volatile ("wrmsr" : :
                      "c"(index), "a"((uint32_t)value),
                      "d"((uint32_t)(value >> 32)));
}

/* CPUID.80000001H:EDX[20] advertises the execute-disable bit. */
static bool nx_supported(void) {
    uint32_t eax = 0x80000001U;
    uint32_t ebx = 0;
    uint32_t ecx = 0;
    uint32_t edx = 0;
    __asm__ volatile ("cpuid" : "+a"(eax), "=b"(ebx), "+c"(ecx), "=d"(edx));
    return (edx & (1U << 20)) != 0;
}

/* Page-table frames are just owned TABLE frames reached through the HHDM. */
static bool claim_table_frame(uint64_t *physical) {
    return htmlk_frame_claim(&vm_registry, HTMLK_FRAME_TABLE, physical) &&
           *physical != 0 && *physical <= HTMLK_VM_PHYS_MASK;
}

/* Writes through the window, then reads the same bytes through the bootloader's
 * direct map of the same physical frame, and the other way round. The payload
 * starts after the block header, so the compared range stays at the same offset
 * in both views. */
static bool alias_round_trip(uint64_t hhdm) {
    uint64_t *block = htmlk_kalloc(&vm_heap, 4000, 16);
    if (block == 0) return false;
    const uint64_t page = (uint64_t)(uintptr_t)block & ~(HTMLK_PAGE_SIZE - 1);
    const uint64_t phys = htmlk_vm_translate(&vm_window, page);
    if (phys == 0 || hhdm > UINT64_MAX - phys - HTMLK_PAGE_SIZE) return false;
    const uint64_t offset = 512; /* past the header, inside the payload */
    if ((uint64_t)(uintptr_t)block - page + 3200 > HTMLK_PAGE_SIZE) return false;
    volatile uint64_t *window =
        (volatile uint64_t *)(uintptr_t)(page + offset);
    volatile uint64_t *alias =
        (volatile uint64_t *)(uintptr_t)(hhdm + phys + offset);
    bool ok = true;
    for (uint64_t i = 0; i < 400; ++i) window[i] = UINT64_C(0x4D33564D414C4900) + i;
    for (uint64_t i = 0; i < 400; ++i) {
        if (alias[i] != UINT64_C(0x4D33564D414C4900) + i) ok = false;
    }
    for (uint64_t i = 0; i < 400; ++i) alias[i] = UINT64_C(0x4D334848444D0000) + i;
    for (uint64_t i = 0; i < 400; ++i) {
        if (window[i] != UINT64_C(0x4D334848444D0000) + i) ok = false;
    }
    if (!ok) return false;
    if (!htmlk_kfree(&vm_heap, block)) return false;
    return htmlk_heap_idle(&vm_heap);
}

/* A window slot reused for a different frame must follow the new entry: after
 * unmap (which invalidates) and remap, the same virtual address reads the second
 * frame, while the first frame keeps the byte written through its own slot. */
static bool remap_follows_frame(uint64_t hhdm) {
    uint64_t first = 0;
    uint64_t second = 0;
    if (!htmlk_frame_claim(&vm_registry, HTMLK_FRAME_DATA, &first)) return false;
    if (!htmlk_frame_claim(&vm_registry, HTMLK_FRAME_DATA, &second)) {
        (void)htmlk_frame_release(&vm_registry, HTMLK_FRAME_DATA, first);
        return false;
    }
    if (hhdm > UINT64_MAX - second - HTMLK_PAGE_SIZE) return false;
    uint64_t first_va = 0;
    uint64_t second_va = 0;
    bool ok = htmlk_vm_map(&vm_window, first, &first_va);
    if (ok) {
        *(volatile uint64_t *)(uintptr_t)first_va = UINT64_C(0x4D3352454D415031);
        ok = htmlk_vm_unmap(&vm_window, first_va);
    }
    if (ok) ok = htmlk_vm_map(&vm_window, second, &second_va);
    if (ok && second_va != first_va) ok = false; /* first free slot again */
    if (ok) {
        *(volatile uint64_t *)(uintptr_t)second_va = UINT64_C(0x4D3352454D415032);
        /* A stale translation here would still read the first frame's value. */
        if (*(volatile uint64_t *)(uintptr_t)first_va !=
            UINT64_C(0x4D3352454D415032)) ok = false;
        /* The first frame must keep its own byte: a duplicate mapping would
         * have changed it. */
        if (*(volatile uint64_t *)(uintptr_t)(hhdm + first) !=
            UINT64_C(0x4D3352454D415031)) ok = false;
    }
    if (ok) ok = htmlk_vm_unmap(&vm_window, second_va);
    if (!htmlk_frame_release(&vm_registry, HTMLK_FRAME_DATA, second)) ok = false;
    if (!htmlk_frame_release(&vm_registry, HTMLK_FRAME_DATA, first)) ok = false;
    return ok && htmlk_vm_idle(&vm_window);
}

void htmlk_kernel_heap_vm_probe(const struct limine_memmap_response *map,
                                const struct limine_hhdm_response *hhdm) {
    if (map == 0 || hhdm == 0 || map->entries == 0 ||
        map->entry_count == 0 || map->entry_count > HTMLK_MAX_MEMORY_REGIONS) {
        failed("M3_VM_NO_MAP\n");
    }
    struct htmlk_phys_range ranges[HTMLK_MAX_MEMORY_REGIONS];
    for (uint64_t i = 0; i < map->entry_count; ++i) {
        if (map->entries[i] == 0) failed("M3_VM_NULL_REGION\n");
        ranges[i].base = map->entries[i]->base;
        ranges[i].length = map->entries[i]->length;
        ranges[i].type = map->entries[i]->type;
    }
    if (!htmlk_page_pool_init(ranges, map->entry_count, &vm_pool)) {
        failed("M3_VM_NO_USABLE_POOL\n");
    }
    if (hhdm->offset == 0 || (hhdm->offset & (HTMLK_PAGE_SIZE - 1)) != 0 ||
        hhdm->offset > UINT64_MAX - vm_pool.end_phys) {
        failed("M3_VM_BAD_HHDM\n");
    }
    uint64_t cr4 = 0;
    __asm__ volatile ("mov %%cr4, %0" : "=r"(cr4));
    if ((cr4 & (UINT64_C(1) << 12)) != 0) failed("M3_VM_LA57_UNSUPPORTED\n");
    /* Bit 63 of a present leaf is reserved unless EFER.NXE is set; enable it
     * from the CPU's own capability bit instead of assuming the bootloader did. */
    if (!nx_supported()) failed("M3_VM_NX_UNSUPPORTED\n");
    const uint64_t efer = read_msr(M3_VM_EFER_MSR);
    if ((efer & M3_VM_EFER_NXE) == 0) {
        write_msr(M3_VM_EFER_MSR, efer | M3_VM_EFER_NXE);
        if ((read_msr(M3_VM_EFER_MSR) & M3_VM_EFER_NXE) == 0) {
            failed("M3_VM_NX_ENABLE_FAILED\n");
        }
    }
    if (!htmlk_frames_init(&vm_registry, &vm_pool)) {
        failed("M3_VM_OWNER_INIT_FAILED\n");
    }
    const uint64_t hhdm_base = hhdm->offset;
    uint64_t root_phys = 0;
    uint64_t pdpt_phys = 0;
    uint64_t pd_phys = 0;
    uint64_t pt_phys = 0;
    if (!claim_table_frame(&root_phys) || !claim_table_frame(&pdpt_phys) ||
        !claim_table_frame(&pd_phys) || !claim_table_frame(&pt_phys)) {
        failed("M3_VM_TABLE_FRAMES_EXHAUSTED\n");
    }
    /* Every table frame is reached through the HHDM, so each alias must fit. */
    if (hhdm_base > UINT64_MAX - pt_phys - HTMLK_PAGE_SIZE ||
        hhdm_base > UINT64_MAX - root_phys - HTMLK_PAGE_SIZE) {
        failed("M3_VM_BAD_TABLE_FRAME\n");
    }
    uint64_t old_cr3 = 0;
    __asm__ volatile ("mov %%cr3, %0" : "=r"(old_cr3));
    const uint64_t old_root_phys = old_cr3 & HTMLK_VM_PHYS_MASK;
    if (old_root_phys == 0 ||
        hhdm->offset > UINT64_MAX - old_root_phys - HTMLK_PAGE_SIZE) {
        failed("M3_VM_BAD_CR3\n");
    }
    volatile uint64_t *old_root =
        (volatile uint64_t *)(uintptr_t)(hhdm_base + old_root_phys);
    volatile uint64_t *root = (volatile uint64_t *)(uintptr_t)(hhdm_base + root_phys);
    volatile uint64_t *pdpt = (volatile uint64_t *)(uintptr_t)(hhdm_base + pdpt_phys);
    volatile uint64_t *pd = (volatile uint64_t *)(uintptr_t)(hhdm_base + pd_phys);
    volatile uint64_t *pt = (volatile uint64_t *)(uintptr_t)(hhdm_base + pt_phys);

    for (unsigned i = 0; i < 512; ++i) root[i] = old_root[i];
    if (root[HTMLK_VM_SLOT] != 0) failed("M3_VM_SLOT_OCCUPIED\n");
    for (unsigned i = 0; i < 512; ++i) {
        pdpt[i] = 0;
        pd[i] = 0;
    }
    if (!htmlk_vm_init(&vm_window, &vm_registry, pt, pt_phys, HTMLK_VM_BASE,
                       true)) {
        failed("M3_VM_WINDOW_INIT_FAILED\n");
    }
    pdpt[0] = pd_phys | M3_VM_TABLE_RW;
    pd[0] = pt_phys | M3_VM_TABLE_RW;
    root[HTMLK_VM_SLOT] = pdpt_phys | M3_VM_TABLE_RW;
    if (!htmlk_heap_init_vm(&vm_heap, &vm_registry, hhdm_base, &vm_window)) {
        failed("M3_VM_HEAP_INIT_FAILED\n");
    }
    if (!htmlk_heap_idle(&vm_heap) || !htmlk_heap_validate(&vm_heap)) {
        failed("M3_VM_INIT_STATE_INVALID\n");
    }
    __asm__ volatile ("mov %0, %%cr3" : : "r"(root_phys) : "memory");
    report("M3_VM_ACTIVE\n");

    const char *failure = htmlk_kernel_heap_selftest(&vm_heap, report);
    if (failure != 0) failed(failure);
    htmlk_m3_job_worker_probe(&vm_heap);
    if (!htmlk_heap_idle(&vm_heap)) failed("M3_GUARDED_HEAP_BUSY\n");
    htmlk_m3_guarded_stack_probe(&vm_window);
    if (!htmlk_heap_idle(&vm_heap) || !htmlk_heap_validate(&vm_heap))
        failed("M3_GUARDED_HEAP_RESTORE\n");

    if (!alias_round_trip(hhdm_base)) failed("M3_VM_HHDM_ALIAS_FAILED\n");
    report("M3_VM_HHDM_ALIAS_OK\n");

    if (!remap_follows_frame(hhdm_base)) failed("M3_VM_REMAP_FAILED\n");
    report("M3_VM_REMAP_OK\n");

#ifdef HTMLK_M3_HEAP_VM_REVOKE_FAULT
    /* The window is drained, so this address has no translation at all. The CPU,
     * not a software check, must raise the page fault. */
    volatile uint64_t *revoked =
        (volatile uint64_t *)(uintptr_t)(HTMLK_VM_BASE + 3U * HTMLK_PAGE_SIZE);
    const uint64_t should_fault = *revoked;
    (void)should_fault;
    failed("M3_VM_REVOKED_PAGE_ACCESSIBLE\n");
#endif
#ifdef HTMLK_M3_HEAP_VM_NX_FAULT
    /* A live, writable, NX heap page: the byte is real valid code (`ret`), so
     * only the execute-disable bit can refuse the fetch. The control below clears
     * NX on the same leaf and executes the same byte successfully first, which
     * rules out "the code or the mapping was broken anyway". */
    unsigned char *code = htmlk_kalloc(&vm_heap, 64, 16);
    if (code == 0) failed("M3_VM_NX_ALLOC\n");
    code[0] = 0xC3;
    const uint64_t code_page =
        (uint64_t)(uintptr_t)code & ~(HTMLK_PAGE_SIZE - 1);
    const unsigned code_slot =
        (unsigned)((code_page - vm_window.base) / HTMLK_PAGE_SIZE);
    volatile uint64_t *code_leaf =
        &vm_window.pt[vm_window.first_index + code_slot];
    const uint64_t nx_entry = *code_leaf;
    if ((nx_entry & HTMLK_VM_ENTRY_NX) == 0) failed("M3_VM_NX_LEAF_FLAGS\n");
    *code_leaf = nx_entry & ~HTMLK_VM_ENTRY_NX; /* test-only control */
    __asm__ volatile ("invlpg (%0)" : : "r"((uintptr_t)code_page) : "memory");
    void (*execute)(void) = (void (*)(void))(uintptr_t)code;
    execute(); /* executes the RET and returns: the bytes and R/W are valid */
    report("M3_VM_NX_CONTROL_EXECUTED\n");
    *code_leaf = nx_entry;
    __asm__ volatile ("invlpg (%0)" : : "r"((uintptr_t)code_page) : "memory");
    execute();
    failed("M3_VM_NX_PAGE_EXECUTED\n");
#endif

    __asm__ volatile ("mov %0, %%cr3" : : "r"(old_cr3) : "memory");
    if (!htmlk_vm_idle(&vm_window)) failed("M3_VM_RESTORE_WINDOW_BUSY\n");
    if (!htmlk_frame_release(&vm_registry, HTMLK_FRAME_TABLE, pt_phys) ||
        !htmlk_frame_release(&vm_registry, HTMLK_FRAME_TABLE, pd_phys) ||
        !htmlk_frame_release(&vm_registry, HTMLK_FRAME_TABLE, pdpt_phys) ||
        !htmlk_frame_release(&vm_registry, HTMLK_FRAME_TABLE, root_phys)) {
        failed("M3_VM_TABLE_LEAK\n");
    }
    if (vm_registry.live != 0) failed("M3_VM_FRAME_LEAK\n");
    report("M3_VM_TABLE_FRAMES_RECLAIMED\n");
    report("M3_VM_NO_FRAME_LEAK\n");
}
