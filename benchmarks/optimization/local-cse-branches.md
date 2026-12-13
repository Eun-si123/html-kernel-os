# Local scalar CSE and constant-branch elimination (Linux)

The private Linux-native IR now has two scoped additional passes.

- Local common subexpression elimination reuses a scalar binding that
  already holds a structurally identical typed arithmetic expression.
  It also replaces matching nested subexpressions of pure arithmetic.
  Expression keys omit source positions but retain binding identities,
  types and arithmetic rules. A write to an operand or result holder
  invalidates the cached expression; each branch and loop starts a new
  region. Calls, memory reads, division and remainder are excluded from
  reuse; no new temporary, memory alias analysis or global value numbering
  is introduced. Reuse may still need a scalar copy.
- Constant-branch elimination tracks straight-line scalar facts and
  chooses an if/else arm only when its condition is known in evaluation
  order. A decisive short-circuit prefix may skip a later fault, but an
  unknown or faulting evaluated operand prevents pruning. Facts are
  discarded at joins and loop boundaries. After pruning, a pure scalar
  initializer used solely by a removed test can be omitted when there is
  no remaining read or assignment anywhere in the body. Other initializers,
  including potentially faulting ones, are preserved.

The selected arm retains original binding identities; the canonical
typed IR and checked work/output budgets are not modified. Existing
native dead-store elimination and LICM run on the private lowering.
Kernel/Ring3 profiles are unchanged. These are local, conservative
passes, not a full SSA or CFG optimizer.

## Evidence (2026-12-14)

Baseline: PR #243 original head `0f4196e387bcccc5f08468bfa9b9b0105691e273`.
Both checkouts use the same updated runner and fixtures. All eleven
workloads pass real four-backend smoke execution. The nine preexisting
native function groups are byte-identical before/after, confirmed
again after the initializer cleanup. Only the two new fixtures are
timed. The independent Python oracles and C++/Rust fixtures evaluate
equivalent wrapping recurrences.

Same driver, Ryzen 5 5625U, CPU 2, 50,000 calls/sample, 21 trials per
backend/run, all four backends, order before A/after A/after B/before B.

| Workload | Native function bytes | Before CPU ms A/B | After CPU ms A/B |
| --- | ---: | ---: | ---: |
| local-cse | 111/97 | 4.521/4.535 | 3.878/3.872 |
| constant-branch (initial) | 117/89 | 3.147/3.139 | 3.234/3.725 |
| constant-branch (cleanup) | 117/78 | 3.154/3.238 | 3.098/3.133 |

Local CSE removes the second arithmetic sequence (14.2%/14.6%
lower CPU time, 12.6% smaller function), but leaves a copy into
the second variable. Branch elimination initially reduced code size
without improving CPU time. The follow-up removes the now-unused
pure flag initializer, yielding a 33.3% smaller function and modest
1.8%/3.3% lower CPU times. Shared-host variability makes the latter
insufficient evidence of a dependable speedup. Disassembly confirms
that the initial CSE and branch candidates remove the second
arithmetic sequence and the constant comparison, respectively.
Final CSE function bytes match the first measured candidate exactly;
the final branch bytes match the cleanup measurement. The original
unfavorable timing session is retained. No general performance claim.

All 1,008 timed samples matched the Python checksum; the
[raw report](local-cse-branches-20261214.json) retains both initial
and follow-up sessions, backend timings, compiler/fixture hashes,
and final function-byte checks. Reproduce in each checkout using
a new report path:

```sh
taskset -c 2 python3 scripts/benchmark_compute.py --workload local-cse --calls 50000 --trials 21 --out /tmp/cse-report.json
taskset -c 2 python3 scripts/benchmark_compute.py --workload constant-branch --calls 50000 --trials 21 --out /tmp/branch-report.json
```

Thirteen focused tests check whole and nested reuse, dependency/holder
invalidation, mutation and shadowing, separate control-flow regions,
narrow signed arithmetic, array mutation, short-circuit fault order,
unused initializer cleanup, loop transfers and 36 independent seeds.
Execution tests compare all four combinations of enabling/disabling
the two passes with independent expected outputs and fault markers.
Two earlier encoding tests disable branch pruning only to isolate
their intended conditional-branch instruction checks; their assertions
remain unchanged. No new hardware boot or language-limit evidence.
