# Conservative register lifetime reuse (Linux)

A top-level scalar parameter or local can share a callee-saved register
with a later local when their conservative inclusive lifetimes do not
intersect. Parameters start at the prologue, locals at their declaration.
Reads and writes inside any nested branch or loop extend the interval
through the whole enclosing top-level statement. Same-statement
initializers do not share the source's register. Nested declarations,
arrays, structs, and loop counters are excluded from scalar sharing.
Unknown statement kinds cannot shorten an interval and still fail
closed during code emission. The existing two-read eligibility rule and
source-order preference are retained.

Loop counters use the available register for their lexical nesting
depth. Sequential loops and mutually exclusive arms can reuse a home;
nested active loops cannot. Each loop initializes its own counter.
All scalar/array/constant homes remain disjoint from counter homes.
The previous cold-parameter optimization must not release a register
that another scalar shares. This is a conservative interval allocation
pass, not SSA, global data-flow analysis, or general graph coloring.

## Measured results (2026-12-14)

Baseline: PR #238 head `f5a039a6920e65b13c92e7c0717f8e21bff34083`.
The baseline worktree has only the updated benchmark runner and new
fixtures copied in. The [phases fixture](../compute/phases.html)
uses eight distinct scalar locals across eight sequential eight-round
loops. Python independently evaluates the 64-round recurrence; C++
and Rust references use the equivalent single loop. This deliberately
exposes the allocation problem and is not representative of all code.

| Metric (phases) | Before | After |
| --- | ---: | ---: |
| Register-homed scalar bindings | 4 | 8 |
| Distinct scalar registers | 4 | 2 |
| Register-homed counters | 1 | 8 |
| Distinct counter registers | 1 | 1 |
| Aligned local stack frame bytes | 96 | 16 |
| Function text bytes | 444 | 369 |
| Direct CPU ms, run A | 3.603 | 3.525 |
| Direct CPU ms, run B | 3.646 | 3.529 |

The stack frame is 83.3% smaller (excluding caller frame, return
address and saved registers); machine code shrinks 16.9%. The
2.2–3.2% CPU-time reductions are modest and not strong evidence
of a reproducible speedup on the shared host. The existing five
compute workloads emit byte-identical functions to baseline, so
differences in their timing reflect measurement variance rather
than changes to those functions. No general speedup claimed.

Same driver, Ryzen 5 5625U, CPU 2, 50,000 calls/sample, 21 samples
per backend/run, order before A/after A/after B/before B. All
1,008 timed samples across the six workloads matched their independent
oracle. [Raw report](lifetime-homes-20261214.json) retains all samples
and source/function hashes. This compares native and generated C/GCC;
C++/Rust fixtures also pass the existing four-backend smoke tests.

Reproduce with the same benchmark runner and fixture in both checkouts:

```sh
taskset -c 2 python3 scripts/benchmark_compute.py --workload phases --htmlk-only --calls 50000 --trials 21 --out /tmp/lifetime-report.json
```

Eight focused tests cover allocation, inclusive intervals and late
writes, nested and sibling counters, parameter-home reuse under full
register pressure, 36 independent seeds, loop transfers and calls.
No language limits, ABI, kernel or Ring3 behavior changed.
