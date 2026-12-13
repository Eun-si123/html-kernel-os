# Linux native register updates and inline arguments

Four scoped code-generation improvements, without relaxing language limits:

- A register-homed 64-bit scalar can update its own left-associated
  arithmetic/bitwise chain in place. The entire expression must qualify
  before emitting instructions. A second read of the original destination,
  a potentially faulting operand, an unsupported operator or a narrower
  type retains the normal accumulator lowering.
- For that path, multiplication by 3, 5 or 9 followed by an encodable
  constant addition can use a single scaled LEA with displacement.
- Return-only approved inline functions with call-free actual arguments
  can receive values directly in scratch registers, or reference an
  immutable caller register home. Nested argument calls keep the
  stack-preserving path. Wide constants in the approved inline body are
  counted at the caller's loop weight and may use the existing constant pool.
- Under full register pressure, a homed scalar parameter whose last
  mention precedes the first top-level loop can instead keep its stack
  slot, freeing a callee-saved register for a loop counter. This is a
  conservative allocation rule, not a general live-range allocator.

The changes are gated on the Linux optimization profile; Ring3 and
kernel lowering retain the old paths. Nine focused tests cover exact
LEA bytes including R12/R13, stable homes, nested calls, bounds and
division fault behavior, signed/unsigned 64-bit wrapping, and allocation.

## Evidence (2026-12-14)

Baseline: `0adc6d575c26354e72a6419727e10ae58b1cd8b3` (#236).
Two before/after/after/before sessions on Ryzen 5 5625U, pinned CPU 2,
50,000 calls/sample, 64 iterations/call, 21 samples/backend/run.
The initial session measured the first implementation; the final
session includes direct reuse of immutable caller homes and pooling
of inline constants. Every timed invocation checked the independent
Python oracle. All 1,680 timed samples and compiler/fixture hashes
are preserved in [the raw evidence](register-updates-20261214.json).

Final session: arithmetic means of paired per-run median CPU times
in milliseconds.

| Workload | Native before | Native after | GCC before | GCC after | Native function bytes before/after |
| --- | ---: | ---: | ---: | ---: | ---: |
| mix | 12.499 | 12.117 | 12.440 | 12.185 | 143/143 |
| branch | 11.283 | 11.554 | 7.996 | 8.227 | 116/101 |
| array | 5.469 | 5.605 | 4.455 | 4.575 | 145/144 |
| calls | 4.487 | 4.247 | 3.781 | 3.668 | 158/156 |
| compound | 13.815 | 13.977 | 10.525 | 10.653 | 142/127 |

Mix machine-code bytes are identical in both conditions. Differences
in timing there demonstrate ordinary host drift. Branch and compound
functions shrink by 15 bytes; their CPU times do not establish a
speedup, and raw branch time is higher in both measured pairs.
Array eliminates a loop-counter memory update but moves the cold
parameter to a stack slot; there is no reliable speedup. Calls
show lower native CPU times in both final pairs (8.18% and 2.29%),
although GCC timings drift too. No general performance improvement
or speed parity with GCC is asserted. Keep the initial results as
well as the final ones rather than selecting only favorable samples.

Reproduce using the existing fixed-workload runner with each compiler
checkout and a fresh report path:

```sh
taskset -c 2 python3 scripts/benchmark_compute.py --workload calls --htmlk-only --calls 50000 --trials 21 --out /tmp/register-report.json
```

These are same-host function measurements, not whole-program, kernel,
or hardware boot results.
