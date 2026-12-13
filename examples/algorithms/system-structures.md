# Bounded system data structures

Three standalone HTMLK examples exercise fixed-size storage and checked
dynamic indexing. The command arrays are trusted source literals, not
runtime input. No new language feature, kernel allocator, threading
primitive, or physical memory access is introduced.

## Operation contracts

All examples print a status and a result for each operation.
Status 0 is success, 1 is a missing key, empty queue or invalid handle,
2 is full, and 3 is an unsupported opcode. An operation without a
result prints zero. A value of zero is valid: status distinguishes it
from failure. Empty command sequences use one dummy backing element
and logical length zero.

| Example | Capacity | Operations | Final report |
| --- | --- | --- | --- |
| [hash-table.html](hash-table.html) | 8 entries, 32 operations | 1 insert/update, 2 lookup | Entry count |
| [ring-buffer.html](ring-buffer.html) | 8 values, 64 operations | 1 enqueue, 2 dequeue | Count and remaining FIFO order |
| [memory-pool.html](memory-pool.html) | 8 u64 slots, 32 operations | 1 allocate, 2 free, 3 read, 4 write | Live count and each slot's live flag, generation, data |

The hash table uses the low three key bits as the initial slot and
linear probing for at most eight slots. Separate occupancy supports
zero and every other u64 key. It permits updating an existing key
even when full; an absent lookup never inserts. There is no deletion,
resizing or collision-resistance claim.

The ring buffer keeps a count in addition to head and tail, so all
eight slots are usable. Full writes fail without overwriting data,
empty reads fail without moving the head, and each successful index
increment wraps modulo eight. This is a sequential FIFO, not a
concurrent or lock-free queue.

The pool uses the lowest available slot. An allocation increments its
generation and returns the integer handle `generation * 8 + slot`.
Reads, writes and frees require both matching generation and a live
slot. Freeing clears the stored data; a new allocation gets a new
handle, so an older handle cannot accidentally address the reallocated
slot. Repeated frees and stale handles fail without changing state.
Generation zero cannot denote a live allocation. A saturated generation
is never incremented or reused, avoiding wraparound by construction;
the saturation boundary cannot be reached in the bounded 32-operation
example and is not tested dynamically. Handles are not authenticated
or unforgeable capabilities. Each slot holds one u64, not a variable-size
block, and these examples do not integrate with the OS page allocator.

## Verification

```sh
python3 -m unittest tests.test_system_structure_examples -v
python3 scripts/htmlk.py run examples/algorithms/hash-table.html --native
python3 scripts/htmlk.py run examples/algorithms/ring-buffer.html --native
python3 scripts/htmlk.py run examples/algorithms/memory-pool.html --native
```

The tests use Python dict, deque and a separate live-handle dictionary
with per-slot histories. For each example, 28 input sequences include
four directed cases (including the default and empty cases) and 24
fixed-seed random sequences. Cases cover hash collisions, full-table
updates, misses, FIFO wraparound, maximum command count, pool
exhaustion, double frees, reallocation, stale reads/writes, unsupported
operations and u64 extremes. Both native ELF and generated GCC C
with UBSan must match complete stdout, empty stderr and exit zero.
The pool oracle also checks all eight final slot records.

Observed local results: 168 actual program executions per revision
(84 input sequences, two backends), all successful, on main 15adc3b
and pending CSE/branch candidate 79c86ff (#244). The exact same
fixtures and independent model tests were used in separate checkouts.
No performance or new kernel/Ring3 boot evidence is claimed.
