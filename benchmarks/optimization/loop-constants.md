# Conservative loop-entry constant propagation (Linux)

The native emitter tracks known scalar values before loops. Straight-line
assignments are interpreted using the existing typed constant evaluator;
branch joins keep only facts that agree on both paths. Every scalar
written anywhere inside a loop, including nested branches and loops
and loop-index bindings, is excluded from that loop's entry facts.
Unknown statements invalidate facts.

Only arithmetic expressions in loop bodies receive substitutions.
Array indices, calls, condition expressions, standalone variable reads,
and the original checked IR and budget are unchanged. Known constants
enable existing immediate operands, folding and strength reductions.
This is a deliberately narrow constant propagation pass, not general
constant propagation, branch elimination, or loop-invariant code
motion of values computed at runtime. The Linux-only backend gate is
unchanged; runtime division and array bounds faults remain observable,
including the distinction between zero and nonzero loop iterations.

## Evidence (2026-12-14)

Baseline: PR #240 head `acf8336` (same runner and fixture copied into
the baseline worktree). [loop-constants.html](../compute/loop-constants.html)
computes a multiplier and increment from scalar initializers before
running a 64-round recurrence. The multiplier and increment are
unchanged throughout the loop; the accumulator is not. The independent
Python oracle and the C++/Rust references implement the same recurrence.

| Metric | Before | After |
| --- | ---: | ---: |
| Function text bytes | 110 | 105 |
| Direct CPU ms, pair A | 5.516 | 3.725 |
| Direct CPU ms, pair B | 5.623 | 3.949 |

The fixture's machine code shrinks by 4.5%; paired CPU-time reductions
are 32.5% and 29.8%. GCC's timing is also subject to host variability.
The seven existing workloads have identical function bytes before
and after; their timing changes cannot be attributed to the new pass.
This is a synthetic case demonstrating one optimization opportunity,
not a general speedup claim.

Same driver, Ryzen 5 5625U, CPU 2, 50,000 calls/sample, 21 trials
per backend/run, order before A/after A/after B/before B. All 1,344
timed samples across eight workloads passed checksum verification.
[Raw report](loop-constants-20261214.json) preserves the samples and
compiler/fixture/function hashes. C++/Rust fixtures also passed
the existing four-backend smoke tests.

```sh
taskset -c 2 python3 scripts/benchmark_compute.py --workload loop-constants --htmlk-only --calls 50000 --trials 21 --out /tmp/loop-constants-report.json
```

Eight focused tests cover agreeing/disagreeing branch facts, nested
writes, signed narrow wrapping, zero-count loops, bounded while loops,
runtime faults and 36 independent seeds with the pass enabled and
disabled. No new boot evidence, language-limit changes, or runtime LICM
is claimed.
