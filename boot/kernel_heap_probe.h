#ifndef HTMLK_KERNEL_HEAP_PROBE_H
#define HTMLK_KERNEL_HEAP_PROBE_H

struct limine_memmap_response;
struct limine_hhdm_response;

/* Only built for the explicit --heap-probe test image, before kernel_main().
 * Claims real owned physical frames through the Limine HHDM, then runs actual
 * allocate/write/read/free/reuse/coalesce/corruption/headroom controls against
 * the bounded kernel heap and drains every frame back to the registry.
 */
void htmlk_kernel_heap_probe(const struct limine_memmap_response *memory_map,
                             const struct limine_hhdm_response *hhdm);

#endif
