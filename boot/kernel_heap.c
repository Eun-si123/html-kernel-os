/* M3: bounded, boundary-checked kernel heap over owned 4KiB frames.
 *
 * Every block is described by a 64-byte header carrying a type magic, the
 * block and payload sizes, the payload offset, the requested alignment, a
 * flags word and an FNV-style checksum of those words, plus an 8-byte tail
 * canary tied to the block size. Blocks never cross a frame boundary, so a
 * frame is either wholly owned by this heap or already returned to the frame
 * registry. Free blocks are coalesced on release and wholly free trailing
 * frames are handed straight back to the registry, which is what makes a
 * leak-free drain observable.
 *
 * With a kernel virtual window attached, each frame is published through the
 * window's page table and addressed there; the leaf is cleared and its TLB
 * entry invalidated before the frame goes back to the registry.
 */
#include "kernel_heap.h"

#define OFF_MAGIC 0U
#define OFF_BLOCK_SIZE 8U
#define OFF_PAYLOAD_SIZE 16U
#define OFF_PAYLOAD_OFFSET 24U
#define OFF_ALIGN 32U
#define OFF_FLAGS 40U
#define OFF_CHECKSUM 48U
#define OFF_RESERVED 56U
#define WORD(offset) ((offset) / 8U)

#define FNV_OFFSET UINT64_C(0xCBF29CE484222325)
#define FNV_PRIME UINT64_C(0x100000001B3)

struct htmlk_heap_block {
    uint64_t magic;
    uint64_t block_size;
    uint64_t payload_size;
    uint64_t payload_offset;
    uint64_t align;
    uint64_t flags;
    uint64_t checksum;
    uint64_t reserved;
};

static uint64_t mix(uint64_t hash, uint64_t value) {
    hash ^= value;
    hash *= FNV_PRIME;
    hash ^= hash >> 32;
    return hash;
}

static uint64_t block_checksum(const struct htmlk_heap_block *block) {
    uint64_t hash = FNV_OFFSET;
    hash = mix(hash, block->magic);
    hash = mix(hash, block->block_size);
    hash = mix(hash, block->payload_size);
    hash = mix(hash, block->payload_offset);
    hash = mix(hash, block->align);
    hash = mix(hash, block->flags);
    return hash;
}

static void load_block(uint64_t address, struct htmlk_heap_block *block) {
    const volatile uint64_t *words =
        (const volatile uint64_t *)(uintptr_t)address;
    block->magic = words[WORD(OFF_MAGIC)];
    block->block_size = words[WORD(OFF_BLOCK_SIZE)];
    block->payload_size = words[WORD(OFF_PAYLOAD_SIZE)];
    block->payload_offset = words[WORD(OFF_PAYLOAD_OFFSET)];
    block->align = words[WORD(OFF_ALIGN)];
    block->flags = words[WORD(OFF_FLAGS)];
    block->checksum = words[WORD(OFF_CHECKSUM)];
    block->reserved = words[WORD(OFF_RESERVED)];
}

static void store_block(uint64_t address, const struct htmlk_heap_block *block) {
    volatile uint64_t *words = (volatile uint64_t *)(uintptr_t)address;
    words[WORD(OFF_MAGIC)] = block->magic;
    words[WORD(OFF_BLOCK_SIZE)] = block->block_size;
    words[WORD(OFF_PAYLOAD_SIZE)] = block->payload_size;
    words[WORD(OFF_PAYLOAD_OFFSET)] = block->payload_offset;
    words[WORD(OFF_ALIGN)] = block->align;
    words[WORD(OFF_FLAGS)] = block->flags;
    words[WORD(OFF_CHECKSUM)] = block->checksum;
    words[WORD(OFF_RESERVED)] = block->reserved;
    /* The tail canary lives at the very end of the block and is tied to the
     * block size, so an overwritten or mis-sized block cannot pass. */
    words[(block->block_size - HTMLK_HEAP_TAIL_SIZE) / 8U] =
        HTMLK_HEAP_TAIL_MAGIC ^ block->block_size;
}

static void init_free_block(struct htmlk_heap_block *block, uint64_t size) {
    block->magic = HTMLK_HEAP_FREE_MAGIC;
    block->block_size = size;
    block->payload_size = 0;
    block->payload_offset = HTMLK_HEAP_HEADER_SIZE;
    block->align = 1;
    block->flags = HTMLK_HEAP_FLAG_FREE;
    block->reserved = 0;
    block->checksum = block_checksum(block);
}

static bool block_valid(const struct htmlk_heap_block *block) {
    if (block->reserved != 0) return false;
    if (block->block_size < HTMLK_HEAP_MIN_BLOCK ||
        block->block_size > HTMLK_PAGE_SIZE ||
        (block->block_size & UINT64_C(15)) != 0) return false;
    if (block->checksum != block_checksum(block)) return false;
    if (block->flags == HTMLK_HEAP_FLAG_FREE) {
        return block->magic == HTMLK_HEAP_FREE_MAGIC &&
               block->payload_size == 0 &&
               block->payload_offset == HTMLK_HEAP_HEADER_SIZE;
    }
    if (block->flags != HTMLK_HEAP_FLAG_USED) return false;
    if (block->magic != HTMLK_HEAP_BLOCK_MAGIC) return false;
    if (block->payload_size == 0 ||
        block->payload_size > HTMLK_HEAP_MAX_PAYLOAD) return false;
    if (block->payload_offset < HTMLK_HEAP_HEADER_SIZE ||
        (block->payload_offset & UINT64_C(15)) != 0) return false;
    if (block->payload_offset > block->block_size - HTMLK_HEAP_TAIL_SIZE) {
        return false;
    }
    if (block->payload_size >
        block->block_size - HTMLK_HEAP_TAIL_SIZE - block->payload_offset) {
        return false;
    }
    if (block->align == 0 || (block->align & (block->align - 1)) != 0 ||
        block->align > HTMLK_HEAP_MAX_ALIGN) return false;
    return true;
}

static bool tail_matches(uint64_t address,
                         const struct htmlk_heap_block *block) {
    const volatile uint64_t *words =
        (const volatile uint64_t *)(uintptr_t)address;
    return words[(block->block_size - HTMLK_HEAP_TAIL_SIZE) / 8U] ==
           (HTMLK_HEAP_TAIL_MAGIC ^ block->block_size);
}

static bool block_consistent(uint64_t address,
                             const struct htmlk_heap_block *block) {
    return block_valid(block) && tail_matches(address, block);
}

static void zero_bytes(uint64_t address, uint64_t size) {
    volatile uint8_t *bytes = (volatile uint8_t *)(uintptr_t)address;
    for (uint64_t i = 0; i < size; ++i) bytes[i] = 0;
}

static uint64_t frame_address(const struct htmlk_heap *heap, uint32_t index) {
    return heap->vm != 0 ? heap->va[index] : heap->hhdm + heap->phys[index];
}

static bool frame_address_valid(const struct htmlk_heap *heap,
                                uint64_t physical) {
    return physical >= HTMLK_PAGE_SIZE &&
           (physical & (HTMLK_PAGE_SIZE - 1)) == 0 &&
           heap->hhdm <= UINT64_MAX - physical - HTMLK_PAGE_SIZE;
}

bool htmlk_heap_init(struct htmlk_heap *heap,
                     struct htmlk_frame_registry *frames,
                     uint64_t hhdm_offset) {
    return htmlk_heap_init_vm(heap, frames, hhdm_offset, 0);
}

bool htmlk_heap_init_vm(struct htmlk_heap *heap,
                        struct htmlk_frame_registry *frames,
                        uint64_t hhdm_offset, struct htmlk_vm *vm) {
    if (heap == 0) return false;
    heap->frames = 0;
    heap->hhdm = 0;
    heap->vm = 0;
    heap->frame_count = 0;
    heap->live_blocks = 0;
    heap->live_payload = 0;
    heap->frame_baseline = 0;
    for (uint32_t i = 0; i < HTMLK_HEAP_MAX_FRAMES; ++i) {
        heap->phys[i] = 0;
        heap->va[i] = 0;
    }
    if (frames == 0) return false;
    if ((hhdm_offset & (HTMLK_PAGE_SIZE - 1)) != 0) return false;
    if (frames->base < HTMLK_PAGE_SIZE ||
        (frames->base & (HTMLK_PAGE_SIZE - 1)) != 0) return false;
    /* A fresh heap owns no DATA frame. Without a window the registry must be
     * completely empty; with a window the page-table frames it was built from
     * may stay claimed, but no data frame may already be handed out. */
    if (vm == 0) {
        if (frames->live != 0) return false;
    } else {
        for (unsigned i = 0; i < HTMLK_POOL_PAGES; ++i) {
            if (frames->owners[i] == (uint8_t)HTMLK_FRAME_DATA) return false;
        }
    }
    if (vm != 0) {
        /* A window initialized for another registry, or one that already holds
         * a mapping, cannot back this heap. */
        if (vm->frames != frames || vm->pt == 0) return false;
        if (!htmlk_vm_validate(vm) || !htmlk_vm_idle(vm)) return false;
    }
    heap->frames = frames;
    heap->hhdm = hhdm_offset;
    heap->vm = vm;
    heap->frame_baseline = frames->live;
    return true;
}

/* Claims one owned DATA frame, publishes it in the kernel virtual window when
 * one is attached, zeroes it and installs a single free block covering the
 * page. A rejection releases the claim (and unmaps, if it got that far). */
static bool heap_attach_frame(struct htmlk_heap *heap) {
    if (heap->frame_count >= HTMLK_HEAP_MAX_FRAMES) return false;
    uint64_t physical = 0;
    if (!htmlk_frame_claim(heap->frames, HTMLK_FRAME_DATA, &physical)) {
        return false;
    }
    if (!frame_address_valid(heap, physical)) {
        (void)htmlk_frame_release(heap->frames, HTMLK_FRAME_DATA, physical);
        return false;
    }
    uint64_t virtual_address = heap->hhdm + physical;
    if (heap->vm != 0) {
        if (!htmlk_vm_map(heap->vm, physical, &virtual_address)) {
            (void)htmlk_frame_release(heap->frames, HTMLK_FRAME_DATA, physical);
            return false;
        }
    }
    const uint64_t base = virtual_address;
    zero_bytes(base, HTMLK_PAGE_SIZE);
    struct htmlk_heap_block free_block;
    init_free_block(&free_block, HTMLK_PAGE_SIZE);
    store_block(base, &free_block);
    heap->phys[heap->frame_count] = physical;
    heap->va[heap->frame_count] = virtual_address;
    heap->frame_count++;
    return true;
}

/* First-fit allocation inside one free block. Leading alignment padding becomes
 * its own free block when it is large enough, otherwise it is absorbed; a tiny
 * trailing remainder is absorbed into the used block. Returns false when this
 * block cannot satisfy the request. */
static bool heap_fit_block(struct htmlk_heap *heap, uint64_t block,
                           const struct htmlk_heap_block *free_block,
                           uint64_t size, uint64_t align,
                           uint64_t *payload_out) {
    const uint64_t header_end = block + HTMLK_HEAP_HEADER_SIZE;
    uint64_t padding = 0;
    if (align > 1 && (header_end & (align - 1)) != 0) {
        padding = align - (header_end & (align - 1));
    }
    uint64_t available = free_block->block_size;
    uint64_t leading = 0;
    /* Reclaim the alignment padding as its own free block only when the rest of
     * this block can still hold a minimum block; otherwise the padding is
     * absorbed into the used block (the payload is aligned either way). */
    if (padding >= HTMLK_HEAP_MIN_BLOCK &&
        padding <= available - HTMLK_HEAP_MIN_BLOCK) {
        leading = padding;
        available -= leading;
        padding = 0;
    }
    uint64_t needed = HTMLK_HEAP_HEADER_SIZE + padding + size +
                      HTMLK_HEAP_TAIL_SIZE;
    needed = (needed + UINT64_C(15)) & ~UINT64_C(15);
    if (needed > available) return false;
    uint64_t remaining = available - needed;
    if (remaining < HTMLK_HEAP_MIN_BLOCK) {
        needed += remaining;
        remaining = 0;
    }
    const uint64_t used_address = block + leading;
    const uint64_t payload_offset = HTMLK_HEAP_HEADER_SIZE + padding;
    struct htmlk_heap_block used;
    used.magic = HTMLK_HEAP_BLOCK_MAGIC;
    used.block_size = needed;
    used.payload_size = size;
    used.payload_offset = payload_offset;
    used.align = align;
    used.flags = HTMLK_HEAP_FLAG_USED;
    used.reserved = 0;
    used.checksum = block_checksum(&used);
    if (leading != 0) {
        struct htmlk_heap_block head;
        init_free_block(&head, leading);
        store_block(block, &head);
    }
    store_block(used_address, &used);
    if (remaining != 0) {
        struct htmlk_heap_block rest;
        init_free_block(&rest, remaining);
        store_block(used_address + needed, &rest);
    }
    const uint64_t payload = used_address + payload_offset;
    /* A reused block must never expose another allocation's bytes. */
    zero_bytes(payload, size);
    heap->live_blocks++;
    heap->live_payload += size;
    *payload_out = payload;
    return true;
}

static bool heap_try_alloc(struct htmlk_heap *heap, uint64_t size,
                           uint64_t align, uint64_t *payload_out) {
    for (uint32_t frame = 0; frame < heap->frame_count; ++frame) {
        const uint64_t base = frame_address(heap, frame);
        uint64_t offset = 0;
        while (offset < HTMLK_PAGE_SIZE) {
            struct htmlk_heap_block block = {0};
            load_block(base + offset, &block);
            if (!block_consistent(base + offset, &block)) return false;
            if (block.flags == HTMLK_HEAP_FLAG_FREE &&
                heap_fit_block(heap, base + offset, &block, size, align,
                               payload_out)) {
                return true;
            }
            offset += block.block_size;
        }
        if (offset != HTMLK_PAGE_SIZE) return false;
    }
    return false;
}

/* Returns wholly free trailing frames to registry. Called after a release so a
 * fully drained heap owns zero frames. A window slot is unmapped (and its TLB
 * entry invalidated) before the frame goes back to the registry; if either step
 * fails the frame stays owned and mapped, so a leak is visible rather than a
 * stale translation over memory the kernel no longer owns. */
static void heap_reclaim_frames(struct htmlk_heap *heap) {
    while (heap->frame_count > 0) {
        const uint32_t last = heap->frame_count - 1;
        const uint64_t base = frame_address(heap, last);
        struct htmlk_heap_block block = {0};
        load_block(base, &block);
        if (!block_consistent(base, &block)) return;
        if (block.flags != HTMLK_HEAP_FLAG_FREE ||
            block.block_size != HTMLK_PAGE_SIZE) return;
        zero_bytes(base, HTMLK_PAGE_SIZE);
        if (heap->vm != 0 &&
            !htmlk_vm_unmap(heap->vm, heap->va[last])) return;
        if (!htmlk_frame_release(heap->frames, HTMLK_FRAME_DATA,
                                 heap->phys[last])) return;
        heap->phys[last] = 0;
        heap->va[last] = 0;
        heap->frame_count--;
    }
}

void *htmlk_kalloc(struct htmlk_heap *heap, uint64_t size, uint64_t align) {
    if (heap == 0 || heap->frames == 0) return 0;
    if (size == 0 || size > HTMLK_HEAP_MAX_PAYLOAD) return 0;
    if (align == 0 || (align & (align - 1)) != 0 ||
        align > HTMLK_HEAP_MAX_ALIGN) return 0;
    uint64_t payload = 0;
    if (heap_try_alloc(heap, size, align, &payload)) {
        return (void *)(uintptr_t)payload;
    }
    while (heap->frame_count < HTMLK_HEAP_MAX_FRAMES) {
        if (!heap_attach_frame(heap)) return 0;
        if (heap_try_alloc(heap, size, align, &payload)) {
            return (void *)(uintptr_t)payload;
        }
    }
    return 0; /* registry exhausted: clean out-of-memory, no partial block */
}

static bool heap_release_block(struct htmlk_heap *heap, uint32_t frame,
                               uint64_t offset, uint64_t previous_offset,
                               const struct htmlk_heap_block *found) {
    const uint64_t base = frame_address(heap, frame);
    const uint64_t address = base + offset;
    struct htmlk_heap_block block = *found;
    zero_bytes(address + block.payload_offset, block.payload_size);
    heap->live_blocks--;
    heap->live_payload -= block.payload_size;
    init_free_block(&block, block.block_size);
    store_block(address, &block);
    const uint64_t next_offset = offset + block.block_size;
    if (next_offset < HTMLK_PAGE_SIZE) {
        struct htmlk_heap_block next;
        load_block(base + next_offset, &next);
        if (next.flags == HTMLK_HEAP_FLAG_FREE &&
            next.block_size <= HTMLK_PAGE_SIZE - next_offset) {
            block.block_size += next.block_size;
            block.checksum = block_checksum(&block);
            store_block(address, &block);
        }
    }
    if (previous_offset != UINT64_MAX) {
        struct htmlk_heap_block previous;
        load_block(base + previous_offset, &previous);
        if (previous.flags == HTMLK_HEAP_FLAG_FREE &&
            block.block_size <= HTMLK_PAGE_SIZE - previous_offset -
                                 previous.block_size) {
            previous.block_size += block.block_size;
            previous.checksum = block_checksum(&previous);
            store_block(base + previous_offset, &previous);
        }
    }
    heap_reclaim_frames(heap);
    return true;
}

bool htmlk_kfree(struct htmlk_heap *heap, void *pointer) {
    if (heap == 0 || heap->frames == 0 || pointer == 0) return false;
    const uint64_t wanted = (uint64_t)(uintptr_t)pointer;
    for (uint32_t frame = 0; frame < heap->frame_count; ++frame) {
        const uint64_t base = frame_address(heap, frame);
        if (wanted < base || wanted - base >= HTMLK_PAGE_SIZE) continue;
        uint64_t offset = 0;
        uint64_t previous = UINT64_MAX;
        while (offset < HTMLK_PAGE_SIZE) {
            struct htmlk_heap_block block = {0};
            load_block(base + offset, &block);
            if (!block_consistent(base + offset, &block)) return false;
            if (block.flags == HTMLK_HEAP_FLAG_USED &&
                base + offset + block.payload_offset == wanted) {
                /* Validate the neighbour before mutating anything, so a damaged
                 * header is rejected while the heap stays walkable. */
                const uint64_t next_offset = offset + block.block_size;
                if (next_offset < HTMLK_PAGE_SIZE) {
                    struct htmlk_heap_block next;
                    load_block(base + next_offset, &next);
                    if (!block_consistent(base + next_offset, &next)) {
                        return false;
                    }
                }
                return heap_release_block(heap, frame, offset, previous,
                                          &block);
            }
            previous = offset;
            offset += block.block_size;
        }
        return false; /* inside a frame, but not any live payload start */
    }
    return false;
}

bool htmlk_heap_validate(const struct htmlk_heap *heap) {
    if (heap == 0 || heap->frames == 0) return false;
    if ((heap->hhdm & (HTMLK_PAGE_SIZE - 1)) != 0) return false;
    if (heap->frame_count > HTMLK_HEAP_MAX_FRAMES) return false;
    if (heap->frames->live < heap->frame_count) return false;
    if (heap->vm != 0) {
        if (heap->vm->frames != heap->frames) return false;
        if (!htmlk_vm_validate(heap->vm)) return false;
        if (heap->vm->mapped != heap->frame_count) return false;
    }
    uint32_t used = 0;
    uint64_t payload = 0;
    for (uint32_t frame = 0; frame < heap->frame_count; ++frame) {
        if (!frame_address_valid(heap, heap->phys[frame])) return false;
        if (heap->vm != 0 &&
            htmlk_vm_translate(heap->vm, heap->va[frame]) != heap->phys[frame]) {
            return false;
        }
        const uint64_t base = frame_address(heap, frame);
        uint64_t offset = 0;
        bool previous_free = false;
        while (offset < HTMLK_PAGE_SIZE) {
            struct htmlk_heap_block block = {0};
            load_block(base + offset, &block);
            if (!block_consistent(base + offset, &block)) return false;
            if (block.flags == HTMLK_HEAP_FLAG_FREE) {
                if (previous_free) return false; /* coalescing invariant */
                previous_free = true;
            } else {
                previous_free = false;
                const uint64_t address = base + offset + block.payload_offset;
                if ((address & (block.align - 1)) != 0) return false;
                used++;
                payload += block.payload_size;
            }
            offset += block.block_size;
        }
        if (offset != HTMLK_PAGE_SIZE) return false;
    }
    return used == heap->live_blocks && payload == heap->live_payload;
}

uint32_t htmlk_heap_frame_count(const struct htmlk_heap *heap) {
    return heap == 0 ? 0 : heap->frame_count;
}

uint32_t htmlk_heap_live_blocks(const struct htmlk_heap *heap) {
    return heap == 0 ? 0 : heap->live_blocks;
}

uint64_t htmlk_heap_live_payload(const struct htmlk_heap *heap) {
    return heap == 0 ? 0 : heap->live_payload;
}

bool htmlk_heap_idle(const struct htmlk_heap *heap) {
    if (heap == 0 || heap->frames == 0) return false;
    if (heap->vm != 0 && !htmlk_vm_idle(heap->vm)) return false;
    return heap->frame_count == 0 && heap->live_blocks == 0 &&
           heap->live_payload == 0 &&
           heap->frames->live == heap->frame_baseline;
}
