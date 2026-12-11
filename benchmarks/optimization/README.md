# Linux native scalar operand lowering (N2.1)

Refs [#118](https://github.com/Eun-si123/html-kernel-os/issues/118). The first optimization is deliberately Linux-only. It avoids a push/pop and temporary RAX move when the right operand is a typed literal or resolved scalar variable, and emits an immediate shift for literal counts. A zero shift leaves the evaluated left operand unchanged; counts at/above the language width produce zero **after evaluating the left**. Dynamic shifts retain the full guard, and nested expressions retain the original spill/evaluation order. All wrapping/normalization, fault checks and resource limits remain unchanged. Ring3 and kernel instruction selection are unchanged; their artifact IDs stay N3.0/N4.0. Linux artifacts identify the new emitter as N2.1.

## Evidence

On AMD Ryzen 5 5625U, same CPU affinity (2), same input-dependent 64-round function and driver from [PR #180](https://github.com/Eun-si123/html-kernel-os/pull/180), 50,000 calls and 9 trials per backend per run. Baseline compiler revision `5f45d2107781ccdbd86fa1c8435f141641b10d32`. Measured before, after, after, before (ABBA), restoring exact baseline and candidate compiler bytes; all checksums match independent Python oracle `14014068777135859040`. Raw observations, exact source hashes, versions, flags and host load are in [the report](operand-lowering-20261212.json). CPU time includes identical external caller overhead and excludes startup/output. Shared host is not idle; no exclusive core, fixed clock, or general speed claim.

| Order | Direct median CPU ms | GCC median CPU ms | Direct function bytes |
| --- | ---: | ---: | ---: |
| Before A | 22.451 | 12.192 | 349 |
| After A | 15.012 | 11.888 | 232 |
| After B | 15.775 | 12.322 | 232 |
| Before B | 22.732 | 12.083 | 349 |

Matched A/B reductions in direct CPU time are approximately 33.1% and 30.6%; function text is 33.5% smaller. GCC remains faster in this one workload. This is not the whole-program speed, a general compiler ranking, or a proof that other workloads improve.

Reproduce by obtaining the benchmark runner and fixture from PR #180 (exact hashes in the report), comparing the baseline compiler revision against this change in isolated checkouts, and running `taskset -c 2 python3 scripts/benchmark_compute.py --calls 50000 --trials 9 --out /tmp/new-report.json` in each checkout. Use a new output path for every run; choose an allowed CPU. The benchmark files themselves are not duplicated in this change. Run `python3 -m unittest tests.test_native_operand_optimization tests.test_native_backend tests.test_native_ring3 tests.test_native_kernel tests.test_algorithm_examples -v` and `python3 scripts/test_native_linux.py`. The tests include explicit encoding, width/overshift and signed comparison cases, seeded independent scalar arithmetic oracles, and fault preservation for zero/overshift. All 42 accepted Ring3/kernel images in the recursive example corpus were byte-identical against baseline, and 32 accepted Linux images were built. No new QEMU or physical boot evidence is claimed by this slice.
