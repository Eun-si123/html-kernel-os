# Conservative dead scalar write elimination (Linux)

The native emitter identifies dead scalar assignments and initializers
by scanning straight-line regions backwards. It omits only a write
whose result is not live and whose expression is known to be
non-faulting and side-effect-free. The whitelist covers scalar reads,
literals, conversions, wrapping arithmetic and bit operations, including
bounded shifts. Calls, array/field loads, division and remainder are
not discarded, even when their result is overwritten or never read.
This deliberately leaves some provably safe expressions unoptimized.

Branches, loops, break and continue are conservative barriers: every
assigned scalar is treated as live at those boundaries. Nested blocks
are analyzed separately. Return and halt have no following live
values, but a return's expression remains live. Unknown node kinds
cannot justify removing earlier writes. The canonical typed IR,
work-budget checks and frame layout are unchanged; only Linux native
emission skips selected statements. This is not global dead-code
elimination, constant propagation or loop-invariant code motion.

## Evidence (2026-12-14)

Baseline: PR #239 head `e907467a15077b95af0e387c57950d34dd511b08`.
The baseline checkout uses the same new fixture and runner.
[dead-stores.html](../compute/dead-stores.html) deliberately overwrites
two scratch calculations per iteration before using the final value.
The Python oracle, C++ and Rust compute the equivalent 64-round
recurrence. This synthetic workload exposes dead writes; it is not
representative of arbitrary programs.

| Metric | Before | After |
| --- | ---: | ---: |
| Function text bytes | 108 | 95 |
| Direct CPU ms, pair A | 4.490 | 3.739 |
| Direct CPU ms, pair B | 4.969 | 3.801 |

The code is 12.0% smaller. The two paired CPU-time reductions were
16.7% and 23.5%; GCC timing drifted as well, and the shared host is
not frequency-controlled. All six preexisting workload functions
were byte-identical before and after, even where timings changed
substantially. Do not interpret the timing difference as a general
speedup. The frame allocation pass has not changed.

Same driver, Ryzen 5 5625U, CPU 2, 50,000 calls/sample, 21 trials per
backend/run, order before A/after A/after B/before B. All 1,176 timed
samples across seven workloads matched the independent Python oracle.
[Raw report](dead-stores-20261214.json) preserves the samples, checksums,
compiler hashes, and workload function hashes. C++/Rust references
also passed the four-backend smoke tests.

```sh
taskset -c 2 python3 scripts/benchmark_compute.py --workload dead-stores --htmlk-only --calls 50000 --trials 21 --out /tmp/dead-stores-report.json
```

Six focused tests include 40 seeded straight-line programs, comparison
with the pass disabled, overwritten faulting expressions, competing
fault order, and loop-carried values and early control transfers.
One preexisting store-forwarding encoding test now actually consumes
its intervening variable, so it still tests a live intervening store.
No language-limit, kernel or Ring3 behavior change is intended.
