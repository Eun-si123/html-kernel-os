# Linux small return-only function inlining (N2.4)

Refs [#118](https://github.com/Eun-si123/html-kernel-os/issues/118), [#183](https://github.com/Eun-si123/html-kernel-os/pull/183), and [#184](https://github.com/Eun-si123/html-kernel-os/pull/184). The Linux backend inlines a single-return function only if its typed expression has at most 12 nodes and uses scalar parameters, literals, conversions, unary arithmetic, or allowed non-faulting binary arithmetic/bitwise/shift operations. Calls, arrays, division, remainder, control flow and local declarations inside the candidate body are excluded. Actual arguments are still evaluated exactly once in source order, including unused arguments that may fault; only after evaluation are the values assigned caller-saved R8..R11 registers. The inline expression uses the existing expression lowering and width normalization; these registers are not clobbered by any whitelisted operation. Nested argument calls finish before the registers are assigned. The ordinary function body remains emitted, and noneligible calls keep the original path. This is not a general register allocator or aggressive inliner; no IR, source-budget, public ABI, or Ring3/kernel changes. Linux attestation N2.4.

## Evidence

Same [function-call workload and driver](../compute/README.md), 50,000 calls x 64 rounds, 9 trials/backend, CPU 2 affinity, Ryzen 5 5625U. ABBA order against merged N2.3 (`db2d29381d8dc9313653ed54739c58d17a4bb851`); every checksum is `14315735986755901996`, independently computed by the Python oracle. Exact compiler/fixture hashes, tools, environment and samples in [raw report](small-inline-20261212.json).

| Order | Direct median CPU ms | GCC median CPU ms | Direct/GCC | Function group text bytes |
| --- | ---: | ---: | ---: | ---: |
| Before A | 11.588 | 3.067 | 3.778 | 155 |
| After A | 4.837 | 3.048 | 1.587 | 178 |
| After B | 4.966 | 3.037 | 1.635 | 178 |
| Before B | 10.469 | 3.040 | 3.444 | 155 |

Matched comparisons reduce CPU time by 58.3% and 52.6%. GCC remains faster here. The measured group grows 14.8%; both functions are still emitted. Across 32 accepted Linux example images, total text grows 19,184 -> 19,393 bytes (+1.1%); 8 grow, 24 unchanged. This is an intentional bounded speed/size tradeoff, not a general speed claim. All 42 accepted non-Linux example artifacts remain byte-identical. Shared-host load, frequency and code alignment are not fully controlled; no new QEMU/physical boot evidence.

Reproduce on an allowed x86-64 Linux CPU with `taskset -c 2 python3 scripts/benchmark_compute.py --workload calls --htmlk-only --calls 50000 --trials 9 --out /tmp/calls-new.json`, using isolated checkouts and a new output path per run. Run `python3 -m unittest tests.test_native_small_inline tests.test_native_operand_optimization tests.test_native_compact_encoding tests.test_native_literal_array tests.test_native_backend tests.test_native_ring3 tests.test_native_kernel tests.test_algorithm_examples tests.test_benchmark_compute -v` and `python3 scripts/test_native_linux.py`. Regression tests verify eligibility, actual omission of internal call fixups, retained original functions, nested arguments, four parameters, width normalization, dynamic overshift, fallback calls, unused argument faults and left-to-right fault order. CI must not enforce timing thresholds. A later size-aware profitability policy and register allocation need independent benchmarks; this narrow rule is deliberately not a proof of whole-program performance or correctness.
