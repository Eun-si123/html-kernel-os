# Conservative loop-invariant prefix motion (Linux)

This pass operates on the private native lowering copy after loop-entry
constant propagation. A positive fixed-count repeat of at least two
iterations can move an unconditional prefix of scalar declarations
before the loop. Each moved declaration must have a nontrivial,
nonconstant, side-effect-free arithmetic initializer and no second
definition anywhere in the loop. Every dependency must be unchanged
throughout the loop, or have been moved earlier in the same prefix.
The pass retains original binding identities, moves the initializer
in source order, and adjusts its emission weighting to the enclosing
loop's weight. It does not change the public typed IR, lexical source
semantics, or the original checked work budget.

Indexed loops are eligible only when the initializer does not depend
on the changing index. The pass stops at the first ineligible
declaration or other statement. Calls, array/field loads, division,
remainder, conditional declarations, arbitrary subexpressions, while
loops and zero/one-count repeats are not hoisted. Nested loops are
processed within their enclosing block, preserving recalculation on
each enclosing iteration. Unknown statements reject the candidate.
This is deliberately restricted LICM, not a general CFG optimizer.

## Evidence (2026-12-14)

Baseline: PR #241 head `0da36dcabcb34e00e29bd724b53e4a43a4e378b8`.
Same runner and fixture copied into the baseline worktree.
[invariant-prefix.html](../compute/invariant-prefix.html) recomputes
a runtime-dependent key and bias from the function input during
64 iterations. Those two declarations now execute once per call
instead of 64 times; the changing accumulator remains in the loop.
Python, C++ and Rust independently implement the equivalent recurrence.

| Metric | Before | After |
| --- | ---: | ---: |
| Function text bytes | 105 | 100 |
| Direct CPU ms, pair A | 2.365 | 2.303 |
| Direct CPU ms, pair B | 2.352 | 2.306 |

Disassembly of the measured function confirms the backward conditional
branch targets the accumulator update, rather than the key/bias
initializers. The loop also uses a register-resident bias instead of a
stack load. The initializer and its computation execute before the
counter is initialized, not inside the backward branch.

The fixture's machine code shrinks by 4.8%. Paired CPU-time reductions
of 2.6% and 2.0% are modest and may reflect ordinary host variability.
No reliable general speedup is claimed. All eight existing workload
functions are byte-identical before and after, even when their
measured timings differ. The demonstration proves motion of the
eligible computation, not a proportional reduction in total cycles.

Same driver, Ryzen 5 5625U, CPU 2, 50,000 calls/sample, 21 trials
per backend/run, order before A/after A/after B/before B. All 1,512
timed samples across nine workloads passed checksum verification.
[Raw report](invariant-prefix-20261214.json) preserves timings and
compiler/fixture/function hashes. C++/Rust reference fixtures
also passed the four-backend smoke tests.

```sh
taskset -c 2 python3 scripts/benchmark_compute.py --workload invariant-prefix --htmlk-only --calls 50000 --trials 21 --out /tmp/invariant-prefix-report.json
```

Ten focused tests cover the moved dependent prefix, changed inputs
and reassigned locals, index dependencies, effectful expressions,
zero/one-count and while loops, nested-loop recalculation, shadowing,
break/continue, signed wrapping, competing faults and 36 independent
inputs with the pass enabled and disabled. Linux only; no new boot
or language-limit claims.
