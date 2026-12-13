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

## Follow-up: final conditional arm in countdown loops

The previous code-size-only result prompted another candidate rather
than a speed claim. A positive, unindexed repeat with a register counter
and a final if/else now places a decrement and conditional back edge
in each arm. The normal first-arm path avoids the unconditional jump to
the shared tail. Explicit continue still goes through the shared advance
label and consumes exactly one iteration; break and return keep their
original targets. Stack counters and loops without this shape are not
changed by this additional pass.

Comparison with the same pre-optimization compiler after #237
(`2fb0f82287fd19ddc09f8907502860a26be73b6f`; compiler sources identical
to #236 for these paths). Same host, driver, affinity, workload and
21 samples per backend/run. This session measures the complete candidate,
not an isolated attribution to tail duplication.

| Workload | Before A/B CPU ms | After A/B CPU ms | Matched reductions | Function bytes |
| --- | --- | --- | --- | --- |
| branch | 11.051 / 10.959 | 10.495 / 9.916 | 5.0% / 9.5% | 116/110 |
| compound | 14.899 / 13.822 | 13.229 / 12.638 | 11.2% / 8.6% | 142/136 |

This is more promising than the original size-only branch change.
The extra tail consumes nine bytes relative to that candidate but
remains six bytes smaller than the baseline. Host drift remains a
limitation; these are two matched comparisons, not a general speed
claim. The allocation change still has no reliable speedup and the
inline changes still have only modest timing evidence from the earlier
session. Earlier measurements are retained unchanged, including
unfavorable results.

The final scalar lowering also preserves existing zero/identity/shift
strength reductions. Re-generated timed function bytes were hashed
and compared with the measured bytes: all five match the relevant
session (tail follow-up for branch/compound, previous final for the
other three). This is byte-equivalence verification, not a new timing
session. The raw report now includes 2,016 timed samples and records
the final compiler and function hashes. Twelve focused tests include
exact LEA encodings, fallbacks, register pressure, inline faults,
wrapping arithmetic, existing strength reductions and final-arm
control transfers at count boundaries. No new physical hardware or
boot evidence is claimed.
