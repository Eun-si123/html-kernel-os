# Linux native compact encoding (N2.2)

Refs [#118](https://github.com/Eun-si123/html-kernel-os/issues/118) and [#181](https://github.com/Eun-si123/html-kernel-os/pull/181). This incremental Linux-only change selects signed disp8 for frame offsets in -128..127, retaining disp32 otherwise. Both scalar and indexed frame accesses encode the same RBP-relative addresses (zero still needs an explicit displacement). Eligible literal arithmetic, bitwise operations, multiplication and comparisons use sign-extended imm8/imm32 only if the immediate represents the original 64-bit pattern exactly. Larger literals and nonliteral expressions retain the existing path. Fixed-width normalization, evaluation order, dynamic array and division/shift guards, language budgets, and all non-Linux code generation remain unchanged. The Linux attestation advances to N2.2; Ring3/kernel IDs stay N3.0/N4.0.

## Measured results

Same input-dependent function/driver as the [compute benchmark](../compute/README.md), 50,000 calls, 64 rounds each, 9 trials/backend, CPU 2 affinity on Ryzen 5 5625U. Baseline N2.1 PR #181 exact head `4ed409a841f0260e93f23fb25cbaa018e19ebfea` plus main `8804185ae1a57c032376367929f6dc63ee461d02` in an isolated local merge. ABBA order restores original compiler bytes for the last run. Each run has its own source hashes, compiler flags, host load and raw samples in [the report](compact-encoding-20261212.json). All checksums equal independent Python oracle `14014068777135859040`.

| Order | Direct CPU median (ms) | GCC CPU median (ms) | Direct/GCC | Function bytes |
| --- | ---: | ---: | ---: | ---: |
| Before A | 15.765 | 12.561 | 1.255 | 232 |
| After A | 10.454 | 9.984 | 1.047 | 184 |
| After B | 12.640 | 11.898 | 1.062 | 184 |
| Before B | 14.363 | 10.991 | 1.307 | 232 |

Raw CPU time decreased by 12.0–33.7% across the two comparisons. The contemporaneous GCC reference also varied; direct/GCC ratios decreased in both pairs, but are descriptive rather than a fully controlled causal estimate. Do not generalize these observations to other workloads or claim parity with C++/Rust. CPU frequency/sibling contention and shared host load were not controlled. The measured function text shrank 20.7%.

Recursive example corpus (same accepted sources, exact artifact hashes recorded): 32 Linux images, total machine-code text 22,756 -> 19,754 bytes (13.2% smaller), raw ELF bytes 35,218 -> 32,186 (8.6% smaller); 30 text sizes decreased, 2 unchanged, none increased. 42 accepted Ring3/kernel artifacts were byte-identical. This is an artifact comparison, not new QEMU or physical-hardware evidence.

## Reproduce

Use isolated checkouts of the recorded baseline and candidate, with the same benchmark fixture and toolchain. Run `taskset -c 2 python3 scripts/benchmark_compute.py --calls 50000 --trials 9 --out /tmp/compute-result.json` using an allowed CPU and new output path each run. Run `python3 -m unittest tests.test_native_compact_encoding tests.test_native_operand_optimization tests.test_native_backend tests.test_native_ring3 tests.test_native_kernel tests.test_algorithm_examples tests.test_benchmark_compute -v` and `python3 scripts/test_native_linux.py`. New tests cover explicit encoding bytes, sign extension, displacement boundaries, signed/unsigned wrapping, small/large arrays and unchanged out-of-bounds faults. No timing threshold is required in CI. No parser, API, runtime, budget or workflow changes.
