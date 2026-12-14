/* M3: bounded kernel virtual window over owned 4KiB frames.
 *
 * One caller-owned 512-entry leaf page table publishes at most
 * HTMLK_VM_MAX_PAGES owned DATA frames at fixed supervisor virtual addresses.
 * Every mutation is checked against the frame registry, so a page table entry
 * can never outlive the ownership that backs it.
 */
#include "kernel_vm.h"

/* Only IA-32e canonical addresses are accepted; a non-canonical base would make
 * every derived slot address unusable and could wrap into another slot. */
static bool canonical_address(uint64_t address) {
    const uint64_t sign = (address >> 47) & 1U;
    return (address >> 48) == (sign ? 0xffffU : 0U);
}

/* Single-page TLB invalidation. Compiled on the host too (the oracle never runs
 * it because `live` stays false there); in the guest it runs after every PTE
 * change, which is the documented requirement for a cached translation whose
 * entry was removed or replaced. */
static void flush_page(uint64_t address) {
    __asm__ volatile ("invlpg (%0)" : : "r"((uintptr_t)address) : "memory");
}

static uint64_t window_slot_address(const struct htmlk_vm *vm, unsigned slot) {
    return vm->base + (uint64_t)slot * HTMLK_PAGE_SIZE;
}

bool htmlk_vm_init(struct htmlk_vm *vm, struct htmlk_frame_registry *frames,
                   volatile uint64_t *pt, uint64_t pt_phys, uint64_t base,
                   bool live) {
    if (vm == 0) return false;
    vm->frames = 0;
    vm->pt = 0;
    vm->pt_phys = 0;
    vm->base = 0;
    vm->first_index = 0;
    vm->live = false;
    vm->mapped = 0;
    vm->guards = 0;
    for (unsigned i = 0; i < HTMLK_VM_MAX_PAGES; ++i) vm->phys[i] = 0;
    if (frames == 0 || pt == 0) return false;
    if (frames->base < HTMLK_PAGE_SIZE ||
        (frames->base & (HTMLK_PAGE_SIZE - 1)) != 0) return false;
    if (pt_phys == 0 || (pt_phys & (HTMLK_PAGE_SIZE - 1)) != 0 ||
        (pt_phys & ~HTMLK_VM_PHYS_MASK) != 0) return false;
    if ((base & (HTMLK_PAGE_SIZE - 1)) != 0 || !canonical_address(base)) {
        return false;
    }
    const unsigned first = (unsigned)((base >> 12) & 511U);
    if (first + HTMLK_VM_MAX_PAGES > 512U) return false;
    /* The leaf page table belongs to this window alone. */
    for (unsigned i = 0; i < 512U; ++i) pt[i] = 0;
    vm->frames = frames;
    vm->pt = pt;
    vm->pt_phys = pt_phys;
    vm->base = base;
    vm->first_index = first;
    vm->live = live;
    return true;
}

bool htmlk_vm_map(struct htmlk_vm *vm, uint64_t phys, uint64_t *va_out) {
    if (vm == 0 || vm->pt == 0 || vm->frames == 0 || va_out == 0) return false;
    if (phys == 0 || (phys & (HTMLK_PAGE_SIZE - 1)) != 0 ||
        (phys & ~HTMLK_VM_PHYS_MASK) != 0) return false;
    if (!htmlk_frame_owned_by(vm->frames, HTMLK_FRAME_DATA, phys)) return false;
    for (unsigned i = 0; i < HTMLK_VM_MAX_PAGES; ++i) {
        if (vm->phys[i] == phys) return false; /* one frame, one window slot */
    }
    for (unsigned i = 0; i < HTMLK_VM_MAX_PAGES; ++i) {
        if (vm->phys[i] != 0 || (vm->guards & (1U << i))) continue;
        const unsigned index = vm->first_index + i;
        if (vm->pt[index] != 0) return false; /* unexpected table content */
        vm->pt[index] = phys | HTMLK_VM_LEAF_FLAGS;
        vm->phys[i] = phys;
        vm->mapped++;
        const uint64_t address = window_slot_address(vm, i);
        if (vm->live) flush_page(address);
        *va_out = address;
        return true;
    }
    return false; /* window has no free slot */
}

bool htmlk_vm_map_guarded(struct htmlk_vm *vm, uint64_t phys, uint64_t *va_out) {
    if (!va_out || !htmlk_vm_validate(vm) || !phys ||
        (phys & ~HTMLK_VM_PHYS_MASK) ||
        !htmlk_frame_owned_by(vm->frames, HTMLK_FRAME_DATA, phys)) return false;
    for (unsigned i = 0; i < HTMLK_VM_MAX_PAGES; ++i)
        if (vm->phys[i] == phys) return false;
    for (unsigned i = 0; i + 1 < HTMLK_VM_MAX_PAGES; ++i) {
        const uint32_t pair = 3U << i;
        if ((vm->guards & pair) || vm->phys[i] || vm->phys[i + 1]) continue;
        /* Full validation established both free PTEs are zero. Publish only
         * the upper page; never create a mapping for the lower guard. */
        vm->guards |= 1U << i;
        vm->phys[i + 1] = phys;
        vm->pt[vm->first_index + i + 1] = phys | HTMLK_VM_LEAF_FLAGS;
        ++vm->mapped;
        const uint64_t va = window_slot_address(vm, i + 1);
        if (vm->live) {
            flush_page(va - HTMLK_PAGE_SIZE);
            flush_page(va);
        }
        *va_out = va;
        return true;
    }
    return false;
}

static bool unmap_page(struct htmlk_vm *vm, uint64_t va, bool guarded) {
    if (vm == 0 || vm->pt == 0 || vm->frames == 0) return false;
    if ((va & (HTMLK_PAGE_SIZE - 1)) != 0) return false;
    if (va < vm->base) return false;
    const uint64_t offset = va - vm->base;
    if (offset >= (uint64_t)HTMLK_VM_MAX_PAGES * HTMLK_PAGE_SIZE) return false;
    const unsigned slot = (unsigned)(offset / HTMLK_PAGE_SIZE);
    const bool has_guard = slot != 0 && (vm->guards & (1U << (slot - 1))) != 0;
    if (guarded != has_guard || (vm->guards & (1U << slot))) return false;
    const unsigned index = vm->first_index + slot;
    const uint64_t phys = vm->phys[slot];
    const uint64_t entry = vm->pt[index];
    if (phys == 0 || entry == 0) return false;
    if ((entry & (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW |
                  HTMLK_VM_ENTRY_USER)) !=
        (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW)) return false;
    if ((entry & HTMLK_VM_ENTRY_NX) == 0) return false;
    if ((entry & HTMLK_VM_PHYS_MASK) != phys) return false;
    /* Remove-entry -> flush -> drop-reference: a frame that is no longer owned
     * as DATA must not keep a live translation, so refuse rather than leave a
     * stale mapping over memory someone else may now own. */
    if (!htmlk_frame_owned_by(vm->frames, HTMLK_FRAME_DATA, phys)) return false;
    vm->pt[index] = 0;
    if (vm->live) flush_page(va);
    vm->phys[slot] = 0;
    vm->mapped--;
    if (guarded) vm->guards &= ~(1U << (slot - 1));
    return true;
}

bool htmlk_vm_unmap(struct htmlk_vm *vm, uint64_t va) {
    return unmap_page(vm, va, false);
}
bool htmlk_vm_unmap_guarded(struct htmlk_vm *vm, uint64_t va) {
    return htmlk_vm_validate(vm) && unmap_page(vm, va, true);
}

uint64_t htmlk_vm_translate(const struct htmlk_vm *vm, uint64_t va) {
    if (vm == 0 || vm->pt == 0) return 0;
    if (va < vm->base) return 0;
    const uint64_t offset = va - vm->base;
    if (offset >= (uint64_t)HTMLK_VM_MAX_PAGES * HTMLK_PAGE_SIZE) return 0;
    const unsigned slot = (unsigned)(offset / HTMLK_PAGE_SIZE);
    const uint64_t entry = vm->pt[vm->first_index + slot];
    if ((entry & HTMLK_VM_ENTRY_PRESENT) == 0) return 0;
    return entry & HTMLK_VM_PHYS_MASK;
}

uint64_t htmlk_vm_entry(const struct htmlk_vm *vm, uint64_t va) {
    if (vm == 0 || vm->pt == 0) return 0;
    if (va < vm->base) return 0;
    const uint64_t offset = va - vm->base;
    if (offset >= (uint64_t)HTMLK_VM_MAX_PAGES * HTMLK_PAGE_SIZE) return 0;
    const unsigned slot = (unsigned)(offset / HTMLK_PAGE_SIZE);
    return vm->pt[vm->first_index + slot];
}

bool htmlk_vm_idle(const struct htmlk_vm *vm) {
    if (vm == 0 || vm->pt == 0) return false;
    return vm->mapped == 0 && vm->guards == 0;
}

bool htmlk_vm_validate(const struct htmlk_vm *vm) {
    if (vm == 0 || vm->pt == 0 || vm->frames == 0) return false;
    if (vm->mapped > HTMLK_VM_MAX_PAGES) return false;
    if ((vm->base & (HTMLK_PAGE_SIZE - 1)) != 0 ||
        !canonical_address(vm->base)) return false;
    if (vm->first_index > 512U - HTMLK_VM_MAX_PAGES ||
        vm->first_index != ((vm->base >> 12) & 511U)) return false;
    if (vm->guards & ~((1U << (HTMLK_VM_MAX_PAGES - 1U)) - 1U)) return false;
    for (unsigned i = 0; i + 1 < HTMLK_VM_MAX_PAGES; ++i) {
        if (!(vm->guards & (1U << i))) continue;
        if (vm->phys[i] || vm->pt[vm->first_index + i] ||
            !vm->phys[i + 1] || (vm->guards & (1U << (i + 1)))) return false;
    }
    /* Entries outside the window are not ours to use. */
    for (unsigned i = 0; i < 512U; ++i) {
        if (i >= vm->first_index && i < vm->first_index + HTMLK_VM_MAX_PAGES) {
            continue;
        }
        if (vm->pt[i] != 0) return false;
    }
    const uint64_t allowed = HTMLK_VM_PHYS_MASK | HTMLK_VM_ENTRY_NX |
                             HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW |
                             HTMLK_VM_ENTRY_USER | HTMLK_VM_ENTRY_ACCESSED |
                             HTMLK_VM_ENTRY_DIRTY;
    uint32_t mapped = 0;
    for (unsigned slot = 0; slot < HTMLK_VM_MAX_PAGES; ++slot) {
        const uint64_t entry = vm->pt[vm->first_index + slot];
        if (entry == 0) {
            if (vm->phys[slot] != 0) return false;
            continue;
        }
        if ((entry & ~allowed) != 0) return false;
        if ((entry & (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW |
                      HTMLK_VM_ENTRY_NX)) !=
            (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW | HTMLK_VM_ENTRY_NX)) {
            return false;
        }
        if ((entry & HTMLK_VM_ENTRY_USER) != 0) return false;
        if ((entry & UINT64_C(0x80)) != 0) return false; /* 2MiB leaf here */
        const uint64_t phys = entry & HTMLK_VM_PHYS_MASK;
        if (phys == 0 || phys != vm->phys[slot]) return false;
        if (!htmlk_frame_owned_by(vm->frames, HTMLK_FRAME_DATA, phys)) {
            return false;
        }
        for (unsigned other = 0; other < slot; ++other) {
            if (vm->phys[other] == phys) return false;
        }
        mapped++;
    }
    return mapped == vm->mapped;
}
