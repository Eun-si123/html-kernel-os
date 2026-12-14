# M3 — bounded kernel heap over owned 4KiB frames (opt-in)

**Scope:** a deliberately bounded, freestanding **kernel-only** heap allocator that serves
variable-size, aligned blocks out of the same owned 4KiB physical frames the M3 memory
bootstrap and frame registry already prove. It is not a virtual memory manager, not a
general-purpose allocator, and not reachable from HTML user programs.

## What actually runs

- `boot/kernel_heap.c/.h` is pure C11 with no IO, libc, heap-in-heap or implicit physical
  access. Every byte it touches is reached through a caller-supplied HHDM base, so the same
  object code runs over a page-aligned host arena (`base 0`) and over real Limine HHDM frames.
- A heap owns **at most 16 DATA-tagged frames** claimed through `boot/frame_owner.c`.
  Frames are taken only when a request cannot be served by the frames already owned, each new
  frame is zeroed before use, and blocks never cross a frame boundary.
- Each block carries a 64-byte header (type magic, block size, payload size, payload offset,
  requested alignment, flags, an FNV-style checksum of those words) and an 8-byte tail canary
  tied to the block size. Block sizes are multiples of 16 bytes; the minimum block is 80 bytes.
- `htmlk_kalloc(heap, size, align)` accepts `size` in `1..4016` and a power-of-two `align` up to
  **2048**. Requests with size 0, size above the per-frame maximum, a non-power-of-two
  alignment, a page-or-larger alignment, or a missing heap are refused *before* any frame is
  claimed, so a rejected call cannot change the arena.
- `htmlk_kfree(heap, pointer)` accepts only the exact pointer `htmlk_kalloc` returned. It
  rejects NULL, pointers outside every owned frame, interior/misaligned pointers, pointers into
  an already free block, a repeated free, and any block whose magic, header checksum or tail
  canary no longer matches. Every rejection leaves the heap walkable and the live counters
  unchanged; a damaged neighbour header is checked *before* the release mutates anything.
- On release the block is coalesced with its next neighbour and then with its previous
  neighbour, and every wholly free trailing frame is handed straight back to the frame
  registry. A drained heap therefore owns **zero frames**, which is what the leak gate asserts.
- Freed payload bytes and freshly claimed frames are zeroed, so a reused block never exposes a
  previous owner's data.
- `htmlk_heap_validate()` re-walks every owned frame and checks magic, checksum, tail canaries,
  16-byte size multiples, per-frame extent, payload alignment, the no-adjacent-free-blocks
  coalescing invariant, and that the walked used-block/payload totals equal the live counters.

## What the native probe does

`python3 scripts/build_boot.py --heap-probe --test-exit --out build/html-kernel-m3-heap.iso`
builds an opt-in image. `--heap-probe` runs **alone**: memory, paging, IDT/TSS, ROMFS and Ring3
proof images are separate boots, and the build refuses to combine them. Before the unchanged
HTML-derived kernel runs, the guest:

1. validates the real Limine memory map and HHDM, selects the bounded 16-page USABLE pool and
   initializes the empty frame registry and heap (`M3_HEAP_READY`);
2. allocates a real block, verifies the payload is zeroed, inside an owned frame and 16-byte
   aligned, writes a pattern through the HHDM and reads it back, then frees it and requires the
   frame registry to be empty again (`M3_HEAP_ALLOC_OK`);
3. repeats aligned allocation/read/free for 1, 8, 16, 64, 256, 1024 and 2048 byte alignment
   (`M3_HEAP_ALIGN_OK`);
4. frees a block and requires the next equal request to return the *same* address with zeroed
   contents inside the same frame (`M3_HEAP_REUSE_OK`);
5. frees two adjacent blocks and requires one larger request to be served from the merged
   region without claiming another frame (`M3_HEAP_COALESCE_OK`);
6. corrupts the on-frame header magic, the header checksum and the tail canary in turn and
   requires `htmlk_kfree` **and** the structural audit to reject each, then restores the bytes
   and requires the block to be freeable again (`M3_HEAP_CORRUPTION_OK`);
7. requires size 0, oversize, non-power-of-two and oversized alignment requests, a NULL free,
   an interior pointer, a foreign pointer and a double free to be rejected while the live
   block stays intact (`M3_HEAP_NEGATIVE_OK`);
8. allocates 4000-byte blocks until the 16-frame registry is exhausted, requires exactly 16
   successes and a clean NULL on the 17th, then frees them in reverse order requiring
   `frame_count`, live blocks, live payload and registry claims to reach zero — and that the
   same heap can own a frame again afterwards (`M3_HEAP_OOM_HANDLED`);
9. exercises the bounded generation-tagged handle pool over that same heap
   (`M3_HEAP_HANDLES_OK`);
10. tests the heap-backed work queue (`M3_HEAP_JOBS_OK`), then requires
    a leak-free heap (`M3_HEAP_NO_LEAK`).

Expected debugcon output of the opt-in image, followed by the normal source-derived kernel
output and QEMU test-exit status 33:

```text
M3_HEAP_READY
M3_HEAP_ALLOC_OK
M3_HEAP_ALIGN_OK
M3_HEAP_REUSE_OK
M3_HEAP_COALESCE_OK
M3_HEAP_CORRUPTION_OK
M3_HEAP_NEGATIVE_OK
M3_HEAP_OOM_HANDLED
M3_HEAP_HANDLES_OK
M3_HEAP_JOBS_OK
M3_HEAP_NO_LEAK
Hello from HTML Kernel!
Native code, not a browser.
```

Any failed phase prints its own `M3_HEAP_*` marker and exits QEMU with the non-success status
**59**, never 33.

## Verified evidence

- **Host (CI):** `Validate prototype` compiled and ran the allocator together with the *identical*
guest scenario under GCC `-O0` and `-O3` with `-fsanitize=undefined,address
  -fno-sanitize-recover=all` over a real page-aligned 16 x 4KiB arena, and the unit suite ran
  `tests/test_kernel_heap.py`. PR #208 CI run `49078819837` (job `150968999537`) SUCCESS at
  `5fdca36`, printing `M3 HOST KERNEL HEAP -O0 UBSAN+ASAN PASS` and `-O3 ... PASS`.
- **Guest (CI):** the same run booted the opt-in `--heap-probe` ISO in real BIOS Limine QEMU and
  printed the exact marker sequence, `M3 QEMU OWNED-FRAME HEAP ALLOC/WRITE/READ/FREE/REUSE/COALESCE/CORRUPTION/OOM PASS`,
  `M3 HEAP CHANGED-SOURCE PROVENANCE PASS`, both `M3 HEAP PROBE CLI REJECTION PASS` lines and
  `M3 BOUNDED KERNEL HEAP E2E PASS` with QEMU exit 33.
- **Main branch:** PR #208 was squash-merged as `edcada4`. Its own push run `49080133153` was
  cancelled twice by the following merge's push under the workflow's `cancel-in-progress`
  concurrency group (not a failure); the first completed main run carrying the same gate,
  `49080548463` at `d22675f`, was SUCCESS with the heap step green.
- **Deeper local soak (host only):** 300,000 and five-seed 120,000-step runs of the same
  deterministic mixed-size/alignment stress loop under ASan+UBSan on a clang toolchain. This is
  not a guest run and is not counted as QEMU evidence.

## Reproducibility gates

```sh
python3 -m unittest tests.test_kernel_heap -v
python3 scripts/test_m3_heap.py
```

- **Host oracle** (`tests/native/test_kernel_heap.c`, also run directly by
  `tests/test_kernel_heap.py`): the allocator and the *identical* probe scenario are compiled
  with GCC `-O0` and `-O3` under `-fsanitize=undefined,address
  -fno-sanitize-recover=all` over a real page-aligned 16 x 4KiB arena. Beyond the phase checks
  it runs a deterministic pseudo-random 4000-step allocate/free/validate soak
  (`-DSTRESS_STEPS`, `-DSTRESS_SEED` deepen it locally) that mixes sizes, alignments and
  out-of-memory outcomes.
- **Native QEMU** (`scripts/test_m3_heap.py`): the host oracle, then a real BIOS Limine boot
  with the exact marker sequence and status 33, a changed-source image that must print the
  altered HTML text *after* the heap markers (provenance), and CLI rejection of
  `--heap-probe` combined with `--memory-probe` or `--exception-idt`.

The shared scenario lives in `boot/kernel_heap_selftest.c` so the host run and the guest run
execute the same checks; only the address base differs (host arena with base 0 versus Limine
HHDM over real frames).

## What this does not imply

- No virtual-to-physical mapping, no page-table changes and no user (ring3) reachability in this
  image: every payload is the caller's base plus the physical address, and the only way to touch a
  block is a kernel pointer. (The separate opt-in window described in
  [M3_KERNEL_HEAP_VM.md](M3_KERNEL_HEAP_VM.md) maps the same frames, but remains supervisor-only.)
  The frames stay `DATA`-tagged in the existing registry, so the arena stays bounded to 16 x 4KiB
  and a block can never be handed to user code.
- No concurrency, locks, SMP or interrupt-time allocation; the heap is single-CPU, boot-time
  only, like every other opt-in M3 slice.
- Blocks never span frames, so a single allocation is limited to 4016 payload bytes and a
  payload can never be page-aligned (its own header must precede it inside the same frame);
  alignment above 2048 is rejected rather than approximated.
- Free-space search is a first-fit walk over a bounded implicit list. It is simple and auditable
  rather than fast; nothing here is a measured allocator performance claim.
- A stale pointer cannot be told apart from a live one if the same payload address has since
  been allocated again: there are no tagged pointers or per-allocation cookies in the ABI. The
  immediate double free, the freed-block pointer and every damaged header are detected.
- UEFI, physical hardware, arbitrary memory regions and production kernel use remain
  **NOT VERIFIED / NOT IMPLEMENTED**.

See [M3 memory bootstrap](M3_MEMORY_BOOTSTRAP.md) for the physical pool, [M3 ownership and
recovery](M3_FAULT_RECOVERY.md) for the frame registry this heap claims from, and
[M3 multi-page](M3_MULTIPAGE.md) for the bounded mapping evidence this heap itself does not use.

A separate opt-in layer, [M3 kernel heap over a bounded kernel virtual window](M3_KERNEL_HEAP_VM.md),
attaches this same allocator to a 16-slot kernel VA window so payloads are reached through a real
page table (`--heap-vm-probe`). That variant maps and unmaps each owned frame and flushes the TLB;
the allocator and its block format are unchanged, and the default `--heap-probe` image still runs
entirely through the HHDM alias with no page-table change.


## Generation-tagged kernel object pool

`boot/kernel_handle_pool.c/.h` implements eight kernel-only u64
objects backed by real allocations from the existing heap. The pool
stores a pointer and a generation per slot, and returns a nonzero
integer handle (generation times eight plus slot). It rejects absent
or stale handles without dereferencing the payload. Every operation
requires a structurally valid heap; allocation publishes the new
generation only after successful allocation, and free clears the slot
only after successful heap release. Freed data is cleared by the heap.
A saturated generation retires its slot rather than wrapping.

The shared host/guest selftest proves full capacity, zero/invalid
handles, all payload readbacks, same-address reallocation with a
different handle, stale read/write/free rejection, refused operations
on a damaged header with an otherwise available slot, recovery after
restoring the header, generation saturation (test-seeded metadata),
underlying registry exhaustion without consuming a generation, and
complete drain back to the initial registry frame count. It runs on
both the HHDM heap and the supervisor-only kernel virtual window.
The normal boot is unchanged; these are opt-in probe builds.

This is a C runtime component inspired by the HTMLK fixed-slot
example, not a new HTMLK memory primitive or an allocator written
in HTMLK. Trusted sequential kernel callers own one initialized pool
for its lifetime. Do not copy/reset it, directly free its blocks,
or use handles across pools/lifetimes. There is no locking, ownership
isolation between callers, authenticated handle, scheduler integration,
user syscall, or physical hardware claim. Full heap validation favors
correctness over throughput; no performance improvement is asserted.

The local end-to-end gate also builds each heap probe with
`--kernel-native`: the shared C runtime executes first, then the
directly emitted HTMLK kernel. Both BIOS QEMU boots must match the
entire expected marker/source output and exit 33. The test verifies
the linked kernel contains the native program bytes (except resolved
PC32 relocation fields). This establishes actual integration with the
native boot path, not HTMLK-source access to the handle pool.


## Bounded heap-backed work queue

`boot/kernel_fifo.h` supplies a sequential eight-entry ring with checked
push, peek, pop and stable-order removal. `boot/kernel_job_queue.c/.h`
combines it with the generation-tagged handle pool: submitting a u64
work value allocates a real heap payload and enqueues its handle;
taking the oldest work value or cancelling a particular queued handle
releases that payload. A full queue never overwrites pending work.
Queue validity requires a one-to-one relationship between live pool
slots and queued handles, so duplicate or orphaned entries are rejected.
The API assumes trusted, serialized callers and exclusive pool ownership.
It is a work-value queue, not a callback executor or an IPC mechanism.

The shared host/guest heap selftest verifies capacity, FIFO order
through wraparound, cancellation in the middle, stale and duplicate
handle rejection, rejection on heap corruption without losing the
pending head, repeated wraparound, exhaustion rollback (no consumed
generation), recovery and complete frame drain. Both direct HHDM and
kernel-window profiles use the same implementation. Existing fault
probes retain their exact protection checks.

## Actual cooperative worker integration

After the allocator selftest drains its heap, both heap probe profiles
run two independent dynamically allocated kernel stacks through the M4 cooperative
scheduler. The worker blocks on an empty mailbox. The producer submits
eight real heap allocations, rejects an extra submission, cancels one
entry, submits its replacement, and wakes the worker with a message.
The producer then blocks awaiting the result. The worker consumes the
eight work values in order (1, 2, 3, 5, 6, 7, 8, 99), releasing each
payload through the owned heap, yields between items and returns the
sum 131 via the producer's mailbox. The producer verifies it. At this
point the only live heap payloads must be the two worker stacks; both
contexts terminate, are reaped and freed on the scheduler stack, and
the probe requires an idle heap and the exact original owned-frame count.

Each worker stack is a distinct 3,968-byte, 16-byte aligned heap
allocation (3,936 bytes above the four-word software guard). A task's
local address must be inside its own allocated stack. The heap profile
does not include the static task-probe stacks. Before creating either
task, the probe fills all but one available frame, proves that failure
to allocate the second stack rolls back the first, drains the pressure
allocations and retries successfully. Every dispatch validates the saved
stack pointer and software guard before restoring the context and after
returning to the scheduler. Deliberate bad stack pointer and guard
controls are rejected through the actual dispatcher without switching or
changing the ready queue. The context frame is initialized with six
callee-saved registers, entry and return trap. Retirement invalidates
the saved pointer before releasing its backing heap allocation.

These checks detect invalid suspended-context bounds and a changed
boundary sentinel at dispatch; they are not guard pages and do not
prevent arbitrary writes or every overflow during active execution.

The real debugcon trace starts with `M3_JOB_STACK_ALLOC_OK` and
`M3_JOB_STACK_DISPATCH_REJECT_OK`, followed by `M3_JOB_WORKER_WAIT`,
`M3_JOB_WORKER_SUBMITTED`, `M3_JOB_WORKER_DRAINED`,
`M3_JOB_WORKER_ACK`, `M3_JOB_STACK_GUARD_FREE_OK`,
`M3_JOB_WORKER_OK`. The existing QEMU gate checks
the whole trace, source mutation, directly emitted HTMLK kernel bytes,
and genuine revoked-page/NX exceptions. All work is sequential on one
CPU with interrupts disabled. This is a bounded producer/consumer
integration, not an arbitrary callback executor, general kernel task
API, general multi-page stack allocator, user IPC or SMP synchronization.
Normal boot and the HTMLK language remain unchanged.


## Four-stack lifecycle integration

The worker probe then runs a separate four-slot lifecycle scenario.
It fills the registry so that three of four stack allocations succeed,
requires a complete rollback on the fourth allocation failure, drains
the pressure blocks and allocates four real 3,968-byte stacks. The
same dispatcher verifies the stack guard and saved bounds at each
switch. A waits for B, B waits for C, C rejects a cyclic join to A and
waits for a message, and D waits for a message. The scheduler observes
a stalled state and explicitly cancels C while no task runs. B receives
the cancelled result, exits normally and wakes A. A collects B's
normal result and sends to D, which completes. C's old stack is
released only on the scheduler stack; the slot is recreated with a
new generation and executes a new context. The stale handle cannot
cancel it. All four contexts are retired and the heap/frame registry
must return to baseline.

The required trace contains `M3_LIFECYCLE_ALLOC_ROLLBACK_OK`,
`M3_LIFECYCLE_CYCLE_REJECTED`, `M3_LIFECYCLE_STALL_RECOVERED`,
`M3_LIFECYCLE_JOIN_CANCELLED`, `M3_LIFECYCLE_JOIN_COMPLETE`,
`M3_LIFECYCLE_SURVIVOR_RAN`, `M3_LIFECYCLE_REPLACEMENT_RAN` and
`M3_LIFECYCLE_OK`. See [M4 tasks](M4_TASKS.md) for the bounded API
contract. This uses software stack guards, not unmapped guard pages;
the existing revoked-page/NX probes remain separate. Normal boot and
the HTMLK compiler are unchanged.
