#ifndef HTMLK_KERNEL_VM_PROBE_H
#define HTMLK_KERNEL_VM_PROBE_H

struct limine_memmap_response;
struct limine_hhdm_response;

/* Only built for the explicit --heap-vm-probe image, before kernel_main().
 *
 * Claims the four TABLE frames a private copy of the active PML4 needs, wires
 * the bounded kernel window into that copy, switches CR3 to it and then runs the
 * shared heap scenario on real owned frames whose payload addresses come from
 * the window's page table entries. Real guest writes/reads therefore go through
 * the CPU's translation, the HHDM alias of the same frame is compared against the
 * window, a reused window slot is proven to follow its new frame, and every
 * mapping is dropped before the frame returns to the registry.
 *
 * Fault-injection builds keep the same scenario and then provoke exactly one
 * genuine CPU #PF before the HTML-derived kernel runs: a read of a revoked
 * window address (HTMLK_M3_HEAP_VM_REVOKE_FAULT) or an instruction fetch from a
 * live, NX, writable heap page (HTMLK_M3_HEAP_VM_NX_FAULT). Both require the
 * installed M3 IDT and are expected to fail-stop.
 */
void htmlk_kernel_heap_vm_probe(const struct limine_memmap_response *memory_map,
                                const struct limine_hhdm_response *hhdm);

#endif
