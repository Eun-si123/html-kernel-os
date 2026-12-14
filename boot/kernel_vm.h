/* M3: bounded kernel virtual window over owned 4KiB frames.
 *
 * This is the bridge between the M3 frame registry (`boot/frame_owner.c`) and
 * a page table: a caller-owned 512-entry leaf PT maps at most
 * HTMLK_VM_MAX_PAGES owned DATA frames at fixed, non-overlapping supervisor
 * virtual addresses, so a heap block can be addressed through a kernel virtual
 * address instead of the bootloader's HHDM alias.
 *
 * Deliberately not a general-purpose VM allocator: one fixed window, one leaf
 * page table, no growth, no ring3 reachability, no SMP, no PCID and no page
 * table hierarchy of its own (the caller owns the parent entries). The pure
 * functions below never allocate, never touch a physical address implicitly and
 * are identical on the host oracle and in the native probe; only the TLB
 * instruction is gated behind the caller-declared `live` flag.
 *
 * Invariants enforced here (and re-checked by htmlk_vm_validate):
 *  - Only a frame the registry currently owns as HTMLK_FRAME_DATA may be
 *    mapped, and the same physical frame may never be mapped twice (no alias).
 *  - Every leaf is supervisor RW data and NX: this window is never executable
 *    and never reachable from ring3.
 *  - Unmap requires the exact virtual address, the exact physical frame and
 *    live DATA ownership; the PTE is cleared and the TLB entry invalidated
 *    *before* the caller is allowed to return the frame to the registry, which
 *    is the remove-entry -> flush -> drop-reference order real kernels use.
 *  - Entries outside the window inside the caller-owned PT stay zero, so the
 *    window cannot silently grow.
 */
#ifndef HTMLK_KERNEL_VM_H
#define HTMLK_KERNEL_VM_H

#include <stdbool.h>
#include <stdint.h>

#include "frame_owner.h"
#include "page_pool.h"

/* Window size in 4KiB leaves. The frame registry itself holds only
 * HTMLK_POOL_PAGES pages, so a window larger than the registry could never be
 * filled by this kernel. */
#define HTMLK_VM_MAX_PAGES 16U
/* PML4 slot 384 (0xffffc00000000000) is unused by Limine's HHDM (slot 256),
 * the higher-half kernel image (slot 511) and the M3 private paging probe
 * (slot 320). The probe still verifies the slot is empty before wiring. */
#define HTMLK_VM_SLOT 384U
#define HTMLK_VM_BASE UINT64_C(0xFFFFC00000000000)

#define HTMLK_VM_ENTRY_PRESENT UINT64_C(1)
#define HTMLK_VM_ENTRY_RW UINT64_C(2)
#define HTMLK_VM_ENTRY_USER UINT64_C(4)
#define HTMLK_VM_ENTRY_ACCESSED UINT64_C(32)
#define HTMLK_VM_ENTRY_DIRTY UINT64_C(64)
#define HTMLK_VM_ENTRY_NX (UINT64_C(1) << 63)
#define HTMLK_VM_PHYS_MASK UINT64_C(0x000FFFFFFFFFF000)

/* Present, writable, supervisor-only and execute-disabled. */
#define HTMLK_VM_LEAF_FLAGS \
    (HTMLK_VM_ENTRY_PRESENT | HTMLK_VM_ENTRY_RW | HTMLK_VM_ENTRY_NX)

struct htmlk_vm {
    struct htmlk_frame_registry *frames;
    volatile uint64_t *pt;
    uint64_t pt_phys;
    uint64_t base;      /* virtual address of window slot 0 */
    unsigned first_index; /* leaf index of window slot 0 inside pt */
    bool live;          /* PT is reachable from the active CR3: flush TLBs */
    uint32_t mapped;
    uint32_t guards; /* bit i: slot i reserved unmapped, i+1 is its stack */
    uint64_t phys[HTMLK_VM_MAX_PAGES]; /* 0 == slot free */
};

/* Zeroes the caller's PT and adopts it. Fails closed on null arguments, a
 * registry that is not page aligned/has no base, a misaligned or out-of-range
 * PT physical address, a non-canonical or misaligned window base, or a window
 * that would run past the 512-entry leaf. A failed (re)initialization leaves an
 * empty, unwired descriptor. */
bool htmlk_vm_init(struct htmlk_vm *vm, struct htmlk_frame_registry *frames,
                   volatile uint64_t *pt, uint64_t pt_phys, uint64_t base,
                   bool live);

/* Maps one owned DATA frame at the first free window slot and returns its
 * virtual address. Rejects null/misaligned/zero/out-of-range physical
 * addresses, frames the registry does not own as DATA, a frame that is already
 * mapped (no aliasing), a slot whose PTE was not left zero (table drift) and a
 * window with no free slot. */
bool htmlk_vm_map(struct htmlk_vm *vm, uint64_t phys, uint64_t *va_out);

/* Map one owned DATA frame with a reserved, non-present page directly below
 * it. Ordinary map/unmap cannot consume either half of the pair.
 * Caller owns the backing frame and must unmap before releasing it. */
bool htmlk_vm_map_guarded(struct htmlk_vm *vm, uint64_t phys, uint64_t *va_out);
bool htmlk_vm_unmap_guarded(struct htmlk_vm *vm, uint64_t va);

/* Unmaps exactly one live window slot: the address must be slot-aligned inside
 * this window, the leaf must be present, the mapped frame must match the entry
 * and must STILL be owned as DATA. Clears the leaf, invalidates the TLB entry
 * when the window is live, then frees the slot. */
bool htmlk_vm_unmap(struct htmlk_vm *vm, uint64_t va);

/* Physical frame translated by `va` (any address inside a window page), 0 when
 * that page has no live entry or `va` is outside the window. */
uint64_t htmlk_vm_translate(const struct htmlk_vm *vm, uint64_t va);

/* Raw leaf entry for host/guest evidence checks; 0 outside the window. */
uint64_t htmlk_vm_entry(const struct htmlk_vm *vm, uint64_t va);

/* True only when no slot is mapped (leak gate). */
bool htmlk_vm_idle(const struct htmlk_vm *vm);

/* Full audit: every in-window leaf is present|RW|NX|supervisor with a maskable
 * physical address, no duplicate physical frames, every mapped frame still
 * owned as DATA, slot bookkeeping matches the leaves, and every out-of-window
 * leaf is still zero. Accessed/Dirty bits the CPU sets are tolerated. */
bool htmlk_vm_validate(const struct htmlk_vm *vm);

#endif
