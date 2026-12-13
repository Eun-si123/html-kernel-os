/* M3: deliberately bounded kernel heap over the owned 4KiB frame registry.
 *
 * Pure C11 with no IO, libc, floating point or implicit physical access. Every
 * byte the allocator touches is reached through the caller-supplied HHDM base
 * (or, with `htmlk_heap_init_vm`, through a bounded kernel virtual window that
 * maps the same owned frames), so the same code is exercised by host tests
 * (base 0 over a real page-aligned arena) and by the opt-in native QEMU probes
 * (real Limine HHDM, and a private page table with CR3 switched to it).
 *
 * This is NOT a general-purpose virtual memory manager: the arena is at most
 * HTMLK_HEAP_MAX_FRAMES owned pages, blocks never span a frame boundary, and a
 * single frame is never split between two owners.
 */
#ifndef HTMLK_KERNEL_HEAP_H
#define HTMLK_KERNEL_HEAP_H

#include <stdbool.h>
#include <stdint.h>

#include "frame_owner.h"
#include "kernel_vm.h"
#include "page_pool.h"

#define HTMLK_HEAP_MAX_FRAMES 16U
/* Registry frames owned by the window this heap may be attached to: the PML4
 * copy, PDPT, PD and leaf PT are HTMLK_FRAME_TABLE pages, so a window-backed
 * heap starts with that many frames already owned and can claim the rest. */
#define HTMLK_HEAP_VM_TABLE_FRAMES 4U
/* Header words: magic, block_size, payload_size, payload_offset, align, flags,
 * checksum, reserved. A block carries a 64-byte header and an 8-byte tail
 * canary, and all block sizes are multiples of 16 bytes. */
#define HTMLK_HEAP_HEADER_SIZE 64U
#define HTMLK_HEAP_TAIL_SIZE 8U
#define HTMLK_HEAP_MIN_BLOCK 80U
/* A payload always sits behind its own header inside one frame, so the largest
 * supportable power-of-two alignment is half a page; page alignment itself is
 * refused rather than silently approximated. */
#define HTMLK_HEAP_MAX_ALIGN (HTMLK_PAGE_SIZE / 2U)
/* Largest single payload that can ever fit inside one 4KiB frame. */
#define HTMLK_HEAP_MAX_PAYLOAD (HTMLK_PAGE_SIZE - HTMLK_HEAP_MIN_BLOCK)

#define HTMLK_HEAP_BLOCK_MAGIC UINT64_C(0x4D334B4845415031) /* "M3KHEAP1" */
#define HTMLK_HEAP_FREE_MAGIC UINT64_C(0x4D334B4652454531)  /* "M3KFREE1" */
#define HTMLK_HEAP_TAIL_MAGIC UINT64_C(0x4D334B5441494C31)  /* "M3KTAIL1" */

#define HTMLK_HEAP_FLAG_FREE 0U
#define HTMLK_HEAP_FLAG_USED 1U

struct htmlk_heap {
    struct htmlk_frame_registry *frames;
    uint64_t hhdm;
    /* Optional kernel virtual window. When present, every owned frame is
     * published in `vm` and its payloads are reached through `va[]` instead of
     * the HHDM alias; the frame is unmapped before it is released. */
    struct htmlk_vm *vm;
    uint64_t phys[HTMLK_HEAP_MAX_FRAMES];
    uint64_t va[HTMLK_HEAP_MAX_FRAMES];
    uint32_t frame_count;
    uint32_t live_blocks;
    uint64_t live_payload;
    uint8_t frame_baseline; /* registry frames owned before this heap started */
};

/* Fails closed on null arguments, a misaligned HHDM base, an
 * uninitialized/already-claimed registry, or a failed first-frame state. A
 * failed reinitialization leaves an empty heap, never a stale arena. */
bool htmlk_heap_init(struct htmlk_heap *heap,
                     struct htmlk_frame_registry *frames, uint64_t hhdm_offset);

/* Same contract plus an optional kernel virtual window (`vm`, may be 0 for the
 * plain HHDM path). When a window is given it must be initialized, must use the
 * same registry and must be empty; the heap then maps each claimed frame into
 * it and serves payload addresses from that window. */
bool htmlk_heap_init_vm(struct htmlk_heap *heap,
                        struct htmlk_frame_registry *frames,
                        uint64_t hhdm_offset, struct htmlk_vm *vm);

/* Returns a zeroed, `align`-aligned payload of exactly `size` bytes, or 0.
 * `size` must be 1..HTMLK_HEAP_MAX_PAYLOAD; `align` must be a power of two in
 * 1..HTMLK_HEAP_MAX_ALIGN. Frames are claimed from the registry only as needed;
 * when the registry is exhausted the request fails without corrupting the heap
 * (out-of-memory is a clean NULL, not a partial allocation). */
void *htmlk_kalloc(struct htmlk_heap *heap, uint64_t size, uint64_t align);

/* Releases exactly the pointer returned by htmlk_kalloc. Rejects NULL, pointers
 * outside the arena, pointers to a free block, interior/misaligned pointers,
 * double free and any block whose magic, header checksum or tail canary no
 * longer matches. Returns false on every rejection and leaves the heap usable. */
bool htmlk_kfree(struct htmlk_heap *heap, void *pointer);

/* Full structural audit: frame bases, header magic/checksum, tail canaries,
 * block sizes, alignment of every live payload, no adjacent free blocks and a
 * used-block count that matches the live counter. With a virtual window it also
 * requires the window to be structurally valid, to map exactly the owned frames
 * at their published addresses and to hold no other mapping. */
bool htmlk_heap_validate(const struct htmlk_heap *heap);

uint32_t htmlk_heap_frame_count(const struct htmlk_heap *heap);
uint32_t htmlk_heap_live_blocks(const struct htmlk_heap *heap);
uint64_t htmlk_heap_live_payload(const struct htmlk_heap *heap);

/* True only when no frame is owned and no payload is live (leak gate). With a
 * virtual window it also requires every window slot to be unmapped. */
bool htmlk_heap_idle(const struct htmlk_heap *heap);

#endif
