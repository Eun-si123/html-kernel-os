# Linux literal array address lowering (N2.3)

Refs [#118](https://github.com/Eun-si123/html-kernel-os/issues/118), [#182](https://github.com/Eun-si123/html-kernel-os/pull/182), and [#183](https://github.com/Eun-si123/html-kernel-os/pull/183). The Linux emitter uses an RBP-relative fixed displacement for an array load/store only when the canonical IR already marks the index statically in range and the index is a literal. The offset is the array's existing frame slot plus eight times the literal index. The backend checks the literal range again. No new range analysis, dynamic guard elimination, lifetime assumptions, or resource limits. Literal RHS loads also avoid the expression spill; other expressions use the existing path. Store values and potentially faulting left operands are still evaluated before the store or RHS read. Nonliteral constant expressions retain the existing path. Ring3/kernel bytes and IDs are unchanged. Linux ID advances to N2.3.

## Evidence

Same fixed-array workload and driver as PR #183, 50,000 calls x 64 rounds, 9 trials/backend, CPU 2 affinity, Ryzen 5 5625U. Compared exact N2.2 compiler from PR #182 to N2.3 candidate in ABBA order, restoring the exact baseline compiler for the last batch. Every run has identical checksum `3153664568040185299`. All raw samples, exact compiler and harness hashes, flags, environment and example artifact hashes are in [the report](literal-array-20261212.json).

| Order | Direct median CPU ms | GCC median CPU ms | Direct/GCC | Function bytes |
| --- | ---: | ---: | ---: | ---: |
| Before A | 16.189 | 4.895 | 3.307 | 333 |
| After A | 14.055 | 4.973 | 2.826 | 191 |
| After B | 12.971 | 4.578 | 2.833 | 191 |
| Before B | 16.542 | 4.044 | 4.091 | 333 |

The two raw CPU-time comparisons show 13.2% and 21.6% reductions; the native function is 42.6% smaller. Both contemporaneous GCC ratios improved, but shared-host load/frequency effects remain; GCC is still substantially faster here. The workload uses statically indexed arrays, so these results do not cover dynamically guarded array throughput. No general speed claim. Across the 32 accepted Linux example images, summed text bytes 19,754 -> 19,184 (2.9% smaller), 10 smaller, 22 unchanged, none larger. All 42 accepted Ring3/kernel artifacts are byte-identical, not new QEMU/physical boot evidence.

Reproduce with the benchmark runner and fixed array fixture from PR #183, exact versions recorded in the report: `taskset -c 2 python3 scripts/benchmark_compute.py --workload array --htmlk-only --calls 50000 --trials 9 --out /tmp/array-new.json`. Use isolated checkouts of each compiler, an allowed core, and a new report path. Run `python3 -m unittest tests.test_native_literal_array tests.test_native_compact_encoding tests.test_native_operand_optimization tests.test_native_backend tests.test_native_ring3 tests.test_native_kernel tests.test_algorithm_examples -v` and `python3 scripts/test_native_linux.py`. Tests cover real execution across all integer widths and large/small frames, fixed offset encoding, literal rejection, dynamic guard precedence, faulting store values, constant-expression fallback and lexical shadowing. No timing thresholds in CI.
