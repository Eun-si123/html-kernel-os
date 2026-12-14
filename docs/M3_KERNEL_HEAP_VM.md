# M3 — kernel heap over a bounded kernel virtual window

Opt-in (`scripts/build_boot.py --heap-vm-probe`) inside the prototype. It is not
a general-purpose VM allocator and it is not reachable from Ring 3.

`docs/M3_KERNEL_HEAP.md` describes the allocator itself: at most 16 owned 4KiB
DATA frames, per-block magic/checksum/tail canary, coalescing and release of
wholly free trailing frames. Until this change every payload was addressed
through the bootloader's HHDM alias (`htmlk_hhdm_offset + physical`), so no page
table was involved in a heap access. This document describes the layer that
connects that allocator to the M3 paging and frame-ownership code: owned frames
are published at fixed kernel virtual addresses, the CPU translates them, and the
mapping is torn down before the frame returns to the registry.

## What is added

| File | Role |
| --- | --- |
| `boot/kernel_vm.h`, `boot/kernel_vm.c` | Bounded 16-slot virtual window over a caller-owned 512-entry leaf PT: `htmlk_vm_map`, `htmlk_vm_unmap`, `htmlk_vm_translate`, `htmlk_vm_entry`, `htmlk_vm_validate`, `htmlk_vm_idle`. Pure C11, host-testable, one `invlpg` per PTE change when the window is declared live. |
| `boot/kernel_heap.c` | Optional window: `htmlk_heap_init_vm()` maps each claimed frame and serves payloads from the window address; `heap_reclaim_frames()` unmaps (and flushes) before returning the frame. `htmlk_heap_init()` is unchanged and still the HHDM path. |
| `boot/kernel_heap_selftest.c` | The same scenario now also runs when a window is attached, plus a window phase (leaf flags, frame identity, aliasing, unmap-before-release, slot residue). Frame capacity is derived from the registry instead of hard-coded, so a window-backed heap drains 12 DATA frames and the HHDM heap drains 16. |
| `boot/kernel_vm_probe.c` | Guest probe: claims the four TABLE frames, copies the active PML4, wires the window, switches CR3, runs the scenario, compares the window against the HHDM alias of the same frame, proves a reused slot follows its new frame, restores CR3 and returns every table frame. |
| `boot/frame_owner.c` | Read-only `htmlk_frame_owned_by()` so the window can refuse to map or unmap a frame whose owner already changed. |
| `scripts/build_boot.py` | `--heap-vm-probe`, `--heap-vm-revoke-fault`, `--heap-vm-nx-fault`, `--heap-vm-guard-fault` with the same fail-closed exclusivity checks as the other proof images. |

Window geometry: PML4 slot 384 → base `0xffffc00000000000`, leaves 0..15 →
64 KiB of supervisor read/write **non-executable** data. Slot 256 is Limine's
HHDM, slot 511 the higher-half kernel image and slot 320 the private paging
probe; the probe still refuses to run if slot 384 is already occupied.

## Invariants (each one is checked in code, not only documented)

1. **One owner per frame, no alias.** `htmlk_vm_map` accepts a physical address
   only if `htmlk_frame_owned_by(registry, HTMLK_FRAME_DATA, phys)` is true and
   refuses a frame that is already mapped in the window for any slot.
   `htmlk_vm_validate` re-walks all 16 leaves and rejects duplicates.
2. **The window is data, never code, never user.** Every leaf must have
   `P|RW|NX` and `US=0`, no `PS` (2MiB-leaf) bit, and no bits outside
   `PHYS_MASK|NX|P|RW|US|A|D` (the last two are what the CPU may set). The guest
   proves the NX consequence on the CPU: an instruction fetch from a live
   writable heap page raises a real `#PF` with error `0x11`.
3. **Remove entry → flush → drop the reference.** `htmlk_vm_unmap` requires the
   exact slot address, the exact frame in the leaf, and *live DATA ownership*;
   it clears the leaf, runs `invlpg` for that address, then frees the slot.
   `htmlk_kfree` only returns the frame to the registry afterwards. Releasing the
   frame first makes the unmap refuse, and the host oracle asserts that ordering
   explicitly. This is the order real kernels use for page-table updates
   (Linux `cachetlb.rst`; Project Zero's mremap write-up states the same three
   steps for a single page and its page table).
4. **A reused slot is not a stale translation.** A slot address may be handed to
   a different frame once it is free; the guest writes through a slot, unmaps,
   remaps another frame at the same address, writes again and reads back the new
   value while the first frame keeps its own byte.
5. **The window is bounded and does not grow.** `htmlk_vm_init` zeroes the whole
   leaf and `htmlk_vm_validate` requires every leaf outside the 16-slot window to
   stay zero, so a stray entry cannot widen it. Slots are allocated first-fit;
   a full window returns `false` instead of borrowing another address.
6. **No frame leak.** `htmlk_heap_idle` requires zero owned frames, zero live
   blocks, zero payload bytes, an idle window and the registry back at the frame
   count it had before the heap started (4 table frames in the window image, 0 in
   the HHDM image). The guest asserts `registry.live == 0` after the table frames
   are returned.
7. **NX must be enabled before bit 63 is used.** A present leaf with bit 63 set
   is a reserved-bit violation when `IA32_EFER.NXE=0`, which would fault on
   every access. The probe checks `CPUID.80000001H:EDX[20]`, reads
   `IA32_EFER`, sets `NXE` if needed and re-reads it; failure is a distinct
   fail-closed marker (`M3_VM_NX_UNSUPPORTED` / `M3_VM_NX_ENABLE_FAILED`).
8. **Only the private root is edited.** The active Limine root is copied into an
   owned TABLE frame and the window is wired into that copy; the original root is
   never written. `paging_probe`'s "no edits to Limine's active CR3 tree" rule is
   kept.
9. **The restore leaves no translation behind.** Window leaves never set the
   global bit, and the probe restores the original CR3 before returning the four
   page-table frames, so no non-global window entry survives the CR3 load. The
   probe also requires the window to be idle before restoring.

## Evidence

### Host oracle (GCC UBSan + ASan, -O0 and -O3)

`tests/test_kernel_heap_vm.py` and `scripts/test_m3_heap.py` build
`boot/page_pool.c`, `boot/frame_owner.c`, `boot/kernel_vm.c`,
`boot/kernel_heap.c`, `boot/kernel_heap_selftest.c` and
`tests/native/test_kernel_heap_vm.c` with `-fsanitize=undefined,address
-fno-sanitize-recover=all`, over a real mapped 16-page window, a real
page-aligned arena and a real 512-entry page table, and require exactly
`M3 KERNEL HEAP VM HOST CONTRACT PASS`. The oracle also covers: misaligned
window/PT/HHDM bases, a non-canonical window base, adopting a window of another
registry, adopting a non-empty window, a heap started while a DATA frame is
already handed out, mapping a TABLE frame, duplicate frames, a full registry, and
the unmap-after-release ordering.

### Native BIOS QEMU (`scripts/test_m3_heap.py`)

| Image | Required result |
| --- | --- |
| `--heap-vm-probe` | exit 33 and exactly `M3_VM_ACTIVE`, the nine heap phase markers (including `M3_HEAP_HANDLES_OK` and `M3_HEAP_JOBS_OK`), `M3_VM_WINDOW_OK`, `M3_HEAP_NO_LEAK`, `M3_VM_HHDM_ALIAS_OK`, `M3_VM_REMAP_OK`, `M3_VM_TABLE_FRAMES_RECLAIMED`, `M3_VM_NO_FRAME_LEAK`, then the unchanged HTML-derived kernel output |
| same source, one HTML line changed | the altered kernel text prints after the same markers and the ISO bytes differ (source provenance) |
| `--heap-vm-probe --exception-idt --heap-vm-revoke-fault` | one genuine CPU `#PF`: `V=0E`, error `0x0`, `CR2=0xFFFFC00000003000` (window slot 3, drained), exit 45 |
| `--heap-vm-probe --exception-idt --heap-vm-nx-fault` | `M3_VM_NX_CONTROL_EXECUTED` first (the same `RET` byte executes once the test-only control clears NX), then one genuine CPU `#PF`: error `0x11` (present, instruction fetch), `RIP == CR2` at the heap payload in window slot 0, exit 45 |

The plain `--heap-probe` image is still proven in the same run, so the HHDM path
did not regress.

Fault exit codes are distinct: 33 pass, 45 M3 CPU exception panic, 59 heap probe
failure, 67 window probe failure.

### CLI exclusivity

`--heap-probe` + `--heap-vm-probe`, `--heap-vm-probe` + `--memory-probe`,
`--heap-vm-probe` + `--paging-probe`, a window fault image without
`--exception-idt`, and combinations of fault images are refused before an ISO is
written.

## Limitations (deliberate, and what would have to change)

- **One window, 16 slots, one leaf.** No `vmalloc`-style address-space allocator,
  no growth, no per-allocation pages, no fragmentation policy beyond first-fit.
  The window size equals the frame registry size, so a request that needs a
  17th page fails instead of finding more address space.
- **Four TABLE frames are spent up front** (PML4 copy, PDPT, PD, leaf), so a
  window-backed heap can claim 12 of the 16 registry pages. The selftest derives
  this from the registry rather than assuming it.
- **No SMP, PCID or INVPCID.** The window invalidates with `invlpg` on the CPU it
  runs on; a second CPU's TLB would need a shootdown. PCID reuse and global pages
  are not implemented, so no per-PCID flush question arises.
- **No huge pages, no page-fault-driven population.** Every leaf is 4KiB and is
  written eagerly; there is no demand paging, swap, COW or `set_memory_*`
  permission flipping. The only permission change in the tree is the NX control
  used by the fault image, which is test-only code.
- **The heap still never spans a frame with a block** (max payload 4016 bytes)
  and alignment above 2048 is refused, so the window only needs to map whole
  frames.
- **Ring 3 is not involved.** Leaves are supervisor-only; no user mapping, no
  kernel-to-user copy, no `SMAP`/`SMEP` policy.
- **The probe restores the original CR3 and returns its table frames**, so this is
  a boot-time proof, not a permanent kernel address-space layout. A later
  milestone (N5/M6) would have to decide the real kernel VA layout and keep the
  window alive across tasks.
- **UBSan and ASan cannot both run in every environment.** CI runs the documented
  `-fsanitize=undefined,address` build; a sandbox that cannot reserve the ASan
  shadow (`ReserveShadowMemoryRange failed ... errno: 12`) can run the same gate
  with `--sanitizers undefined`, which the script prints explicitly.

## References consulted while designing the invariants

- Linux kernel, *Kernel Page Tables* — the vmalloc area's page tables are created
  and torn down at runtime while the rest of the kernel mappings stay static;
  `set_memory_*()` flushes the TLB before returning so the new permissions are in
  effect. <https://docs.kernel.org/mm/kernel-page-tables.html>
- Linux kernel, *Cache and TLB Flushing Under Linux* — page-table changes must be
  followed by a TLB flush; `flush_tlb_page` is the single-page case.
  <https://docs.kernel.org/core-api/cachetlb.html>
- Linux kernel, *The TLB* (x86) — `invlpg` versus a full CR3 reload for a range.
  <https://docs.kernel.org/arch/x86/tlb.html>
- Project Zero, *Taking a page from the kernel's book: A TLB issue in mremap()* —
  remove the entry, keep the page reference, flush, then drop the reference.
  <https://projectzero.google/2019/01/taking-page-from-kernels-book-tlb-issue.html>
- Intel SDM Vol. 3A §4.6/§5.13 and IA32_EFER — bit 63 is reserved unless
  `EFER.NXE=1`; an execute-disable leaf makes an instruction fetch fault.
- EDK2 `X64/VirtualMemory.c` — the XD bit is only valid after `EFER.NXE` is set.
- OSDev TLB article — `invlpg` for small mapping changes; a missing flush leaves
  the old translation live.


## Dedicated guarded kernel stacks

After the heap worker and lifecycle probes return the heap to its
baseline, the virtual window is used exclusively for a separate
guarded stack scenario. The VM reservation bitmap identifies a
non-present leaf immediately below each stack mapping.
`htmlk_vm_map_guarded` requires a live owned DATA frame and two
adjacent free virtual slots, publishes only the upper 4KiB page
(supervisor RW, NX), and reserves the lower slot. Ordinary map skips
reserved leaves, ordinary unmap refuses the upper member, and
`htmlk_vm_unmap_guarded` removes the upper translation and flushes
it before dropping the reservation. The validator rejects an occupied
guard, absent backing stack, overlapping pairs and out-of-range
reservation bits. At most eight pairs fit the sixteen-slot window.
The caller retains frame ownership until after unmap; the window is
not a concurrent allocator and must not be used by the heap while
dedicated stack mappings are live.

The guest first claims enough pressure frames that only three of four
stack allocations can succeed. It requires all three mapped stacks
and guards to be rolled back, then releases pressure and allocates four
full-page stacks. Each has its own unmapped lower 4KiB guard and existing
software boundary sentinel. The real cooperative dispatcher runs all
four contexts, two yields and one exit each, verifies local addresses
and preserved stack tokens, and rejects ordinary allocations into the
reserved guards. After retiring each context on the scheduler stack,
it clears the mapped stack, unmaps it and releases its frame.
The entire VM and frame registry must return to baseline before
resuming the original heap-window checks.

New normal trace markers: `M3_GUARDED_STACKS_ROLLBACK_OK`,
`M3_GUARDED_STACKS_MAPPED`, `M3_GUARDED_STACKS_EXECUTED`,
`M3_GUARDED_STACKS_RECLAIMED`.

Two fault images independently verify real CPU enforcement:

| Flags in addition to `--heap-vm-probe --exception-idt` | Required result |
| --- | --- |
| `--heap-vm-guard-fault` | Running task explicitly writes into its lower guard; #PF error 2, CR2 = 0xFFFFC00000000FF8, exit 45. |
| `--heap-vm-guard-fault --tss-ist` | Running task deliberately sets RSP at the lower stack boundary and executes PUSH. Same exact #PF and CR2, plus `M3_IST_PF_STACK_OK` from the independent page-fault IST2. |

These tests halt on the intentional kernel fault, rather than attempt
to resume a damaged context. The ordinary two-stack and four-stack
heap-backed scenarios still use their original software guards.
Guard pages protect this virtual boundary, not arbitrary wild pointers,
the HHDM alias of the physical stack frame, or stack jumps across a
guard page. No user ABI, SMP protection, recoverable kernel stack
overflow or physical-hardware proof is implied. Normal boot is unchanged.

Host ASan/UBSan checks at -O0/-O3 fill all eight guard pairs, reject
overlap and corruption, reuse a released pair, and restore the idle
window. `python3 scripts/test_m3_heap.py` runs the complete BIOS QEMU
proof, including both fault images and the directly emitted HTMLK kernel.
