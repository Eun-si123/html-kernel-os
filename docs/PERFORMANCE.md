# Performance contract — native C++/Rust-class ambition

**Status:** project performance goal plus an exploratory fixed-program build/launch baseline; no CPU throughput, kernel performance, or release claim.

## Reading map

This page is the contract and the measurement ledger; current verified state is
in [STATUS.md](STATUS.md), and the backend rule-by-rule detail is in
[N2_NATIVE_BACKEND.md](N2_NATIVE_BACKEND.md).

**Contract:** [Plain-language goal](#plain-language-goal--한국어-설명) · [Engineering requirements](#engineering-requirements) · [Evaluation when expressive language constructs exist](#evaluation-when-expressive-language-constructs-exist-m2) · [Reproducible benchmarking procedure](#reproducible-benchmarking-procedure) · [Milestone gates](#milestone-gates--next-steps) · [References](#references)

**Measurement ledger:** [N5 exploratory Linux baseline](#n5-exploratory-linux-baseline-2026-12-12) · [N2.9 vs GCC/G++/Rust](#n29--same-host-same-driver-comparison-with-gcc-g-and-rust-2026-12-13) · [N5 whole-program corpus](#n5--whole-program-corpus-and-fixed-kernels-against-c-c-and-rust-2026-12-14) · [N2.12](#n212--caller-saved-homes-and-destination-directed-lea-2026-12-14) · [N2.13](#n213--a-branchless-compound-condition-and-shift-and-xor-into-the-destination-2026-12-14) · [N2.14](#n214--shorter-encodings-125--corpus-text-unchanged-time-2026-12-15) · [N2.15](#n215--frame-layout-by-size-class-53--corpus-text-unchanged-time-2026-12-17) · [N2.16](#n216--frame-blocks-by-weighted-access-density-04--corpus-text-no-program-worse-2026-12-17) · [N2.17](#n217--block-loop-counter-homes-rotated-unbounded-while-and-byte-rmw-pr-325-2026-12-22) · [N2.18](#n218--a-leaf-let-loads-straight-into-its-home-2026-12-24) · [N2.19](#n219--leaf-values-go-straight-to-their-destination-and-dead-copies-fold-2026-12-25) · [N2.20](#n220--a-64-bit-slot-leaf-compares-against-an-immediate-in-place-2026-12-25) · [N2.21](#n221--a-zero-literal-loads-into-rax-with-the-three-byte-xor-idiom-2026-12-25) · [N2.22](#n222--a-self-xorshift-v--v--v--k-is-folded-in-vs-own-home-2026-12-25) · [N2.23](#n223--a-slot-leaf-operand-is-named-by-the-instruction-memory-operand-2026-12-25) · [N2.24](#n224--a-literal-slot-write-is-one-immediate-store-2026-12-26) · [N2.25](#n225--zero-a-register-with-the-32-bit-xor-idiom-2026-12-26) · [N2.26](#n226--zero-registers-and-the-accumulator-with-the-2-byte-32-bit-xor-2026-12-26) · [N2.27](#n227--a-jmp-to-the-very-next-byte-is-not-emitted-2026-12-26) · [N2.28](#n228--a-forwarded-leaf-operand-operates-on-itself-in-rax-2026-12-26) · [N2.29](#n229--addsub-by-one-use-the-one-byte-shorter-incdec-form-2026-12-26) · [N2.30](#n230--a-shift-by-one-uses-the-two-byte-d1-form-2026-12-26) · [N2.31](#n231--a-for-index-stored-before-the-body-is-not-reloaded-2026-12-26) · [N2.32](#n232--a-u32-xor-or-and-or-right-shift-skips-the-trailing-mov-eaxeax-2026-12-28) · [N2.33](#n233--an-inlined-calls-result-is-computed-straight-into-its-destination-home-2026-12-28) · [N2.34](#n234--a-slot-homed-scalar-updates-in-place-through-a-memory-destination-2026-12-28) · [N2.35](#n235--three-more-u32-results-skip-the-trailing-mov-eaxeax-2026-12-28) · [N2.36](#n236--a-slot-homed-array-element-updates-in-place-2026-12-28) · [N2.37](#n237--a-slot-homed-local-stores-a-leaf-register-directly-2026-12-28) · [N2.38](#n238--a-computed-index-array-element-updates-in-place-2026-12-28) · [N2.39](#n239--a-zero-store-reuses-an-rax-that-is-already-zero-2026-12-28) · [N2.40](#n240--a-zero-store-after-the-array-zeroing-reuses-its-zero-rax-2026-12-28) · [N2.41](#n241--a-nested-commutative-operand-spills-the-left-to-a-scratch-register-2026-12-28) · [N2.42](#n242--a-zero-start-for-index-is-its-loop-counter-register-2026-12-28) · [N2.43](#n243--the-linux-runtime-helpers-drop-a-dead-frame-and-redundant-moves-2026-12-28) · [N2.44](#n244--the-linux-helpers-swap-their-arguments-with-xchg-and-keep-the-span-in-rbp-2026-12-28) · [N2.45](#n245--the-range-proof-sees-guard-clauses-loop-invariants-and-shift-counts-2026-12-29) · [N2.46](#n246--the-range-proof-bounds-loop-counters-iterations-and-guarded-cases-2026-12-29) · [N2.47](#n247--array-contents-and-relational-bounds-join-the-range-proof-literal-arrays-skip-the-zero-fill-2026-12-29) · [N2.48](#n248--a-register-homed-addsub-folds-into-lea-and-an-array-store-keeps-its-index-in-rcx-2026-12-29) · [N2.49](#n249--a-literal-array-is-one-data-blob-copy-and-the-linux-helpers-shrink-their-encodings-2026-12-29) · [N2.50](#n250--a-call-free-parameter-stays-in-its-abi-register-and-a-proven-loop-drops-its-max-counter-2026-12-29) · [N2.51](#n251--a-loops-own-test-bounds-its-max-counter-2026-12-29) · [N2.52](#n252--a-read-only-literal-array-stays-in-data-2026-12-30) · [N2.53](#n253--four-small-codegen-trims-2026-12-30) · [N2.54](#n254--the-last-max-loops-are-proven-from-their-own-bounds-2026-12-30) · [N2.55](#n255--a-data-word-reciprocal-one-test-masks-direct-guard-branches-and-slot-index-folds-2026-12-30) · [N2.56](#n256--bottom-tested-write-loop-rotated-indexed-for-and-a-codegen-size-combination-2026-12-30) · [N2.57](#n257--consecutive-literal-equality-chains-as-a-range-test-a-32-bit-buffered-count-and-loop-if-constant-folding-2026-12-30) · [N2.58](#n258--bare-constant-bounds-fold-into-loop-tests-provably-entered-count-up-while-loops-test-at-the-bottom-and-one-lea-buffer-addressing-2026-12-30) · [N2.59](#n259--direct-bytes-addressing-nested-repeat-rotation-in-place-set-and-tiny-loop-unroll-2026-12-30) · [N2.60](#n260--sse2-16-byte-psadbw-byte-sum-reduction-for-counted-bytes-loops-2026-12-30) · [N2.61](#n261--pure-let-temporary-helpers-inline-and-unreachable-inlined-functions-are-dropped-2026-12-30) · [N2.62](#n262--loop-body-and-branch-body-scalar-lets-take-leftover-registers-2026-12-30) · [N2.63](#n263--name-movabs-only-literals-through-data-words-in-entry-and-helpers-2026-12-31) · [N2.64](#n264--compact-small-immediate-moves-and-print-digit-step-2026-12-31) · [N2.65](#n265--byte-width-test-pushpop-slot-stores-digit-xchg-and-shared-input-failure-tails-2026-12-31) · [N2.66](#n266--store-rcx-index-fold-skips-literals-that-materialise-into-rcx-2026-12-31) · [N2.67](#n267--loop-head-test-bounds-in-place-bss-count-add-and-loop-counter-incdec-2026-12-31) · [N2.68](#n268--enter-frame-prologues-32-bit-helper-encodings-an-out_bytes-tail-jump-and-merged-literal-prints-2026-12-31) · [N2.69](#n269--a-zero-based-for-index-shares-the-counter-slot-print-helpers-swap-with-xchg-and-tail-jump-2026-12-31) · [Pre-N2.70 baseline — ENTER revert #502](#pre-n270-baseline--enter-frame-prologue-reverted-after-a-timing-check-502-2026-12-31) · [N2.70–N2.75 cumulative](#n270n275--cumulative-measurement-of-the-run-2027-01-01) · [N2.70](#n270--hot-path-codegen-trims-and-the-500-for-index-alias-fix-510-2026-12-31) · [N2.72](#n272--one-index-memory-operand-read-modify-write-for-static-bss-word-arrays-516-2026-12-31) · [N2.73](#n273--drop-the-redundant-shift-count-mask-on-bounded-u64-shifts-523-2026-12-31) · [N2.74](#n274--branchless-bit-tested-counteraccumulator-increments-528-2026-12-31) · [N2.75](#n275--absolute-addressed-static-bss-word-indexing-and-shift-base-trim-537-2027-01-01) · [N2.76](#n276--share-loop-counter-registers-with-disjoint-nested-lets-553-2027-01-02) · [N2.77](#n277--prune-range-decided-unsigned-branches-560-2027-01-02) · [N2.78](#n278--destination-form-nested-leaf-chains-and-indexed-frame-word-read-modify-write-572-2027-01-02) · [N2.79](#n279--loop-versioned-array-bounds-guards-for-bounded-leaf-loops-582-2027-01-02) · [N2.80](#n280--read_word-fast-path-scanner-for-linux-word-reads-594-2027-01-02) · [N2.81](#n281--non-zero-for-index-counter-aliasing-and-in-place-magic-mod-zero-compare-601-2027-01-02) · [N2.82](#n282--read_line-fast-path-scanner-for-linux-line-reads-609-2027-01-02) · [N2.83](#n283--bounded-shift-counter-scalar-homed-in-rcx-621-2027-01-02) · [N2.84](#n284--bulk-rep-movsb-fast-path-for-linux-read-modebytes-reads-638-2027-01-03) · [N2.71](#n271--register-resident-read-modeword-table-scanner-513-2026-12-31) · [Sieve workload fixture #503](#whole-process-linux-harness-the-sieve-workload-fixture-503-2026-12-31) · [Tiny-cpu workload fixture](#whole-process-linux-harness-the-tiny-cpu-workload-fixture-2027-01-01) · [Harness peak RSS and compile time](#whole-process-linux-harness-child-peak-rss-and-htmlk-compile-time-544-2027-01-01) · [Compute kernels #443](#compute-kernels-guarded-array-non-inlined-call-and-bytes-streaming-pr-443-2026-12-30) · [Linux programs at `160eb17`](#linux-program-measurements-at-160eb17-2026-12-20-audit-io-buffering-large-arrays-recursion) · [Linux programs at `a7954ca`](#linux-program-measurements-at-a7954ca-2026-12-21-fresh-benchmark-pr-313316)

## Plain-language goal / 한국어 설명

HTML Kernel 언어는 **Python처럼 배우기 쉽고, C++·Rust에 가까운 네이티브 성능**을 목표로 해. HTML 태그는 소스 문법일 뿐, 실행 때마다 브라우저 또는 인터프리터가 태그를 해석하도록 만들 필요는 없어.

- **Confirmed owner preference:** fast ahead-of-time (AOT) compiled native programs, without a mandatory browser/JavaScript/Python interpreter at target runtime.
- **Not confirmed:** percentage of C++/Rust performance, particular LLVM backend, or a specific target benchmark threshold.
- **Current implementation:** the bounded typed language supports Linux ELF, Ring3 HKEX and kernel ELF64 objects via the direct backend, with generated C retained for differential comparison. See [NATIVE_BACKEND.md](NATIVE_BACKEND.md). The fixed small programs below do not isolate steady-state CPU throughput.
- Build-time Python and C are permitted during prototyping; runtime dependencies must be disclosed and justified.

## Engineering requirements

1. **Native/AOT by default:** compilation happens before execution. Do not silently introduce per-tag interpretation, browser runtime, Python VM, or garbage collector into kernel hot paths.
2. **Use a real optimizing backend:** for the current C-as-IR prototype, ensure normal native compilation at `-O2` works. Consider LLVM IR/native lowering only when measured benefits justify complexity. `-O3` is an experiment, not an automatic upgrade.
3. **Zero avoidable abstraction overhead:** simple arithmetic, branching, function calls, and memory accesses should lower to direct native operations. Prefer inline/monomorphized small generic constructs where tests show a benefit; do not promise absolute zero overhead.
4. **Safety must survive optimization:** explicit type widths, overflow policy, alignment, aliasing/ownership, pointer privileges, atomics and concurrency semantics are requirements for fast **correct** code. Do not rely on undefined behavior or unchecked user I/O to win benchmarks.
5. **Runtime vs build-time costs:** track executable code size, runtime RAM use, CPU time, tail latency, and compile time separately. Boot latency, interrupt cost, binary size and debugging also matter for an OS.
6. **No fabricated speedups:** never label code “as fast as Rust/C++” from a compiler's brand, generated assembly, constant-folded empty loops, or QEMU execution time.

## Evaluation when expressive language constructs exist (M2+)

Use **equivalent** kernels/programs in HTML Kernel, C++ and Rust. Match algorithm, integer semantics, inputs, output checks, allocation strategy and external I/O. Compile with documented stable toolchain versions and comparable `-O2` / release configurations on the **same** CPU architecture and target-feature level.

Initial representative workloads:

| Category | What to measure | Confounders to control |
| --- | --- | --- |
| Integer arithmetic and control flow | cycles / throughput, correctness | overflow semantics, dead-code elimination, constant folding |
| Array iteration and memory access | bytes processed/s, cache misses | layout, bounds checks, alignment, vectorization, memory size |
| Functions, recursion and calls | throughput, code size | inlining decisions, recursion depth, calls optimized away |
| Allocations and ownership | operations/s, peak memory | allocator policy, allocation pattern, cleanup |
| Kernel-specific (after M3/M4) | context switch, syscall/interrupt latency | QEMU overhead, privilege level, scheduler, tracing, timer |

## Reproducible benchmarking procedure

1. **Before timing**, validate identical outputs/checksums, test edge cases and keep work observable so optimizing compilers cannot eliminate it.
2. Capture OS/firmware/CPU/microcode, power state, clock behavior, build options, compiler versions, commit SHA and input sizes; warm up where appropriate.
3. Run repeated independent trials under controlled conditions, report medians and variability, optionally p95 for latency, plus raw data and scripts. Repeat in shuffled order and treat noise as uncertainty.
4. Compare each measured implementation with both baselines, and investigate regressions in generated code, unsafe assumptions and unnecessary runtime work. Record meaningful differences but **do not choose or claim an arbitrary percentage before a baseline exists**.
5. Separate **QEMU functional tests** from native-machine performance measurements. Never compare QEMU timing with native C++/Rust results and claim language parity.
6. If an optimization improves speed but breaks correctness, memory safety, reproducibility, or practical build/debug cost, it is a failed change.

## Milestone gates / next steps

- **M1:** ensure the HTML-generated code boots in QEMU; also build an optimized native object. This is a compile/boot check **not a speed benchmark**.
- **M2:** implement sufficient typed language constructs for first like-for-like C++/Rust benchmarks; publish reproducible harness and measurements **before** a numerical performance claim.
- **M3–M6:** evaluate allocator, memory, syscall, scheduler and physical-device performance as each is implemented; preserve correctness and safety gates.

Current status: **exploratory native build/launch measurements below; steady-state CPU and kernel performance NOT BENCHMARKED**. Promote broader performance claims only with exact code and test evidence in [STATUS.md](STATUS.md), per [VALIDATION.md](VALIDATION.md).

## References

- [Clang optimization options](https://clang.llvm.org/docs/CommandGuide/clang.html)
- [The Rust Performance Book — Benchmarking](https://nnethercote.github.io/perf-book/benchmarking.html)
- [Cargo benchmarking](https://doc.rust-lang.org/cargo/commands/cargo-bench.html)

## N5 exploratory Linux baseline (2026-12-12)

This slice addresses the measurement part of [#118](https://github.com/Eun-si123/html-kernel-os/issues/118), not browser guest integration or self-hosting. It reuses the four [algorithm examples](../examples/algorithms/README.md) and their independent Python reference outputs. The [benchmark runner](../scripts/benchmark_native.py) builds actual ELF executables and rejects any mismatch in stdout, stderr or exit status on every run. Independent equivalent C++20 and Rust implementations of the fixed-seed 128-pair Monte Carlo example are provided in [C++](../benchmarks/monte_carlo.cpp) and [Rust](../benchmarks/monte_carlo.rs).

Reproduce on a trusted x86-64 Linux machine with GCC, G++ and rustc (or pass `--htmlk-only` to omit the independent reference compilers):

```sh
python3 -m unittest tests.test_algorithm_examples tests.test_benchmark_native -v
# Choose a CPU allowed by the current affinity mask; this run used CPU 2.
taskset -c 2 python3 scripts/benchmark_native.py --builds 5 --runs 51 --out /tmp/htmlk-n5-report.json
```

The report must be a new path. The runner has bounded trial counts and subprocess timeouts; it only executes the fixed repository-owned fixtures and compiler outputs, not arbitrary user/model inputs. It shuffles backend order with seed 118, checks every build, warms each program three times, and reports all samples, median, min and max. No timing threshold is enforced by CI. Source hashes, compiler versions/flags, base revision, harness hash, affinity, microcode, governor and load are recorded. Build timing starts with source in memory and includes writing the executable: direct emission runs in-process; generated C includes translation, source write and GCC invocation/link; C++/Rust use already-authored source and compiler invocation/link. Execution is whole-process wall time including launch, dynamic loading where applicable, stdout capture and output validation.

Measured on AMD Ryzen 5 5625U, Linux 7.0.0-48-generic, Python 3.14.4, GCC/G++ 15.2.0, Rust 1.93.1, CPU affinity 2, powersave governor. The shared server was not idle (one-minute load 5.47–5.59); clock and sibling contention were not controlled. Compiler base `ba0d54c9501920f0f49d9d4ed6b2c416321ca9aa`; exact working-tree harness and source hashes are in the [raw report](../benchmarks/results/ryzen5625u-20261212.json). The preliminary unpinned pilot also passed all output checks; the pinned repeat below is the recorded baseline.

| Program | Backend | Build median (ms) | Whole-process run median (ms) | File bytes |
| --- | --- | ---: | ---: | ---: |
| fibonacci | direct | 2.586 | 1.774 | 1494 |
| fibonacci | gcc | 81.663 | 2.125 | 16216 |
| rule30 | direct | 4.163 | 1.588 | 3348 |
| rule30 | gcc | 111.158 | 1.629 | 16304 |
| xoshiro256 | direct | 5.834 | 1.568 | 4805 |
| xoshiro256 | gcc | 97.152 | 1.857 | 16704 |
| monte-carlo-pi | direct | 6.701 | 1.493 | 2988 |
| monte-carlo-pi | gcc | 65.769 | 1.849 | 16664 |
| monte-carlo-pi | g++ | 99.119 | 1.844 | 16016 |
| monte-carlo-pi | rustc | 247.176 | 2.179 | 11808944 |

Interpretation: direct emission avoids external compiler startup and produces smaller raw artifacts for these examples. **Do not infer a CPU speed ratio**: all inputs are fixed, the optimizer may fold work, bounded programs are tiny, and startup/output dominates these measurements. Native ELF has no libc; GCC/C++ use different link/runtime packaging, Rust includes its own runtime and distribution-specific symbol/metadata content. File sizes are raw/unstripped, not normalized code size or memory use. The numbers are not comparable to QEMU boot timings or a general language ranking. The independent references cover only the Monte Carlo example, not all language features.

Next evidence gate: separately design an identical, input-dependent computation workload with observable output and controlled work size, isolate computation from startup/I/O, measure repeated native trials under lower contention, inspect optimizer elimination and assembly, and report uncertainty. Preserve the existing fixed-width, array and execution-budget semantics; no relaxation or optimization is implied by this baseline.

## N2.9 — same-host, same-driver comparison with GCC, G++ and Rust (2026-12-13)

Fixed-function evidence, not a language ranking. The four
[compute fixtures](../benchmarks/compute/README.md) are 64-round `u64` mixing
functions (`mix`, `branch`, `array`, `calls`) driven by one C driver through the
same calling convention for every backend; 50,000 calls per trial, 21 trials per
backend per run, CPU affinity pinned to one core, seed 20261212, the order of
backends shuffled per trial with that seed, and every single trial validated
against an independent Python oracle with empty stderr before being timed.
`gcc -O2`, `g++ -O2` and `rustc opt-level=2` were built from the repository's own
fixtures and flags; all four toolchains ran on the same host in the same session.
Median wall clock of the measured call loop, ms (run A / run B), and the
compiled size of the timed function:

| Workload | N2.0 | N2.8 | **N2.9** | gcc -O2 | N2.8→N2.9 | N2.0→N2.9 | N2.9 fn bytes (gcc) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 11.465 / 11.462 | 11.457 / 11.614 | **11.380 / 11.495** | 11.37–11.54 | −0.9% | −0.2% | 155 (112) |
| branch | 12.215 / 12.250 | 8.640 / 8.604 | **7.721 / 7.723** | 6.61–6.62 | **−10.4%** | **−36.9%** | 128 (61) |
| array | 12.472 / 12.483 | 4.753 / 4.768 | **4.425 / 4.429** | 4.41–4.45 | **−7.0%** | **−64.5%** | 158 (67) |
| calls | 9.657 / 9.682 | 3.610 / 3.609 | **3.608 / 3.597** | 3.50–3.53 | −0.2% | **−62.8%** | 170 (56) |

N2.9 is register-direct operands (an operand that already lives in a register is
named by the instruction instead of copied through `RCX`), loop counters in
callee-saved registers instead of a stack slot, a pool of repeated 64-bit
literals loaded once in the prologue, and two peepholes (`(x & mask) == 0` as one
`TEST`, `CMP r64, 0` as `TEST r64, r64`). Design, refusals and per-workload
evidence: [N2 backend §13](N2_NATIVE_BACKEND.md); raw samples and hashes:
[n29 report](../benchmarks/compute/n29-20261213.json).

Reading it honestly:

- **`mix` is at its arithmetic floor for everyone.** Its 64-round body is a
  single dependency chain — `(v ^ (v>>30)) * C` twice and `(v ^ (v>>31)) + C`
  once = 13 cycles per iteration at the measured 3.66 GHz — and this emitter,
  GCC, G++ and Rust all measure 13.0 cycles per iteration (3.54 ns). No compiler
  can go faster on this function, so `mix` carries no speed signal in either
  direction and is the control row. It is also why the 22.02 ms vs 11.74 ms pair
  recorded on the Ryzen 5 5625U host is not reproduced: on this server part a
  spilled loop-carried value is forwarded without extending the chain.
- **The 22.02 ms figure is a different CPU, not a different compiler.** The
  original N5 baseline and the N2.1–N2.8 slices were measured on a mobile
  Ryzen 5 5625U; this table is an EPYC 9R14 guest. Only same-host rows are
  compared here, which is why the N2.0 column is re-measured rather than quoted.
- **Where the workload has real headroom, the gap is now small.** `array` and
  `calls` are at GCC parity (1.00× and 1.03×), `mix` is at the chain floor for
  every backend, and `branch` is 1.17× GCC because GCC updates its loop-carried
  value in place while this emitter copies it through `RAX` per statement —
  closing that needs a destination-directed lowering that this backend
  deliberately does not have.

Not claimed: general language performance, whole-program or kernel speed, Ring3
timing, or transferability to another microarchitecture. Frequency, sibling
contention and code placement are uncontrolled; the process CPU clock is
quantised in this guest, so wall clock around the call loop is the metric
([runner notes](../benchmarks/compute/README.md)).

## N5 · Whole-program corpus and fixed kernels against C, C++ and Rust (2026-12-14)

Status: **descriptive measurement of the fixed repository fixtures on one shared
host**, not a language ranking, release claim or steady-state kernel benchmark.
Every program and kernel here is validated against an independent Python oracle
before its timing is used; no timing threshold is enforced in CI.

This slice answers #118's comparison question after the #240–#247 passes
(dead-store elimination, constant propagation, invariant-prefix hoisting, local
CSE and branch pruning, then the new graph, heap, hash-table, ring-buffer,
memory-pool and handle-pool examples). It (a) compares **all four backends** on
the **fourteen fixed programs** in `examples/algorithms/` and (b) re-measures the
existing **fixed compute kernels** on the latest `main`.

### What changed in the harness

- Every corpus program now has an **independent C++20 and Rust implementation**
  of the same fixed computation in
  [`benchmarks/compute/programs/`](../benchmarks/compute/programs/README.md),
  so `g++ -O2` and `rustc -C opt-level=2` are measured on the actual programs,
  not only on the Monte Carlo example. `rustc` has no `-O2`; `-C opt-level=2`
  is the equivalent flag and the existing fixtures already used it.
- Timed runs alternate forward and reversed backend order, so every even run
  count forms complete **ABBA blocks**; build order is still shuffled with the
  seed. `--runs` and `--trials` record the actual sample count.
- Both runners now report the **.text section size** of every executable
  (`objcopy`), next to the whole-file size, and the direct backend still reports
  the exact emitted code length.
- `scripts/bench_disasm.py` disassembles the **same exported symbol**
  (`htmlk_fn_mix`) for all four backends and counts instructions, memory
  operands, stack operands, loads/stores, conditional branches, jumps and calls.

### Environment and method

- Host: AMD EPYC 9R45, 4 vCPU guest, Linux 6.12.118-guest-1.2, Python 3.12.16.
  Shared host; one-minute load 0.68–1.51 during the runs. CPU affinity pinned to
  CPU 2 with `taskset` for every run. This guest exposes no `cpufreq`, so
  governor, scaling frequencies and clock isolation are **not** controlled, and
  the process CPU clock is quantised (a 17-call edge check can read 0 ns), so
  wall clock around the driver loop remains the metric.
- Toolchains, all on the same host in the same session: `gcc`/`g++` 14.2.0
  (Debian 14.2.0-19), `rustc` 1.100.1, `objcopy` 2.44. The sandbox has no system
  compiler image, so GCC/G++ were invoked from a locally unpacked Debian
  toolchain; versions are recorded in every report.
- Corpus: 14 programs, 3 builds, 3 warm-up launches, **40 timed launches** per
  backend per program, seed 118. The Monte Carlo C++/Rust references are the
  existing [benchmarks/monte_carlo.cpp](../benchmarks/monte_carlo.cpp) and
  [.rs](../benchmarks/monte_carlo.rs); the other 13 are new.
- Kernels: 11 workloads, 50,000 calls × 64 rounds per trial, **16 trials**, seed
  20261212, three independent passes; the table below uses the median of the
  three per-pass medians. Raw samples, checksums, source hashes, flags and tool
  versions: [kernels-20261214.json](../benchmarks/compute/kernels-20261214.json),
  [programs-20261214.json](../benchmarks/compute/programs-20261214.json),
  [disasm-20261214.json](../benchmarks/compute/disasm-20261214.json).

### Fixed kernels: computation isolated from startup

Median wall clock of the timed call loop in ms, direct / `gcc -O2` / `g++ -O2` /
`rustc opt-level=2`, and the direct:compiler ratio. Three passes agreed within
±1.5% on every ratio (largest per-pass spread: `branch` 1.113–1.127 against GCC,
`local-cse` 0.995–1.009).

| Workload | direct | gcc | g++ | rustc | direct/gcc | direct/g++ | direct/rustc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 9.313 | 9.328 | 9.322 | 9.317 | 0.998 | 0.999 | 1.000 |
| branch | 7.526 | 6.751 | 6.723 | 6.795 | **1.115** | **1.119** | **1.108** |
| array | 3.707 | 3.630 | 3.619 | 3.625 | 1.021 | 1.024 | 1.023 |
| calls | 2.892 | 2.884 | 2.888 | 2.891 | 1.003 | 1.001 | 1.000 |
| compound | 7.934 | 7.816 | 7.719 | 8.575 | 1.015 | 1.028 | 0.925 |
| phases | 2.889 | 2.884 | 2.891 | 2.889 | 1.002 | 0.999 | 1.000 |
| dead-stores | 2.863 | 2.865 | 2.872 | 2.857 | 0.999 | 0.997 | 1.002 |
| loop-constants | 2.898 | 2.882 | 2.877 | 2.883 | 1.005 | 1.007 | 1.005 |
| invariant-prefix | 2.194 | 2.178 | 2.192 | 2.199 | 1.007 | 1.001 | 0.998 |
| local-cse | 3.622 | 3.602 | 3.606 | 3.061 | 1.005 | 1.004 | **1.183** |
| constant-branch | 2.893 | 2.881 | 2.890 | 2.887 | 1.004 | 1.001 | 1.002 |

Reading it honestly:

- **Eight of eleven workloads are within 1% of GCC and G++**: `mix`, `calls`,
  `phases`, `dead-stores`, `loop-constants`, `invariant-prefix`, `local-cse` and
  `constant-branch` (largest deviation 0.7%), all inside the run-to-run spread of
  this host. Those kernels are latency-bound arithmetic chains, so the emitter's
  extra frame traffic (below) does not reach the critical path.
- **`branch` is the one real, repeatable loss: 11.5% against GCC, 11.9% against
  G++, 10.8% against Rust.** At 50,000 calls the 0.78 ms difference is 15.5 ns
  per call. The inner loops are effectively identical (same `test`/`jne`, same
  `shr`/`xor` vs `lea`), so this is per-call fixed cost in the emitted function,
  not a slower loop body — see the disassembly section.
  *(That diagnosis was wrong and is corrected below: the loss was the
  data-dependent jump, and N2.11's `CMOV` lowering put `branch` at 0.396× GCC.
  The number above is the 2026-12-14 state, before N2.11.)*
- **`array` (+2.1–2.4%) and `compound` (+1.5% GCC, +2.8% G++) are small but
  consistent**; `compound` is 7.5% *faster* than Rust, and `local-cse` is 18%
  *slower* than Rust, which shows these residuals are instruction-scheduling and
  code-placement artefacts of each compiler rather than a language property.
- `mix` remains the control row: a single 64-round dependency chain at the
  arithmetic floor for all four backends, so it carries no speed signal.

### Whole-program corpus: output equality, size, build and launch

All 56 program/backend pairs produced byte-identical stdout with empty stderr
and exit status 0, matching the independent Python oracles; every build, warm-up
and timed launch was re-validated, so no program was timed on unchecked output.
Compiled `.text` bytes and whole-file bytes:

| Program | .text direct | gcc | g++ | rustc | file direct | gcc | g++ | rustc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fibonacci | 676 | 842 | 409 | 242,035 | 1,081 | 16,184 | 16,008 | 4,492,744 |
| rule30 | 1,977 | 1,737 | 1,001 | 242,771 | 2,455 | 16,272 | 16,008 | 4,493,664 |
| xoshiro256 | 2,615 | 2,506 | 1,033 | 243,315 | 3,365 | 16,688 | 16,008 | 4,494,656 |
| monte-carlo-pi | 1,426 | 1,195 | 537 | 241,971 | 1,900 | 16,640 | 15,960 | 4,492,704 |
| crc32 | 607 | 664 | 393 | 241,795 | 963 | 16,144 | 15,960 | 4,492,368 |
| sort-search | 1,142 | 883 | 617 | 242,451 | 1,499 | 16,288 | 15,960 | 4,493,256 |
| bitset-sieve | 819 | 819 | 553 | 242,131 | 1,179 | 16,144 | 15,960 | 4,492,824 |
| rle-roundtrip | 1,158 | 1,011 | 761 | 242,819 | 1,515 | 16,336 | 15,968 | 4,493,848 |
| tiny-cpu | 1,875 | 1,267 | 857 | 243,315 | 2,235 | 16,336 | 15,960 | 4,494,032 |
| graph-bfs | 1,024 | 947 | 617 | 243,107 | 1,379 | 16,336 | 15,960 | 4,494,024 |
| min-heap | 1,198 | 819 | 633 | 242,547 | 1,555 | 16,144 | 15,960 | 4,493,552 |
| hash-table | 1,380 | 1,075 | 809 | 242,643 | 1,739 | 16,144 | 15,960 | 4,493,320 |
| ring-buffer | 931 | 883 | 665 | 242,387 | 1,291 | 16,144 | 15,960 | 4,493,288 |
| memory-pool | 1,968 | 1,331 | 1,033 | 243,539 | 2,323 | 16,144 | 15,960 | 4,494,224 |

Aggregate: HTMLK direct emits **18,796 bytes** of code for the corpus, GCC
**15,979**, G++ **9,918**, Rust **3.40 MB** (Rust statically links its runtime;
its `.text` figure is dominated by `std`, not by the program). G++'s own
generated code is smaller than the direct emitter on every one of the fourteen
programs (0.38×–0.71×, median 0.56×); GCC's is smaller on eleven, equal on one
(`bitset-sieve`, 819 B) and larger on two (`fibonacci`, `crc32`).

Whole-process launch (median of 40 timed launches, ms) and child CPU time
(`RUSAGE_CHILDREN`, includes `exec` and dynamic loading):

| Program | launch direct | gcc | g++ | rustc | child CPU direct | gcc | g++ | rustc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fibonacci | 0.144 | 0.459 | 0.510 | 0.444 | 0.056 | 0.239 | 0.236 | 0.332 |
| rule30 | 0.222 | 0.314 | 0.355 | 0.516 | 0.145 | 0.228 | 0.229 | 0.422 |
| xoshiro256 | 0.147 | 0.300 | 0.322 | 0.423 | 0.064 | 0.219 | 0.231 | 0.324 |
| monte-carlo-pi | 0.135 | 0.305 | 0.316 | 0.500 | 0.054 | 0.220 | 0.225 | 0.312 |
| crc32 | 0.126 | 0.297 | 0.303 | 0.398 | 0.045 | 0.219 | 0.219 | 0.306 |
| sort-search | 0.129 | 0.296 | 0.308 | 0.403 | 0.051 | 0.218 | 0.226 | 0.311 |
| bitset-sieve | 0.146 | 0.321 | 0.375 | 0.433 | 0.060 | 0.226 | 0.234 | 0.329 |
| rle-roundtrip | 0.142 | 0.346 | 0.375 | 0.435 | 0.057 | 0.254 | 0.231 | 0.332 |
| tiny-cpu | 0.130 | 0.299 | 0.313 | 0.418 | 0.054 | 0.221 | 0.227 | 0.323 |
| graph-bfs | 0.125 | 0.289 | 0.302 | 0.397 | 0.050 | 0.211 | 0.220 | 0.305 |
| min-heap | 0.123 | 0.292 | 0.304 | 0.398 | 0.049 | 0.214 | 0.220 | 0.305 |
| hash-table | 0.126 | 0.295 | 0.320 | 0.415 | 0.051 | 0.218 | 0.223 | 0.318 |
| ring-buffer | 0.125 | 0.290 | 0.302 | 0.396 | 0.050 | 0.213 | 0.219 | 0.305 |
| memory-pool | 0.134 | 0.291 | 0.301 | 0.408 | 0.059 | 0.215 | 0.221 | 0.317 |

Build medians in this session: direct **2.2–7.0 ms** in-process, GCC
**37.1–111.5 ms**, G++ **30.9–268.0 ms**, `rustc` **52.7–1,683.1 ms**, all
including writing the executable and, for the compilers, toolchain startup and
link. **Build medians are page-cache sensitive**: an earlier session on the same
host, same flags and same sources measured GCC 67.6–552.4 ms, G++ 60.4–432.5 ms
and `rustc` 289.8–2,734.8 ms. Use them to order magnitudes, not as a stable
build-time ratio.

**What these numbers do and do not say.** The language bounds a program to
20,000 runtime steps, 64 loop iterations and 64 array elements, so every corpus
program computes for microseconds and the whole-process figures are **launch
and initialisation, not computation**: the direct backend starts 1.4–3.2× faster
than the GCC binary (2.0–2.4× for most programs), 1.6–3.5× faster than the G++
binary and 2.3–3.7× faster than the Rust binary, because its artifact is a
963–3,365-byte static ELF with no dynamic loader, while the compiler outputs are
~16 KB dynamically linked binaries or a 4.5 MB static Rust binary. A second
session on the same host reproduced every direct launch median within 0.02 ms,
while the dynamically linked and Rust medians moved by up to 0.15 ms (one Rust
first-program outlier by 0.60 ms), so treat those as ±0.15 ms at best. Do not
read this table as a runtime speed ratio; the kernel table above is the computation comparison, and even that covers
one fixed function per row, not general programs.

### Where the remaining gap comes from (objdump, same symbol)

Static counts of the exact benchmark function, all four backends, direct shown
against the two closest references:

| Workload | direct insns / bytes / stack ops | gcc | g++ | rustc | direct jcc / jmp | gcc jcc / jmp |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 40 / 143 / 5 | 23 / 112 / 0 | 23 / 111 / 0 | 33 / 136 / 0 | 1 / 1 | 1 / 0 |
| branch | 29 / 110 / 5 | 17 / 61 / 0 | 17 / 59 / 0 | 26 / 88 / 0 | 3 / 2 | 3 / 1 |
| array | 45 / 144 / 6 | 16 / 67 / 0 | 16 / 66 / 0 | 23 / 89 / 0 | 1 / 1 | 1 / 0 |
| calls | 30 / 97 / 5 [^calls] | 13 / 56 / 0 | 13 / 55 / 0 | 27 / 106 / 0 | 1 / 2 | 1 / 0 |
| compound | 33 / 136 / 5 | 19 / 60 / 0 | 19 / 58 / 0 | 21 / 73 / 0 | 5 / 2 | 5 / 1 |
| phases | 103 / 369 / 5 | 68 / 278 / 0 | 12 / 56 / 0 | 26 / 90 / 0 | 8 / 1 | 8 / 0 |
| dead-stores | 29 / 95 / 5 | 12 / 57 / 0 | 12 / 56 / 0 | 26 / 90 / 0 | 1 / 1 | 1 / 0 |
| loop-constants | 30 / 105 / 8 | 12 / 57 / 0 | 12 / 56 / 0 | 26 / 90 / 0 | 1 / 1 | 1 / 0 |
| invariant-prefix | 32 / 100 / 4 | 14 / 52 / 0 | 14 / 51 / 0 | 27 / 90 / 0 | 1 / 1 | 1 / 0 |
| local-cse | 29 / 97 / 9 | 13 / 61 / 0 | 13 / 60 / 0 | 30 / 105 / 0 | 1 / 1 | 1 / 0 |
| constant-branch | 24 / 78 / 5 | 12 / 57 / 0 | 12 / 56 / 0 | 26 / 90 / 0 | 1 / 1 | 1 / 0 |

[^calls]: The harness extracts the contiguous `mix`+`step` region for this
workload so that no external fixup is needed; 14 of the 44 instructions and 59 of
the 156 bytes in that region are a separately emitted copy of `step` that the
timed loop does not execute. The table therefore lists the executed `mix`
function only. GCC inlines `step` and its object contains only `mix`.

Concrete causes visible in the emitted code (the 2026-12-14 state: N2.10, before
N2.11 and N2.12; four of these five were then measured and three of them turned
out not to cost time — see the correction below the list):

1. **A stack frame on every function, even leaf functions.** Every direct
   fixture reads or writes `-0x8(%rbp)` (4–12 stack operands per kernel); GCC,
   G++ and Rust keep all values in registers (0 stack operands). For `mix` the
   parameter is stored on entry and reloaded immediately, and for `calls` the
   two-argument helper keeps both arguments in the frame.
2. **Redundant register-to-register copies.** Each `set` of an existing local is
   lowered as `mov src,dst` into that local's home register rather than into the
   value that the next instruction consumes, so `mix` spends four `mov` per
   iteration (28 GCC instructions vs 40 direct for the same loop).
3. **Extra unconditional jumps and a fixed epilogue.** Every direct function ends
   with `jmp` to a shared return block plus a `mov reg,%rax` copy and a dead
   `mov $0,%eax` path; GCC returns from the loop directly and has no jump.
4. **Prologue/epilogue push-pop of callee-saved registers** (3–5 pushes) that the
   compilers avoid entirely in these leaf functions.
5. **Code size consequences**: the same computation is 1.5×–2.8× more
   instructions and 1.3×–2.3× more bytes than GCC (`array` 45 vs 16
   instructions and 144 vs 67 bytes; `phases` 369 vs 278 bytes for GCC and 56 for
   G++).

Why eight kernels still measure at parity: their inner loop is a single
dependency chain, so the spills, copies and prologue sit **off the critical
path**; L1 store-to-load forwarding absorbs the frame traffic. `branch` is the
clean counter-example: identical loop body, 0.78 ms (15.5 ns/call) lost to the
per-call prologue, frame traffic and the extra `jmp`, because its
data-dependent compare feeds a branch that cannot overlap them. `calls` shows the opposite lesson: 30 executed instructions against
GCC's 13, and a 0.2% measured difference, because both loops are bound by the
same serial `xor`/`lea`/`add` chain.

**Correction, after measuring the five causes (N2.11, N2.12).** The list above
is what the bytes said, and four of its five items predicted wrongly. Each was
implemented and measured against the same harness, and only one changed the
time:

* **The frame, the shared epilogue and the push/pop are a code-size change, not
a speed change on these kernels.** N2.11 removed the frame and the trailing
`JMP`/return copy from every register-only leaf and N2.12 removed the
callee-saved `PUSH`/`POP` by homing a call-free function's values in caller-saved
registers. Every kernel in the table above except `branch` then measured between
0.98× and 1.02×, and two arms that emitted *identical bytes* (the noise check)
measured 0.99× and 1.04×. The 0.78 ms that `branch` was losing was therefore
not the prologue at all.
* **`branch` was losing 11 % to its data-dependent branch.** The loop's
condition is the parity of the loop-carried value, so the emitted `TEST`/`JNE`
is a jump no predictor resolves for free. Lowering the one-assignment
`<if>/<else>` to `CMOV` took `branch` from 1.115× GCC to **0.396×** (−58.8 %
paired; −10 % more came from the N2.12 address forms inside that loop) and left
`compound`, which keeps its compound condition, at 1.08×. That is the real
answer to "where the `branch` gap comes from", and it is a control-flow
artefact, not call overhead.
* **The per-statement `MOV` into a home was only worth removing where it was
coupled with arithmetic.** N2.12's destination-directed `LEA` turns
`(v >> 7) ^ ... * 3 + 1` into one `LEA` into the destination and removed 3 of
the 13 instructions in `array`'s loop body; that measured −2 to −3 %, right at
this host's noise floor, and 0 % on the straight chains where the copy is
rename-eliminated.

What is left in the emitted code is *size*, not latency: `array` is still 31
instructions against GCC's 16 and 1.8–3 % slower, `compound` is level on
instruction count and 7.5–8 % slower for its five conditional branches, and the
`mix` control row is at the arithmetic floor for all four backends.

### What the next round is, in measurement order (reconciled 2026-12-17)

Every earlier item of this list has now been measured rather than argued, and
this revision reconciles it with what N2.11–N2.16 actually delivered. The list is
ordered by measured headroom; no target percentage is set in advance.

1. ~~**`compound` (1.075–1.081× GCC):** its five conditional branches remain
   because N2.11's select needs a single comparison.~~ **Delivered by N2.13:**
   the tree is now `SETcc` bytes folded with `AND`/`OR` and one `CMOV`, which
   took `compound` to **0.789× GCC** with one `Jcc` per iteration instead of
   five. Re-measured at 0.785× by N2.15 from byte-identical function code.
2. ~~**`array` (1.018–1.030× GCC):** 31 instructions against 16.~~ **Closed by
   N2.13 and N2.14:** both element updates shift and xor in the element's own
   home (31 → 29 instructions), compact encodings took the function from 105 to
   98 bytes, and the row has measured 1.003–1.009× GCC since. What is left is
   GCC's reuse of one register for a dead element — a coalescing decision, not a
   copy this emitter can remove — and it is inside this host's noise band.
3. **`calls` — restated, and still open.** The earlier wording ("the inlined
   `step` body is re-emitted after the loop as well; removing the dead copy is a
   size win") described the bytes correctly and the cause wrongly. The 46 bytes
   in question are the **standalone `step` function** that follows `mix` in the
   image, not a copy the loop executes: `_small_inline_expression` inlines `step`
   at its only call site, so the emitted function has no caller in this fixture,
   and `scripts/bench_disasm.py` counts it only because it extracts the
   contiguous `mix`..helpers region. Removing it is therefore *unreferenced
   function elimination* at image level — it changes the set of exported
   functions and the harness's region contract — not a peephole, and it needs
   its own slice and size-budget evidence. Not started, deliberately.
4. ~~**`local-cse` (1.167× Rust, 0.994× GCC):**~~ **Answered by N2.13**, which
   measured it instead of guessing: removing the redundant store/reload pair
   (0.998) or unrolling two or four times (0.996, 1.000) changes nothing, while
   Rust's own emission is 0.844. The gap is Rust's rotated recurrence with a
   one-cycle doubling, not a C-side shape to copy; this backend stays level with
   GCC.
5. **Keep the whole-program gate honest**: the 14 independent C++/Rust programs
   are a per-program equality gate; do not convert the launch numbers into a
   speed claim while programs stay inside the 20,000-step budget.
6. ~~**Frame placement by access weight (opened by N2.15).**~~ **Delivered by
   N2.16:** blocks are ordered by the bytes the one-byte displacement saves per
   byte of its 128-byte window, so `monte-carlo-pi` gets its two-word array back
   and no program grows — corpus `.text` 14,247 → 14,190 (−0.40 %), six programs
   smaller, eight unchanged, none larger, and the same rule on two generated
   corpora is smaller than the size-only order in 40 of 600 programs and larger in
   none. The ordering problem is exhausted there: the far accesses that remain
   belong to frames whose window is already full, or to blocks larger than the
   window. [N2 §20](N2_NATIVE_BACKEND.md).
7. **Destination-directed lowering of the accumulator copy — partially delivered
   by N2.19; the quoted count corrected.** The figure given here when N2.15
   opened the item (`MOV r64,r64`, 912 instructions, 3,490 bytes of 14,247) is
   not what a count of the emitted stream reproduces: at the assembler on
   N2.16's tree, `mov_rr` is 483 instructions / 1,432 bytes of 14,190, next to
   `mov_ri` 613 / 3,207 and the frame traffic (`mov_load`, `mov_store`, both
   indexed forms) 775 / 3,716. The 912/3,490 figure came from a disassembler
   pass whose selection this count cannot reproduce, so it is restated rather
   than repeated. N2.19 delivered the leaf half of the item: a leaf value (a
   literal, local, field or statically proven array element) or a two-operand
   leaf operation now names its destination directly for let/set, static
   element homes, `<print>`, all-leaf call arguments and homed compares, and a
   dead top-level copy folds onto its source's home (14-program `.text`
   16,771 → 16,374 bytes; `mov_rr` at the assembler 567 → 474 instructions in
   that corpus). What remains is the general case: a value computed into `RAX`
   still gets its `MOV dst, RAX` copy, and that needs `RAX` itself as a home
   for a loop-carried value — a register-allocation decision with its own
   correctness argument and its own slice.

Limitations: one shared guest, no frequency or scheduler control, no code
alignment control, a single seed per harness, three build samples per program,
and C++/Rust references authored in this repository (independent of the HTMLK
emitter but not of its author's reading of the source — each is validated
against the Python oracle before timing). QEMU, Ring 3 and physical hardware
timing are not covered.

## N2.12 — caller-saved homes and destination-directed LEA (2026-12-14)

Status: **the fixed-function comparison re-measured on the same host after
N2.11 and N2.12**, not a language ranking. Method as in the section above:
11 kernels, 50,000 calls × 64 rounds per trial, 16 trials, seed 20261212, order
alternating forward/reversed, `taskset` on CPU 2, three independent passes; the
table below is the median of the three per-pass medians, and the before/after
claim is a *paired* same-process A/B (see
[N2 backend §16](N2_NATIVE_BACKEND.md)).

### Kernels against GCC, G++ and Rust

| Workload | direct | gcc | g++ | rustc | direct/gcc | direct/g++ | direct/rustc | N5 (pre-N2.11) direct/gcc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 11.988 | 12.023 | 12.093 | 12.003 | 0.997 | 0.991 | 0.999 | 0.998 |
| branch | 2.738 | 6.915 | 6.893 | 7.299 | **0.396** | **0.397** | **0.375** | 1.115 |
| array | 4.922 | 4.777 | 4.797 | 4.770 | 1.030 | 1.026 | 1.032 | 1.021 |
| calls | 3.793 | 3.785 | 3.752 | 3.739 | 1.002 | 1.011 | 1.014 | 1.003 |
| compound | 9.506 | 8.817 | 8.718 | 9.370 | 1.078 | 1.090 | 1.015 | 1.015 |
| phases | 3.868 | 3.863 | 3.880 | 3.907 | 1.001 | 0.997 | 0.990 | 1.002 |
| dead-stores | 3.722 | 3.733 | 3.750 | 3.760 | 0.997 | 0.993 | 0.990 | 0.999 |
| loop-constants | 3.913 | 3.854 | 3.876 | 3.860 | 1.015 | 1.009 | 1.014 | 1.005 |
| invariant-prefix | 2.961 | 2.952 | 2.983 | 2.982 | 1.003 | 0.993 | 0.993 | 1.007 |
| local-cse | 4.812 | 4.836 | 4.808 | 4.125 | 0.995 | 1.001 | 1.167 | 1.005 |
| constant-branch | 3.753 | 3.756 | 3.790 | 3.773 | 0.999 | 0.990 | 0.995 | 1.004 |

Reading it honestly:

- **`branch` is 2.5× faster than GCC** because the emitted loop has no
  data-dependent jump at all (one `Jcc` for the back edge, against GCC's three
  conditional branches). It is faster than G++ and Rust by the same margin.
- **`compound` is the largest remaining loss (7.5–8 % against GCC/G++).** It is
  the same two-arm kernel under a compound condition, which N2.11's select
  deliberately refuses, so it still pays five conditional branches. It is also
  the row whose *size* changed by 9 bytes with no attributable time change.
- **`array` is 1.8–3 % behind** while emitting 31 instructions against 16: it
  carries two 4-instruction `XOR`-with-shift element updates and still spills
  its one parameter. N2.12's address forms took its loop body from 13
  instructions to 9 and measured 0.981–0.982 paired; the gap to GCC is unchanged
  within this host's noise.
- **Eight of eleven are within 1.6 % of GCC** (`mix`, `calls`, `phases`,
  `dead-stores`, `loop-constants`, `invariant-prefix`, `local-cse`,
  `constant-branch`), which is this host's noise floor for kernel rows; `mix`
  remains the control row at the arithmetic floor for all four backends.

### What the change itself was worth

Paired A/B over the same 11 kernels, 15 ABBA blocks of 50,000 calls per arm in
one process, every block's checksum checked against the Python oracle. Because
this host's run-to-run noise is a few percent, the run also measured two arms
that emit **identical bytes**: they differ by 0.99× and 1.04×, which is the band
an effect has to clear.

| Workload | before (ms) | after (ms) | ratio | function bytes | attributable? |
| --- | ---: | ---: | ---: | ---: | --- |
| branch | 3.013 | 2.689 | **0.893** | 82 → 64 | yes, all from LEA |
| array | 4.654 | 4.564 | **0.981** | 134 → 111 | at the edge; LEA only |
| mix | 11.881 | 11.605 | 0.977 | 113 → 96 | no (inside the band) |
| compound | 8.776 | 8.562 | 0.976 | 106 → 97 | no (inside the band) |
| loop-constants | 3.634 | 3.582 | 0.986 | 95 → 84 | no |
| dead-stores | 3.584 | 3.590 | 1.002 | 65 → 50 | no |
| invariant-prefix | 2.696 | 2.712 | 1.006 | 90 → 73 | no |
| local-cse | 4.659 | 4.683 | 1.005 | 79 → 74 | no |
| phases | 3.515 | 3.543 | 1.008 | 339 → 289 | no |
| constant-branch | 3.682 | 3.706 | 1.007 | 48 → 37 | no |
| calls | 3.604 | 3.588 | 0.996 | 116 → 116 | control row |

So the honest summary of N2.11 + N2.12 on these kernels: **one control-flow
change worth −59 % on `branch`, and a size reduction of 9–50 bytes per function
that is not a speed change on the rest.** The whole corpus
(`examples/algorithms/`, 14 programs) went from 17,263 to 17,195 bytes of
`.text` (−0.4 %), and its launch/`child_cpu` numbers stay a packaging
comparison: the direct artifact is a 0.8–2.3 KB static ELF, so it starts in
0.29–0.34 ms against 0.66–1.74 ms for the ~16 KB GCC binaries and 0.86–1.95 ms
for the 4.5 MB static Rust ones on this session — **launch, not computation**,
and dominated by the loader either way.

Reproduce:

```sh
taskset -c 2 python3 -m scripts.benchmark_compute --calls 50000 --trials 16 \
    --workload branch --out /tmp/htmlk-n212-branch.json
taskset -c 2 python3 scripts/benchmark_native.py --builds 3 --runs 40 --out /tmp/htmlk-n212-programs.json
python3 scripts/bench_disasm.py --out /tmp/htmlk-n212-disasm.json
python3 scripts/test_native_fuzz.py --cases 1200 --seed 20261214
```

Same limitations as above, plus: the paired A/B builds the two arms from the two
revisions of `compiler/native_x86.py` and packages the emitted bytes into one
object, so it measures the emitted code, not the compiler; the absolute times
above move by up to ±6 % between sessions on this shared guest even though the
within-session ratios reproduce to ±1 %.

## N2.13 — a branchless compound condition and shift-and-xor into the destination (2026-12-14)

Status: **the fixed-function comparison re-measured on the same host after
N2.13**, not a language ranking. Method as in the sections above: 11 kernels,
50,000 calls × 64 rounds per trial, 16 trials, seed 20261212, order alternating
forward/reversed, `taskset` on CPU 2, three independent passes; the table below
is the median of the three per-pass medians, and the before/after claim is a
*paired* same-process A/B over the two revisions of
`compiler/native_x86.py` (see [N2 backend §17](N2_NATIVE_BACKEND.md)).

What changed, in one line each:

* a compound `and`/`or`/`not` condition now becomes 0/1 bytes (`SETcc` per
  comparison, byte `AND`/`OR` to fold, one `TEST`, one `CMOV`) instead of one
  data-dependent jump per comparison;
* `X ^ (Y >> k)` is emitted into the destination register (`MOV`/`SHR`/`XOR`)
  instead of through RAX plus a copy.

### Kernels against GCC, G++ and Rust

| Workload | direct | gcc | g++ | rustc | direct/gcc | direct/g++ | direct/rustc | N2.12 direct/gcc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 12.287 | 12.158 | 12.264 | 12.351 | 1.011 | 1.002 | 0.995 | 0.997 |
| branch | 2.804 | 7.007 | 7.044 | 7.346 | 0.400 | 0.398 | 0.382 | 0.396 |
| array | 4.680 | 4.644 | 4.633 | 4.651 | 1.008 | 1.010 | 1.006 | 1.030 |
| calls | 3.849 | 3.817 | 3.813 | 3.863 | 1.008 | 1.010 | 0.996 | 1.002 |
| compound | 6.946 | 8.801 | 8.851 | 9.321 | **0.789** | **0.785** | **0.745** | 1.078 |
| phases | 3.813 | 3.777 | 3.780 | 3.799 | 1.009 | 1.009 | 1.003 | 1.001 |
| dead-stores | 3.834 | 3.819 | 3.818 | 3.837 | 1.004 | 1.004 | 0.999 | 0.997 |
| loop-constants | 3.736 | 3.702 | 3.693 | 3.719 | 1.009 | 1.012 | 1.005 | 1.015 |
| invariant-prefix | 2.773 | 2.768 | 2.791 | 2.814 | 1.002 | 0.994 | 0.986 | 1.003 |
| local-cse | 4.744 | 4.774 | 4.735 | 4.023 | 0.994 | 1.002 | 1.179 | 0.995 |
| constant-branch | 3.781 | 3.775 | 3.776 | 3.778 | 1.001 | 1.001 | 1.001 | 0.999 |

Reading it honestly:

- **`compound` was the last double-digit gap and is now the second-fastest
  row.** 7.8 % behind GCC became 21 % ahead of it and 25 % ahead of Rust, because
  the emitted loop has no data-dependent jump at all: one `TEST`/`SETcc` per
  comparison, byte `AND`/`OR`, and a single `CMOV`, against GCC's three
  conditional branches. It is the only kernel that now carries *more*
  instructions than before (19 → 22) and is still 29 % faster.
- **`array` closed from 3 % to 0.8 % behind GCC.** Both `XOR`-with-shift element
  updates now shift in the element's own register instead of copying through RAX
  (31 → 29 instructions, 111 → 105 bytes). The remaining 0.8 % is within this
  host's noise for kernel rows, so it is not claimed as a further step.
- **Ten of eleven are within 1.2 % of GCC**, and the remaining spread sits on
  rows whose emitted bytes did not change at all — which is what makes it the
  noise floor rather than a regression.
- **`local-cse` is 1.179× Rust and 0.994× GCC**: our loop and GCC's are equally
  fast; the Rust gap is Rust's own rotated recurrence (measured, see §17.4 of the
  backend doc), not something this backend can copy without choosing a different
  arithmetic decomposition for one kernel.

### What the change itself was worth

Paired A/B over the same 11 kernels, 15 ABBA blocks of 50,000 calls per arm in
one process, every block's checksum checked against the Python oracle, both arms
from the two revisions of `compiler/native_x86.py`. Seven of the eleven rows emit
**identical bytes** in both arms, so they measure the noise floor directly:
0.995–1.022 with the arms interleaved.

| Workload | before (ms) | after (ms) | ratio | function bytes | instructions | Jcc | attributable? |
| --- | ---: | ---: | ---: | --- | --- | --- | --- |
| compound | 9.300 | 6.567 | **0.706** | 97 → 96 | 19 → 22 | 5 → 1 | yes, all of it |
| array | 4.770 | 4.714 | **0.988** | 111 → 105 | 31 → 29 | 1 → 1 | at the edge |
| dead-stores | 3.662 | 3.655 | 0.998 | 50 → 47 | 13 → 12 | 1 → 1 | no (inside the band) |
| branch | 2.634 | 2.640 | 1.003 | 64 → 61 | 15 → 14 | 1 → 1 | no (size only) |
| mix | 11.705 | 11.779 | 1.006 | 96 → 96 | 22 → 22 | 1 → 1 | noise control |
| calls | 3.722 | 3.703 | 0.995 | 116 → 116 | 34 → 34 | 1 → 1 | noise control |
| phases | 3.661 | 3.712 | 1.014 | 289 → 289 | 73 → 73 | 8 → 8 | noise control |
| loop-constants | 3.664 | 3.665 | 1.000 | 84 → 84 | 22 → 22 | 1 → 1 | noise control |
| invariant-prefix | 2.765 | 2.756 | 0.997 | 73 → 73 | 21 → 21 | 1 → 1 | noise control |
| local-cse | 4.590 | 4.690 | 1.022 | 74 → 74 | 21 → 21 | 1 → 1 | noise control |
| constant-branch | 3.766 | 3.762 | 0.999 | 37 → 37 | 10 → 10 | 1 → 1 | noise control |

The whole corpus (`examples/algorithms/`, 14 programs) is unchanged at 17,195
bytes of `.text`: none of those programs carries the two shapes this slice
targets, so the launch and size numbers are exactly as N2.12 left them.

Reproduce:

```sh
taskset -c 2 python3 scripts/benchmark_compute.py --calls 50000 --trials 16 \
    --workload compound --out /tmp/htmlk-n213-compound.json
taskset -c 2 python3 scripts/benchmark_compute.py --calls 50000 --trials 16 \
    --workload array --out /tmp/htmlk-n213-array.json
python3 scripts/bench_disasm.py --out /tmp/htmlk-n213-disasm.json
python3 scripts/test_native_fuzz.py --cases 800 --seed 20261214
python3 -m unittest discover -s tests -p 'test_native*.py'
```

Same limitations as above, plus: the paired A/B builds both arms from the two
revisions of `compiler/native_x86.py` and packages the emitted bytes into one
object, so it measures the emitted code, not the compiler; the absolute times
above move by up to ±6 % between sessions on this shared guest even though the
within-session ratios reproduce to within a percent; and `local-cse`'s Rust gap
is a property of one folded kernel, not of either language.

## N2.14 — shorter encodings: −12.5 % corpus `.text`, unchanged time (2026-12-15)

Status: **a code-size slice with a re-measured, unchanged time comparison on one
shared host**. It is not a speed claim, and the fixed kernels are deliberately
re-reported here so that "no change" is visible rather than implied.

After N2.13 the eleven fixed kernels had no measurable time headroom left (ten
within 1.2 % of `gcc -O2`, two of them faster than GCC, and the last gap
explained in the previous section as Rust's own loop rotation), so this slice
targets the number [PERFORMANCE.md](PERFORMANCE.md) keeps separate for a reason:
**the size of the emitted image**. Three encodings changed, all inside
`compiler/native_x86.py` and all behind the existing Linux-only gate — a
non-negative immediate below 2³² moves through the zero-extending `MOV r32,
imm32` form, `CMP`/`ADD` take group 1's sign-extended imm8 form when it is exact,
and every reachable `JMP`/`Jcc` is relaxed from rel32 to rel8 after the whole
body exists. Design, refusals and per-instruction evidence:
[N2 backend §18](N2_NATIVE_BACKEND.md).

### Corpus `.text`, all four backends on the same host and session

`objcopy`-measured `.text` of the fourteen fixed programs, before (`fca8054`) and
after, with the compiler columns built from the repository's own independent
C++20 and Rust fixtures:

| Program | direct before | direct after | change | gcc -O2 | g++ -O2 |
| --- | ---: | ---: | ---: | ---: | ---: |
| fibonacci | 586 | 490 | −16.4 % | 842 | 409 |
| rule30 | 1,759 | 1,574 | −10.5 % | 1,737 | 1,001 |
| xoshiro256 | 2,434 | 2,263 | −7.0 % | 2,506 | 1,033 |
| monte-carlo-pi | 1,325 | 1,215 | −8.3 % | 1,195 | 537 |
| crc32 | 461 | 395 | −14.3 % | 664 | 393 |
| sort-search | 1,062 | 905 | −14.8 % | 883 | 617 |
| bitset-sieve | 794 | 666 | −16.1 % | 819 | 553 |
| rle-roundtrip | 1,138 | 957 | −15.9 % | 1,011 | 761 |
| tiny-cpu | 1,827 | 1,533 | −16.1 % | 1,267 | 857 |
| graph-bfs | 966 | 818 | −15.3 % | 947 | 617 |
| min-heap | 1,178 | 1,021 | −13.3 % | 819 | 633 |
| hash-table | 1,300 | 1,125 | −13.5 % | 1,075 | 809 |
| ring-buffer | 891 | 755 | −15.3 % | 883 | 665 |
| memory-pool | 1,474 | 1,333 | −9.6 % | 1,331 | 1,033 |
| **total** | **17,195** | **15,050** | **−12.5 %** | **15,979** | **9,918** |

Reading it honestly:

- **Every program is smaller**, by 7.0 % to 16.4 %, and none grows. The five
  programs that gain most (`fibonacci`, `bitset-sieve`, `tiny-cpu`,
  `rle-roundtrip`, `graph-bfs`) are the ones with the most small constants and
  the most branches per byte of code.
- **Whole-corpus `.text` is now below `gcc -O2`**: 15,050 against 15,979
  (0.94×), where N2.13 left it at 1.08×. G++ is still smaller (9,918, 0.66× of
  the direct figure) and nothing here chases it: its advantage is
  address-form and register-choice work with a real allocator, which is a
  different problem from field width.
- **Whole-file artifacts** follow the text: 22,857 → 20,705 bytes (−9.4 %) across
  the corpus. Rust's ~4.5 MB binaries are dominated by its static runtime and are
  not comparable.
- **Launch and `child_cpu` are not claimed.** These are 1 KB static ELFs and
  sub-millisecond processes; on this shared guest the launch median came out
  bimodal this session (0.28–0.33 ms or 1.3–1.4 ms for the same binary depending
  on the scheduler gap), so the 14 launch rows carry no information about this
  change and are omitted rather than quoted as a result.

### Fixed kernels: the same code in shorter fields

Median wall clock of the timed call loop (ms; 50,000 calls × 64 rounds, 16
trials, order alternating forward/reversed, `taskset` on CPU 2, median of three
independent passes), the exact emitted function bytes, and the ratios:

| Workload | before (ms) | after (ms) | function bytes | direct/gcc before | direct/gcc after |
| --- | ---: | ---: | ---: | ---: | ---: |
| mix | 11.339 | 11.370 | 96 → 92 | 0.999 | 0.999 |
| branch | 2.626 | 2.651 | 61 → 57 | 0.397 | 0.398 |
| array | 4.442 | 4.453 | 105 → 98 | 1.004 | 1.009 |
| calls | 3.552 | 3.531 | 116 → 109 | 1.001 | 1.005 |
| compound | 6.310 | 6.282 | 96 → 92 | 0.784 | 0.785 |
| phases | 3.593 | 3.528 | 289 → 257 | 1.005 | 1.003 |
| dead-stores | 3.535 | 3.556 | 47 → 41 | 1.002 | 1.004 |
| loop-constants | 3.557 | 3.546 | 84 → 75 | 0.996 | 1.000 |
| invariant-prefix | 2.668 | 2.666 | 73 → 66 | 0.996 | 1.001 |
| local-cse | 4.385 | 4.413 | 74 → 67 | 0.998 | 1.009 |
| constant-branch | 3.516 | 3.520 | 37 → 33 | 1.003 | 0.999 |

Every row is the same instructions with shorter immediate and branch fields: the
instruction count and the branch count of all eleven functions are unchanged,
1,078 → 987 function bytes (−8.4 %), and every timing row moved by less than
1.2 % with every ratio by at most 0.011 — inside this host's band. **No speed
change is claimed in either direction**, and none of the eleven rows was
expected to move: none of these encodings removes work.

### Correctness evidence for the slice

The eleven kernels are validated against their independent Python oracle on every
trial (16 × 4 × 3), the corpus runner re-validates all fourteen programs against
their oracle on every build, warm-up and timed launch (56 program/backend pairs),
all 427 branches in the fixed fixtures are decoded from the emitted bytes and
their targets must be bound labels, the new 23-case test file pins both forms and
both range edges (and the flags-off bytes), the two-generation differential fuzz
compared 1,746 generated programs against the unchanged C backend over two seeds
with no mismatch, and the 427-test native suite passes. Reproduce:

```sh
taskset -c 2 python3 scripts/benchmark_compute.py --calls 50000 --trials 16 \
    --workload branch --out /tmp/htmlk-n214-branch.json
taskset -c 2 python3 scripts/benchmark_native.py --builds 3 --runs 20 --out /tmp/htmlk-n214-programs.json
python3 scripts/bench_disasm.py --out /tmp/htmlk-n214-disasm.json
python3 scripts/test_native_fuzz.py --cases 1200 --seed 20261214
python3 -m unittest discover -s tests -p 'test_native*.py'
```

Same limitations as the sections above: one shared guest with no frequency or
code-placement control, one fixed function per kernel row, C++/Rust references
authored in this repository, and no transfer of anything here to a general
program-size or language ranking. The bytes are exact; the timing is the same
within the band this host allows.

## N2.15 — frame layout by size class: −5.3 % corpus `.text`, unchanged time (2026-12-17)

Status: **a code-size slice with a re-measured, unchanged time comparison on one
shared host**, not a speed claim. It is the item N2.14's byte budget pointed at:
after the encodings were compacted, the largest remaining class in the emitted
image was the four-byte displacement, not an instruction.

What changed, in one sentence: `_make_frame` now assigns frame displacements
**smallest block nearest `rbp`** instead of in source order, so scalars, loop
counters and small arrays take the one-byte displacement form and only the large
array blocks keep `disp32`. The blocks, their sizes, the zeroing, the struct
scratch blocks and the total frame size are unchanged, and the pass sits behind
the same Linux-only gate as every other N2 optimization — Ring3 and kernel
images are byte-identical (§19.3 of the backend doc). Design, refusals and the
full evidence ledger: [N2 backend §19](N2_NATIVE_BACKEND.md).

### Corpus `.text`, same host and session

`objcopy`-measured `.text` of the fourteen fixed programs, before (`a3c8978`) and
after, with the compiler columns of the same session:

| Program | direct before | direct after | change | gcc -O2 | g++ -O2 |
| --- | ---: | ---: | ---: | ---: | ---: |
| fibonacci | 490 | 490 | 0.0 % | 842 | 409 |
| rule30 | 1,574 | 1,451 | −7.8 % | 1,737 | 1,001 |
| xoshiro256 | 2,263 | 2,113 | −6.6 % | 2,506 | 1,033 |
| monte-carlo-pi | 1,215 | 1,218 | +0.2 % | 1,195 | 537 |
| crc32 | 395 | 395 | 0.0 % | 664 | 393 |
| sort-search | 905 | 887 | −2.0 % | 883 | 617 |
| bitset-sieve | 666 | 666 | 0.0 % | 819 | 553 |
| rle-roundtrip | 957 | 924 | −3.4 % | 1,011 | 761 |
| tiny-cpu | 1,533 | 1,368 | −10.8 % | 1,267 | 857 |
| graph-bfs | 818 | 797 | −2.6 % | 947 | 617 |
| min-heap | 1,021 | 923 | −9.6 % | 819 | 633 |
| hash-table | 1,125 | 1,053 | −6.4 % | 1,075 | 809 |
| ring-buffer | 755 | 734 | −2.8 % | 883 | 665 |
| memory-pool | 1,333 | 1,228 | −7.9 % | 1,331 | 1,033 |
| **total** | **15,050** | **14,247** | **−5.3 %** | **15,979** | **9,918** |

Reading it honestly:

- **Ten of fourteen programs shrink, three do not move, one grows by three
  bytes.** The programs that gain most (`tiny-cpu`, `min-heap`, `memory-pool`,
  `rule30`) are the ones whose frames hold a large array declared before the
  scalars; the three that do not move (`fibonacci`, `crc32`, `bitset-sieve`) have
  frames of 80 bytes or less, so every block is inside the short window in either
  order and their bytes are identical.
- **The one growth is `monte-carlo-pi`, +3 bytes (+0.2 %).** Its frame holds a
  two-word array that used to sit near `rbp`; sorting by size puts it below
  sixteen one-word blocks, so its twelve indexed accesses pay four more bytes
  each. The scalar accesses that gain outweigh them by three bytes only. This is
  the honest limit of a size-only rule and is written up as the next item above
  (placement by access weight) rather than hidden.
- **Whole-corpus `.text` is now 0.89× `gcc -O2`'s** (14,247 against 15,979,
  where N2.14 left it at 0.94×). G++ is unchanged at 9,918 (0.70× of the direct
  figure) and nothing here chases it.
- **Whole-file artifacts** follow the text: 20,705 → 19,905 bytes (−3.9 %).

### Where the bytes came from

One entry per memory operand in the fourteen emitted programs, by displacement
class:

| memory operands | before | after | change |
| --- | ---: | ---: | ---: |
| plain (no index), `disp32` | 404 / 2,807 B | 142 / 961 B | **−1,846 B** |
| plain (no index), `disp8` | 347 / 1,369 B | 609 / 2,426 B | +1,057 B |
| indexed (SIB), `disp32` | 78 / 546 B | 90 / 620 B | +74 B |
| indexed (SIB), `disp8` | 48 / 235 B | 36 / 175 B | −60 B |

262 of the 404 far scalar accesses moved into the one-byte form. The indexed
column moves the other way for twelve accesses, which is the `monte-carlo-pi`
row above; no indexed access changes its index register, its scale, its bound
check or its fault path.

### Fixed kernels: identical code, identical time

None of the eleven fixed kernels holds a block that source order had pushed past
−128, so their function bytes are **unchanged to the byte** (987 total across
the eleven rows, the exact N2.14 figures), and their instruction, memory-operand
and branch counts are identical. Four of them were re-measured anyway on this
host in one session (50,000 calls × 64 rounds per trial, 16 trials, ABBA backend
order, `taskset` on CPU 2):

| Workload | direct (ms) | gcc -O2 (ms) | direct/gcc | N2.13/N2.14 direct/gcc |
| --- | ---: | ---: | ---: | ---: |
| mix | 11.388 | 11.402 | 0.999 | 0.999 |
| array | 4.434 | 4.407 | 1.006 | 1.004–1.009 |
| calls | 3.503 | 3.499 | 1.001 | 1.001–1.005 |
| compound | 6.256 | 7.973 | 0.785 | 0.784–0.785 |

**No speed change is claimed in either direction**, and none is expected: the same
instructions execute with a shorter displacement field.

### Correctness evidence for the slice

441 native tests (427 before, 14 new) pass; the new file pins the displacement of
each named binding in both layouts, the emitted `disp8` and `disp32` bytes for
the same source, the byte-identity of a one-word-only frame, determinism, and
three executions that must agree between the two layouts including a bounds
fault; re-running those byte cases against a build pinned to source order makes
them fail, so they measure the change. The differential fuzz compared 857
generated programs against the unchanged C backend with no mismatch (1,200
requested, 343 refused by the checker, 37 agreed runtime faults),
`scripts/test_native_linux.py` matches the C backend on every Linux example
including both fault arms, and all 51 compilable Ring3/kernel example images are
byte-identical to the previous revision. Reproduce:

```sh
taskset -c 2 python3 scripts/benchmark_native.py --builds 3 --runs 20 --out /tmp/htmlk-n215-programs.json
taskset -c 2 python3 scripts/benchmark_compute.py --calls 50000 --trials 16 \
    --workload array --out /tmp/htmlk-n215-array.json
python3 scripts/bench_disasm.py --out /tmp/htmlk-n215-disasm.json
python3 scripts/test_native_fuzz.py --cases 1200 --seed 20261214
python3 -m unittest discover -s tests -p 'test_native*.py'
```

Same limitations as the sections above: one shared guest with no frequency,
scheduler or code-placement control, a single seed per harness, C++/Rust
references authored in this repository, and no transfer of these sizes to a
general program-size or language ranking. The displacements are exact; the
timing is the same within the band this host allows.

## N2.16 — frame blocks by weighted access density: −0.4 % corpus `.text`, no program worse (2026-12-17)

Status: **a code-size slice measured on one host, with no timing claim in either
direction**. It closes the two items N2.15 named: the `monte-carlo-pi` regression
that a size-only rule caused, and the "placement by access weight" entry this page
listed as the next round.

What changed, in one sentence: `_make_frame` now assigns frame displacements by
**the bytes the one-byte displacement saves per byte of the 128-byte window it
reaches** — an access-weighted order — instead of by block size alone. Blocks,
their sizes, the zeroing, the scratch and struct-return blocks and the total frame
size are unchanged, and the pass keeps the same Linux-only gate, so Ring3 and
kernel images are byte-identical (§20.3 of the backend doc). Design, the rule, the
estimate and what is left: [N2 backend §20](N2_NATIVE_BACKEND.md).

### Corpus `.text`, same host, same fixtures

`.text` from the emitted image itself, N2.15 (`a3c8978`) against this revision:

| Program | N2.15 | N2.16 | change |
| --- | ---: | ---: | ---: |
| fibonacci | 490 | 490 | 0 |
| rule30 | 1,451 | 1,451 | 0 |
| xoshiro256 | 2,113 | 2,101 | −12 |
| monte-carlo-pi | 1,218 | 1,212 | **−6** |
| crc32 | 395 | 395 | 0 |
| sort-search | 887 | 866 | −21 |
| bitset-sieve | 666 | 666 | 0 |
| rle-roundtrip | 924 | 924 | 0 |
| tiny-cpu | 1,368 | 1,368 | 0 |
| graph-bfs | 797 | 785 | −12 |
| min-heap | 923 | 923 | 0 |
| hash-table | 1,053 | 1,050 | −3 |
| ring-buffer | 734 | 734 | 0 |
| memory-pool | 1,228 | 1,225 | −3 |
| **total** | **14,247** | **14,190** | **−57 (−0.40 %)** |

Reading it honestly:

- **Six programs shrink, eight do not move, and none grows** — including
  `monte-carlo-pi`, which the size-only rule had cost three bytes and which is now
  six bytes below N2.15 and three below N2.14's 1,215.
- **The eight that do not move are the frames the window already held**, or held
  in the same way: sorting by size and sorting by access weight agree whenever a
  body's blocks are reached equally often, which the rule is built to preserve.
- **This is a correction of a heuristic, not a new kind of win.** N2.15 took
  803 bytes out of the corpus; this takes 57. Its value is that the rule no longer
  has the failure mode N2.15 documented, and that the order is decided by the
  thing the bytes actually pay for.
- Whole-corpus `.text` against `gcc -O2` moves from 0.89× to **0.888×** (14,190
  against 15,979 from the same N2.15 session; no compiler was re-run here).

### Where the bytes came from

One entry per frame address the emitter writes (the ModRM/SIB/displacement field,
which is a finer count than the whole-instruction census above):

| memory operands | N2.15 | N2.16 | change |
| --- | ---: | ---: | ---: |
| plain, `disp8` | 606 | 613 | +7 |
| plain, `disp32` | 131 | 124 | −7 |
| indexed, `disp8` | 36 | 48 | +12 |
| indexed, `disp32` | 85 | 73 | −12 |

Nineteen accesses move from the four-byte form to the one-byte form — seven plain
and twelve indexed — and at three bytes each that is 57 bytes, the whole measured
delta. Nothing else in the corpus moves.

### The generated corpora

The fixed fourteen are not a big enough sample to show an ordering rule working or
failing, so it is also measured on generated programs
(`scripts/test_native_frame_order.py`, new, needs no C compiler):

| Run | Programs executed | Faults | Mismatch between layouts | `.text` weighted | size-only | source order | Grown |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| seed 20261217, 200 cases | 200 | 44 | 0 | 128,885 | 129,107 | 139,379 | 0 |
| seed 777, 400 cases | 400 | 108 | 0 | 258,590 | 259,070 | 281,150 | 0 |

Those programs hold one to three arrays (1..40 words), up to eight scalars, dynamic
indexes and one out-of-range index in about one case in seven, so they exercise
both the order and the fault path. The weighted order is smaller than the size-only
order in 12 and 28 of them and larger in none, and both layouts print the same
bytes, report the same stderr and exit with the same status in every case.

### Fixed kernels: byte-identical, and why

All eleven fixed kernels are byte-identical to `2e9f97a` (987 function bytes in
total): their whole frame fits the 128-byte window, so every block is inside the
short displacement in any order and the rule leaves source order alone — the
`_make_frame` early-out that skips the weighing entirely. **No timing is claimed
and none was re-measured**: those rows are the same instructions, and this host has
no `gcc`/`objcopy` to run the kernel harness anyway.

### Correctness evidence for the slice

458 native tests (441 before, 17 new) pass, and the same 21 environment errors
(no `gcc` here) as `2e9f97a`; the new file pins the charge per block, the two
guards on the order, the window's capacity, the emitted short and long bytes for
the same source, determinism, an execution case in both layouts including a bounds
fault, a mock that fails if Ring3 or kernel emission weighs a block, and a corpus
test that no fixed program may grow. `scripts/test_native_frame_order.py` runs the
two generated corpora above. The Ring3 and kernel images over every example (51
compiled images, 67 refused identically) are byte-identical to `2e9f97a`, and the
C-backend differential (`scripts/test_native_fuzz.py`, `scripts/test_native_linux.py`)
is **NOT RUN here** because this container has no `gcc`; CI runs
`scripts/test_native_linux.py` and the `gcc`-dependent tests. Reproduce:

```sh
python3 scripts/test_native_frame_order.py --cases 200 --seed 20261217
python3 scripts/test_native_frame_order.py --cases 400 --seed 777
python3 -m unittest discover -s tests -p 'test_native*.py'
```

Same limitations as the sections above: one shared host, one emitter, fixtures
authored in this repository, no compiler columns re-run for this slice, and no
transfer of these sizes to a general program-size or language ranking. The
displacements and the byte counts are exact; no timing claim is made.

### What is left, and the corrected `MOV r64,r64` figure

After this slice the ordering problem is exhausted: 167 accesses (501 bytes) still
pay the four-byte form on blocks small enough to fit the window, but the window is
already full in those frames, and another 30 (90 bytes) belong to blocks larger
than 128 bytes that no order can move. The remaining size work is elsewhere.

The largest single instruction class in the corpus is the accumulator copy. The
figure this page quoted when N2.15 opened the item — "`MOV r64,r64`, 912
instructions, 3,490 bytes of 14,247" — **is not what a count of the emitted stream
reproduces**: count at the assembler on this revision and `mov_rr` is 483
instructions / 1,432 bytes of 14,190, next to `mov_ri` 613 / 3,207 and the frame
traffic (`mov_load`, `mov_store`, both indexed forms) 775 / 3,716. The
discrepancy is recorded rather than smoothed over: the 912/3,490 figure was taken
from a disassembler pass whose exact selection this measurement cannot reproduce,
so the item stays open with the count that can be reproduced. It is still a
register-allocation decision (`RAX` itself as a home for a loop-carried value),
not a peephole, and it is the next slice.

## N2.17 — block-loop counter homes, rotated unbounded `<while>` and byte RMW (PR #325, 2026-12-22)

Status: **a Linux-only N2 slice with two measured whole-program workloads, taken
from the PR body**. Design, rule and verification list:
[N2 backend §21](N2_NATIVE_BACKEND.md). Everything is inside the
`_optimize_operands` gate, so Ring3 (28 images) and kernel (23 objects) artifacts
are byte-identical to `6aa8c67`.

What changed, in one sentence: block-local count-up `<while>` counters get a
scalar register home (and `RBX` joins the non-call-free pool), a register-home
comparison with an imm32 right operand emits `CMP reg, imm32` directly, magic
reciprocal constants are pooled inside loops, homed-index bytes loads/stores drop
the `RAX` copy, the proved-safe `text[i] = text[i] - imm` shape becomes
`SUB byte [addr], imm8`, unbounded `<while>` loops are rotated to one entry guard
plus a bottom branch, and the magic-remainder dividend is parked in a scratch
register.

### Measured (PR body: `taskset -c 2`, 21 trials × 3 passes, median, GCC 11.2.1 `-std=c11 -O2 -static`)

| Case | Before (`6aa8c67`) | After | Delta | HTMLK-C | Before ratio | After ratio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `bytes-upper-loop` | 8.401 ms | 5.138 ms | **−38.8%** (0.612×) | 4.653 ms | 1.806× | **1.104×** |
| `quicksort-input` (50k) | 7.338 ms | 6.843 ms | **−6.7%** (0.933×) | 5.633 ms | 1.303× | **1.215×** |

Outputs were verified byte-identical against before and the HTMLK-C binary
(`bytes-upper-loop` sha256 `72cba03e…`; `quicksort-input` 444,435 B sha256
`1d3cee5b…`). These are the two workloads the PR measured; the fixed-kernel
table was not re-timed for this slice, and no other target is claimed.

### Correctness evidence for the slice

506 native tests, `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS,
`scripts/test_native_fuzz.py` 1200 cases (857 compared, all matched the C
backend, seed 20261214), `unittest discover -s scripts -p 'test_*.py'` 79 tests
OK, and Ring3/kernel artifacts 0-byte diff against `6aa8c67`. New focused tests
in `tests/test_native_perf_n2.py` cover break/continue and side-effect test order
in rotated loops, nested loops and boolean conditions, block-local counter
scoping/reuse/negative shapes, byte RMW encoding plus bounds exit 66, direct
compare, pooled magic constants and edge values (0, 1, 26, 2^32, 2^63, 2^64−1).
Two existing encoding/selection tests were updated for the intended behaviour
changes: the scalar pool now has five homes (with `RBX`) and the frame-weight
emission test derives its index register from the frame instead of hardcoding
`R10`.

What is left, unchanged from N2.16: the accumulator copy (`mov_rr` 483
instructions / 1,432 bytes of 14,190) is still a register-allocation decision
(`RAX` as a home for a loop-carried value), not a peephole, and it is the next
slice.

## N2.18 — a leaf `<let>` loads straight into its home (2026-12-24)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels**. Rule and verification:
[N2 backend §22](N2_NATIVE_BACKEND.md). Everything is inside the
`_optimize_operands` gate, so Ring3 and kernel artifacts stay byte-identical.

| Kernel | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| `phases` | 73 / 257 | 66 / 236 | −7 / −21 |
| `loop-constants` | 22 / 75 | 21 / 72 | −1 / −3 |
| `invariant-prefix` | 21 / 66 | 20 / 63 | −1 / −3 |
| other 8 kernels | unchanged | unchanged | 0 |
| **total** | **288 / 987** | **279 / 960** | **−9 / −27 (−2.7 %)** |

The rule: a scalar `<let>` whose value is a leaf (a scalar local or a
statically proven array element) is loaded once straight into its register home,
so the `MOV dst, RAX` copy and the `MOV RAX, src` reload both go away. No
timing claim — on this host the change is inside the ±1 % noise. What is left is
unchanged: the general accumulator copy (`RAX` as a home for a loop-carried
value) is still a register-allocation decision and the next slice.

## N2.19 — leaf values go straight to their destination and dead copies fold (2026-12-25)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §23](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Kernel | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| `phases` | 66 / 236 | 59 / 215 | −7 / −21 |
| `array` | 29 / 98 | 27 / 92 | −2 / −6 |
| `dead-stores` | 12 / 41 | 11 / 36 | −1 / −5 |
| other 8 kernels | unchanged | unchanged | 0 |
| **total** | **271 / 960** | **261 / 928** | **−10 / −32 (−3.7 % / −3.3 %)** |

A leaf value is loaded straight into its destination (let/set home, static
element home, `RDI` for `<print>`, argument registers for an all-leaf call) and
a two-operand 64-bit leaf operation computes directly into its home, as does a
homed compare against a leaf. A top-level `<let name="b" value="a"/>` whose
source dies at that statement shares `a`'s home and emits nothing. The 14
algorithm programs' `.text` over `examples/algorithms/` shrinks from 16,771 to
16,374 bytes and from 4,482 to 4,332 objdump instructions (−150 / −397 B,
−3.35 % / −2.37 %), every program smaller and none larger; at the assembler
`mov_rr` falls from 567 to 474 instructions in that corpus. No timing claim.
The remaining accumulator copy (a value still computed into `RAX`, and `RAX`
as a home for a loop-carried value) is unchanged.

## N2.20 — a 64-bit slot leaf compares against an immediate in place (2026-12-25)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §24](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Kernel | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 261 / 928 | 261 / 928 | 0 |
| **total** | **261 / 928** | **261 / 928** | **0** |

A 64-bit left operand that is a leaf kept in its stack slot (a scalar local, a
struct field or a statically proven array element) is compared against a signed
imm32 literal with one `CMP qword [rbp+disp], imm32` instead of a load into
`RAX` and `CMP RAX, imm32`. The 14 algorithm programs' `.text` over
`examples/algorithms/` shrinks from 16,374 to 16,261 bytes and from 4,332 to
4,295 objdump instructions (−113 B, −0.69 %); seven programs shrink (`tiny-cpu`
−61 B, `hash-table` −22 B, `memory-pool` −21 B, `ring-buffer` −3 B, `rule30`,
`sort-search`, `min-heap` −2 B each) and none grows. No timing claim. The
remaining accumulator copy (a value still computed into `RAX`, and `RAX` as a
home for a loop-carried value) is unchanged.

## N2.21 — a zero literal loads into RAX with the three-byte XOR idiom (2026-12-25)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §25](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Kernel | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 261 / 928 | 261 / 928 | 0 |
| **total** | **261 / 928** | **261 / 928** | **0** |

A literal zero loaded into RAX (the `LiteralIR` branch and the folded-constant
branch of `_emit_expr`, and the zero fill before `REP STOSQ` in array and
struct declarations) is `XOR RAX, RAX` (3 bytes) instead of `MOV EAX, 0`
(5 bytes). The 14 algorithm programs' `.text` over `examples/algorithms/`
shrinks from 16,261 to 16,059 bytes (−202 B, −1.24 %) with the same 4,295
instructions; every program shrinks and none grows. No timing claim. The
remaining accumulator copy (a value still computed into `RAX`, and `RAX` as a
home for a loop-carried value) is unchanged.

## N2.22 — a self xorshift `v = v ^ (v >> k)` is folded in v's own home (2026-12-25)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §26](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Kernel | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 261 / 928 | 260 / 924 | −1 / −4 |
| **total** | **261 / 928** | **260 / 924** | **−1 / −4** |

`<set name="v" value="v ^ (v >> k)"/>` with a literal `k` in `1..63` is planned
by `_emit_scalar_update` as `MOV RCX, home` / `SHR RCX, k` / `XOR home, RCX`
instead of the accumulator round trip. `mix` 22 → 21 instructions, 92 → 89
bytes; `invariant-prefix` 63 → 62 bytes; the other nine kernels unchanged. The
14 algorithm programs' `.text` is unchanged at 4,295 instructions / 16,059
bytes. No timing claim. The general accumulator copy (a value computed into
`RAX`, and `RAX` as a home for a loop-carried value) is unchanged.

## N2.23 — a slot leaf operand is named by the instruction (memory operand) (2026-12-25)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §27](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 260 / 924 | 258 / 918 | −2 / −6 |
| 14 algorithm programs | 4,419 / 16,059 | 4,371 / 15,908 | −48 / −151 (−0.94 %) |

When one side of a 64-bit ALU, multiply or compare is a slot leaf, the
instruction names the slot (`add rax, [rbp-8]`, `imul rax, [rbp-8]`,
`cmp r12, [rbp-8]`) instead of loading RCX first. `xoshiro256` −36 B,
`monte-carlo-pi` −24 B, `rule30` and `sort-search` −21 B each; no program
grows. No timing claim.

## N2.24 — a literal slot write is one immediate store (2026-12-26)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §28](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 266 / 918 | 266 / 918 | 0 / 0 |
| 14 algorithm programs | 4,247 / 15,908 | 4,112 / 15,751 | −135 / −157 (−0.99 %) |

A literal stored into a frame slot (`<let>`/`<set>` of a literal, a static
array element literal store) is `MOV qword [rbp+disp], imm32` instead of
`MOV eax, imm` + `MOV [slot], rax`. Zero literals keep the shorter `XOR`
idiom, and a literal the next statement reads keeps the forwarding copy.
`memory-pool` −25 B, `hash-table` −22 B, `sort-search` −21 B, `tiny-cpu` −16 B,
`graph-bfs` and `ring-buffer` −14 B each; no program grows. No timing claim.

## N2.25 — zero a register with the 32-bit XOR idiom (2026-12-26)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §29](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 266 / 918 | 266 / 918 | 0 / 0 |
| 14 algorithm programs | 15,751 | 15,610 | −141 (−0.90 %) |

A register initialised to zero is `XOR r32, r32` (2 B, 3 B with REX) instead
of `MOV r32, 0` (5 or 6 B): loop-counter homes, the zero and overshift forms,
the dynamic overshift zero block, `x % -1`, and the unsigned dividend high
half. Registers at R12 and above keep the 64-bit XOR. `bitset-sieve` and
`rule30` −21 B, `graph-bfs` and `sort-search` −15 B, `memory-pool`,
`min-heap`, `monte-carlo-pi`, `rle-roundtrip` and `xoshiro256` −9 B each,
`fibonacci`, `ring-buffer` and `tiny-cpu` −6 B, `crc32` and `hash-table` −3 B;
no program grows. No timing claim.

## N2.76 — share loop-counter registers with disjoint nested `<let>`s (#553, 2027-01-02)

Status: **a Linux-only speedup on the `tiny-cpu` interpreter workload that
also shrinks `tiny-cpu` by 14 B of `.text` and the Linux corpus by 38 B.**
Ring3 and kernel images are byte-identical (164/164 `user`/`kernel` example
hashes). Rule and full evidence:
[N2 backend §83](N2_NATIVE_BACKEND.md#83-n276--share-loop-counter-registers-with-disjoint-nested-lets-2027-01-02).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build, 5
warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime`), stdout sha256 identical to the oracle before timing
(`tiny-cpu` → `9e7de317e61c…`, `sieve` → `c3fc390500d8…`, `fizzbuzz` →
`95195a65da8d…`, `bytes-upper-loop` → `72cba03e8ecd…`, `wordcount` →
`ea05fa9a3f08…`, `compute` → `3746beb60a15…`, identical for both builds,
rc=0). Ratio = candidate / base median; paired median = median of per-pair
candidate/base ratios; base = `origin/main` `3d9b6155`.

| workload | base median (IQR) ms | N2.76 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `tiny-cpu` (limit = 5,000,000; 20,000,016 interpreter steps) | 56.175 (55.221–57.397) | **51.702** (50.707–52.938) | **0.9204** | 0.9197 |
| `sieve` (n = 100,000,000) | 221.064 (217.520–225.404) | 220.980 (216.573–226.288) | 0.9996 | 0.9987 |
| `fizzbuzz` (1,000,000 lines) | 5.538 (5.481–5.627) | 5.533 (5.444–5.624) | 0.9991 | 0.9987 |
| `bytes-upper-loop` (64 KiB × 64) | 3.670 (3.587–3.827) | 3.701 (3.600–3.775) | 1.0084 | 0.9950 |
| `wordcount` (22 MiB stdin) | 13.159 (12.838–13.393) | 13.189 (12.873–13.459) | 1.0023 | 0.9981 |
| `compute` control (20M xorshift) | 18.512 (18.336–18.735) | 18.510 (18.322–18.728) | 0.9999 | 0.9991 |

- **`tiny-cpu` is 1.09× faster (−8.0 %, 4.47 ms less CPU time; ratio 0.9204,
  paired 0.9197).** A second 101-pair session reproduced it: 56.176 → 51.254
  ms, ratio 0.9124, paired 0.9120.
- A base-vs-base self control (51 pairs, `tiny-cpu`) measured ratio 1.0148,
  paired 1.0081.
- The `sieve`, `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute` ELF
  binaries are **byte-identical** to the base build, so those rows are
  noise-floor controls only.
- What bought the time: in `tiny-cpu` the per-step `word` scalar (`code[pc]`)
  moved from a stack slot (6–7 loads plus one store per interpreter step) to
  RBX, reusing a later output-`<for>` counter register whose loop subtree is
  disjoint from the hot `<while>`: `MOV RBX,[R12*8+abs32]` loads `code[pc]`
  straight into its home, `CMP RBX,0xFFFF` and `TEST BL,0xF` read it in place,
  and the six stack loads + store per step disappear.
- #544 harness (21 trials): peak RSS is unchanged for every workload
  (`tiny-cpu` 24 KiB, `sieve` 12,224 KiB, others 80–84 KiB). Compile time
  shows no material change: five alternating sessions of 30 compiles of
  `tiny-cpu` gave base medians 12.3–12.9 ms and candidate medians 12.5–13.4 ms
  (minimum 12.08 vs 12.06 ms); the single harness reading (13.4 → 15.2 ms) is
  noise.
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — 14 B smaller for `tiny-cpu`, 38 B smaller across the corpus (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `3d9b615` | N2.76 (`bf7b0bf`) | Delta |
| --- | ---: | ---: | ---: |
| `tiny-cpu` `.text` / `.data` | 1,607 B / 400 B | **1,593 B / 400 B** | −14 B / 0 |
| `sieve` `.text` / `.data` | 1,243 B / 139 B | 1,243 B / 139 B | 0 (identical binary) |
| `fizzbuzz` `.text` / `.data` | 436 B / 251 B | 436 B / 251 B | 0 (identical binary) |
| `bytes-upper-loop` `.text` / `.data` | 404 B / 16 B | 404 B / 16 B | 0 (identical binary) |
| `wordcount` `.text` / `.data` | 742 B / 319 B | 742 B / 319 B | 0 (identical binary) |
| `compute` control `.text` / `.data` | 292 B / 8 B | 292 B / 8 B | 0 (identical binary) |
| `examples/algorithms/memory-pool.html` `.text` | 729 B | 695 B | −34 B |
| `examples/algorithms/rule30.html` `.text` | 909 B | 905 B | −4 B |
| `examples/algorithms/sort-search.html` `.text` | 502 B | 502 B | 0 (register assignment changed) |
| 14 algorithm programs `.text` / `.data` | 9,394 B / 4,294 B | **9,356 B / 4,294 B** | −38 B / 0 |
| 64-program Linux corpus `.text` / `.data` | 35,747 B / 9,432 B | **35,709 B / 9,432 B** | −38 B / 0 |
| 14 compute kernels `.text` / `.data` | 4,814 B / 131 B | 4,814 B / 131 B | 0 |

- `tiny-cpu` shrinks 14 B (its `word` home moves off the stack, dropping the
  slot reloads and store). The Linux corpus shrinks 38 B in total and only
  three of the 64 compiling corpus programs change:
  `examples/algorithms/memory-pool.html` 729 → 695 B (−34),
  `examples/algorithms/rule30.html` 909 → 905 B (−4) and
  `examples/algorithms/sort-search.html` 502 → 502 B (same size, register
  assignment changed); the other 61 are byte-identical. All 14 compute
  kernels are sha256 identical.
- Verification: new `tests/test_native_counter_register_reuse_n276.py` (11
  tests) + `pytest tests/test_native*.py` 1,034 passed (7 skipped, 2,185
  subtests passed), `unittest discover -p 'test_native*.py'` 1,041 tests OK
  (skipped=7); `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS (48 PASS
  lines); fresh fuzz seeds `20270110`–`20270112` (1000 cases each, 0 refused,
  runtime-fault agreements 215/215/210) PASS; Ring3/kernel 164/164 hashes
  identical to base `01d5032`; PR #553 CI all required checks pass.
  Sizes above were re-measured in this docs-sync worktree on `92c9a34`.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM. The register sharing only applies where `register_locals` is on
  (Linux) and only reuses a counter register whose loop-subtree interval is
  disjoint from the nested let's interval; Ring3/kernel images are
  byte-identical.

## N2.77 — prune range-decided unsigned branches (#560, 2027-01-02)

Status: **a Linux-only speedup on the `tiny-cpu` interpreter workload that
also shrinks `tiny-cpu` by 77 B of `.text` and the Linux corpus by 212 B.**
Ring3 and kernel images are byte-identical (164/164 `user`/`kernel` example
hashes). Rule and full evidence:
[N2 backend §84](N2_NATIVE_BACKEND.md#84-n277--prune-range-decided-unsigned-branches-2027-01-02).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build, 5
warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime` via `wait4`), stdout sha256 identical to the oracle
before timing (`tiny-cpu` → `9e7de317e61c…`, `sieve` → `c3fc390500d8…`,
`fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` → `72cba03e8ecd…`,
`wordcount` → `ea05fa9a3f08…`, `compute` → `3746beb60a15…`, identical for both
builds, rc=0). Ratio = candidate / base median; paired median = median of
per-pair candidate/base ratios; base = `main` `bf7b0bff`.

| workload | base median (IQR) ms | N2.77 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `tiny-cpu` (limit = 5,000,000; 20,000,006 interpreter steps) | 50.062 (49.411–50.787) | **39.071** (38.338–39.783) | **0.7805** | **0.7785** |
| `sieve` (n = 100,000,000) | 213.076 (209.613–216.307) | 211.651 (208.483–215.454) | 0.9933 | 0.9927 |
| `fizzbuzz` (1,000,000 lines) | 5.156 (5.127–5.198) | 5.145 (5.115–5.190) | 0.9979 | 0.9967 |
| `bytes-upper-loop` (64 KiB × 64) | 3.393 (3.335–3.485) | 3.355 (3.302–3.457) | 0.9888 | 0.9916 |
| `wordcount` (22 MiB stdin) | 12.285 (12.118–12.534) | 12.266 (12.071–12.538) | 0.9985 | 1.0024 |
| `compute` control (20M xorshift) | 18.185 (18.101–18.285) | 18.161 (18.091–18.261) | 0.9987 | 0.9990 |

- **`tiny-cpu` is 21.9 % faster (ratio 0.7805, paired 0.7785; ≈11.0 ms less
  CPU time).** A second independent 101-pair session reproduced it: 50.519 →
  39.262 ms, ratio 0.7772, paired 0.7743.
- A base-vs-base self control (51 pairs, `tiny-cpu`) measured ratio 0.9967,
  paired 0.9953.
- The `sieve`, `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute` ELF
  binaries are **byte-identical** to the base build, so those rows are
  noise-floor controls only.
- What bought the time: `_proven_array_bounds` now decides unsigned
  comparison tests from the intervals it already carries (`_test_truth`,
  requiring total, fault-free operands; signed tests, unproven loads and calls
  stay open, and an unknown operand before a deciding one keeps the test open
  so its runtime fault is preserved). A test settled false keeps only its
  fallthrough and negated facts; a test settled true flattens its body with
  its range facts and drops the alternative. In `tiny-cpu` the literal `code`
  hull tops out at 25,092, so `word > 65535` disappears; the
  `op = word >> 12` range `0..6` then removes `op > 7`, the unreachable final
  `op == 7` switch case and (through the switch chain's else facts) the last
  `op == 6` test before its case body. All remaining validation guards stay.
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads tiny-cpu
  --trials 21 --warmups 3`, limit 5,000,000): peak RSS is unchanged at
  **24 KiB median** (base samples 24/28/24, candidate 20/24/24). Single-reading
  compile 13.889 → 13.303 ms, build 14.045 → 13.452 ms, artifact 2,384 →
  2,304 B. Five alternating sessions of 30 compiles each gave base medians
  12.04–12.18 ms (min 11.74–11.96) and candidate medians 11.46–11.89 ms
  (min 11.24–11.59): compile time is no worse (slightly lower because the
  rewritten IR is smaller).
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — 77 B smaller for `tiny-cpu`, 212 B smaller across the corpus (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `bf7b0bff` | N2.77 (`87a7740`) | Delta |
| --- | ---: | ---: | ---: |
| `tiny-cpu` `.text` / `.data` | 1,593 B / 400 B | **1,516 B / 400 B** | −77 B / 0 |
| `sieve` `.text` / `.data` | 1,243 B / 139 B | 1,243 B / 139 B | 0 (identical binary) |
| `fizzbuzz` `.text` / `.data` | 436 B / 251 B | 436 B / 251 B | 0 (identical binary) |
| `bytes-upper-loop` `.text` / `.data` | 404 B / 16 B | 404 B / 16 B | 0 (identical binary) |
| `wordcount` `.text` / `.data` | 742 B / 319 B | 742 B / 319 B | 0 (identical binary) |
| `compute` control `.text` / `.data` | 292 B / 8 B | 292 B / 8 B | 0 (identical binary) |
| `examples/algorithms/tiny-cpu.html` `.text` | 848 B | 773 B | −75 B |
| `examples/block-locals.html` `.text` | 411 B | 385 B | −26 B |
| `examples/else-kernel.html` `.text` / `.data` | 466 B / 78 B | 437 B / 58 B | −29 B / −20 B |
| `examples/elseif-kernel.html` `.text` / `.data` | 439 B / 54 B | 385 B / 39 B | −54 B / −15 B |
| `examples/ergonomic-program.html` `.text` | 286 B | 272 B | −14 B |
| `examples/starters/total.html` `.text` | 286 B | 272 B | −14 B |
| 14 algorithm programs `.text` / `.data` | 9,356 B / 4,294 B | **9,281 B / 4,294 B** | −75 B / 0 |
| 64-program Linux corpus `.text` / `.data` | 35,709 B / 9,432 B | **35,497 B / 9,397 B** | −212 B / −35 B |
| Ring3 + kernel examples (82 × 2 entries, compiled + refused) | 164 hashes | **164 identical** | 0 |

- `tiny-cpu` shrinks 77 B and the Linux corpus 212 B (`.data` −35 B); only
  programs with a provably decided unsigned branch change, and every changed
  program shrinks. Six of the 64 compiling Linux corpus programs change (all
  smaller, listed above); the other 58 compiled programs and all 17 refused
  entries are identical. All other five fixed Linux workloads are
  byte-identical ELF binaries.
- Cumulative with N2.76 (same VM, separate sessions — the session bases stay
  distinct and are not chained): N2.76 (`3d9b6155` → `bf7b0bf`) 56.175 →
  51.702 ms, then N2.77 (`bf7b0bff` → `87a7740`) 50.062 → 39.071 ms. Across
  the two merges `tiny-cpu` goes 56.175 → 39.071 ms, ≈0.70× (~30 % less child
  CPU time, ~1.44× faster). The two sessions read the same N2.76 state as
  51.702 ms vs 50.062 ms; that gap is session-to-session variance.
- Verification: new `tests/test_native_range_branch_pruning_n277.py` (10
  tests) + `pytest tests/test_native*.py` 1,044 passed (7 skipped, 2,185
  subtests passed); `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS;
  fresh fuzz seeds `20270121`–`20270123` (1,000 cases each, 0 mismatch, 0
  refused, runtime-fault agreements 213/215/234) PASS; Ring3/kernel 164/164
  hashes identical; PR #560 CI checks pass. Numbers checked against commit
  `87a7740`.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM. Branch pruning does not attempt to prove loops infinite or
  rewrite `<while>` tests themselves; it only removes an `if` test that the
  carried unsigned intervals already settle, and leaves open, signed or
  potentially faulting tests unchanged. QEMU Ring3/kernel boot gates were not
  run in the PR #560 sandbox (byte-identical target hashes cover the codegen
  boundary).

## N2.78 — destination-form nested leaf chains and indexed frame word read-modify-write (#572, 2027-01-02)

Status: **a Linux-only speedup on the `tiny-cpu` interpreter workload that
also shrinks `tiny-cpu` by 19 B of `.text`, the Linux corpus by 31 B and the
compute kernels by 15 B.** Ring3 and kernel images are byte-identical
(164/164 `user`/`kernel` example hashes). Rule and full evidence:
[N2 backend §85](N2_NATIVE_BACKEND.md#85-n278--destination-form-nested-leaf-chains-and-indexed-frame-word-read-modify-write-2027-01-02).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build, 5
warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime` via `wait4`), stdout sha256 identical to the oracle
before timing (`tiny-cpu` → `9e7de317e61c…`, `sieve` → `c3fc390500d8…`,
`fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` → `72cba03e8ecd…`,
`wordcount` → `ea05fa9a3f08…`, `compute` → `3746beb60a15…`, identical for both
builds, rc=0). Ratio = candidate / base median; paired median = median of
per-pair candidate/base ratios; base = `main` `74105c8e`.

| workload | base median (IQR) ms | N2.78 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `tiny-cpu` (limit = 5,000,000; 20,000,006 interpreter steps) | 43.682 (42.379–44.925) | **38.876** (38.096–40.047) | **0.8900** | **0.8925** |
| `sieve` (n = 100,000,000) | 233.629 (230.548–238.000) | 234.678 (230.149–239.825) | 1.0045 | 1.0039 |
| `fizzbuzz` (1,000,000 lines) | 5.725 (5.662–5.784) | 5.715 (5.643–5.814) | 0.9983 | 0.9996 |
| `bytes-upper-loop` (64 KiB × 64) | 3.743 (3.664–3.896) | 3.747 (3.654–3.828) | 1.0011 | 1.0013 |
| `wordcount` (22 MiB stdin) | 13.381 (13.153–13.608) | 13.365 (13.187–13.794) | 0.9988 | 1.0047 |
| `compute` control (20M xorshift) | 20.545 (20.188–20.881) | 20.576 (20.316–20.852) | 1.0015 | 1.0002 |

- **`tiny-cpu` is 11.0 % faster (ratio 0.8900, paired 0.8925; ≈4.8 ms less
  CPU time).** A second independent 101-pair session reproduced it: 41.879 →
  37.317 ms, ratio 0.8911, paired 0.8948.
- A base-vs-base self control (51 pairs, `tiny-cpu`) measured ratio 0.9852,
  paired 0.9929.
- The `sieve`, `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute` ELF
  binaries are **byte-identical** to the base build, so those rows are
  noise-floor controls only.
- What bought the time: `_emit_leaf_binary` now computes a nested leaf-binary
  left chain straight into its destination home through the new
  `_emit_destination_left` (`MOV dst, leaf` then one in-place operation per
  level; a zero-result form such as an overshift or multiply-by-zero still
  requires a leaf left operand because a nested tree may contain a division
  whose fault must keep happening, and a destination already holding the right
  operand keeps the general path). `_emit_indexed_element_update` extends
  N2.38's literal-only in-place element update to any call-free non-literal
  value through `_Assembler.mem_alu_rr_indexed` (`ADD/SUB/AND/OR/XOR [rbp +
  index*8 + disp], reg`) when the index is a stable register home, with the
  index's bounds guard emitted before the value is evaluated (an out-of-range
  index still exits 66 before a division inside the value exits 65);
  subtraction keeps the load on the left, calling values and non-variable /
  non-home indexes keep the general path, and only u64/i64 word arrays
  qualify. In `tiny-cpu`, `a = (word >> 8) & 15` becomes `MOV R15, RBX; SHR
  R15, 8; AND R15, 15` (4 → 3 instructions), `regs[a] += regs[b]` / `-=`
  becomes `MOV RCX,[b]; MOV RCX,[rbp+RCX*8+disp]; ADD/SUB [rbp+R15*8+disp],
  RCX` (5 → 3 instructions), and the interpreter loop's ADD step drops from
  46 to 43 instructions and the SUB step from 48 to 45 (JNZ 51 → 50).
- Layout sensitivity (supplementary, diagnostic only — not part of the patch):
  shifting the whole code image by 0–15 NOP bytes at entry and re-running 15
  ABBA pairs against the same base, the N2.78 binary was faster in 14 of 16
  placements, median ratio 0.9328 (range 0.8899–1.0755). The tight interpreter
  loop is strongly alignment-sensitive on this host; the instruction and
  memory-operation reductions are the stable effect, the exact per-build
  percentage is not.
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads tiny-cpu
  --trials 21 --warmups 3`, limit 5,000,000): peak RSS is unchanged at
  **24 KiB median** (base samples 20/24/24, candidate 24/24/28). Artifact
  2,304 → 2,288 B. Single-reading compile 16.41 → 16.65 ms, build 16.64 →
  16.89 ms. Five alternating sessions of 30 compiles each gave base medians
  12.76–14.04 ms and candidate medians 12.60–13.48 ms: compile time is no
  worse.
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — 19 B smaller for `tiny-cpu`, 31 B smaller across the Linux corpus (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `74105c8e` | N2.78 (`9ecb9d3`) | Delta |
| --- | ---: | ---: | ---: |
| `tiny-cpu` `.text` / `.data` | 1,516 B / 400 B | **1,497 B / 400 B** | −19 B / 0 |
| `sieve`, `fizzbuzz`, `bytes-upper-loop`, `wordcount`, `compute` | — | identical ELF binaries | 0 |
| `examples/algorithms/tiny-cpu.html` `.text` | 773 B | 751 B | −22 B |
| `examples/algorithms/rule30.html` `.text` | 905 B | 899 B | −6 B |
| `examples/algorithms/min-heap.html` `.text` | 581 B | 578 B | −3 B |
| 14 algorithm programs `.text` / `.data` | 9,281 B / 4,294 B | **9,250 B / 4,294 B** | −31 B / 0 |
| 64-program Linux corpus `.text` / `.data` | 35,497 B / 9,397 B | **35,466 B / 9,397 B** | −31 B / 0 |
| 14 compute kernels `.text` / `.data` | 4,814 B / 131 B | **4,799 B / 131 B** | −15 B / 0 |
| Compute kernels: `calls` / `noninline` / `local-cse` `.text` | 318 / 318 / 302 B | 312 / 312 / 299 B | −6 / −6 / −3 B |
| Ring3 + kernel examples (82 × 2 entries, compiled + refused) | 164 hashes | **164 identical** | 0 |

- `tiny-cpu` shrinks 19 B, the Linux corpus 31 B and the 14 compute kernels
  15 B; only programs with an eligible nested leaf chain or indexed frame RMW
  change, and every changed program shrinks. Three of the 64 compiling Linux
  corpus programs change (all smaller, listed above); the other 61 compiled
  programs and all 17 refused entries are identical. Among the compute
  kernels, `calls`, `noninline` and `local-cse` shrink and the other 11 are
  identical. All other five fixed Linux workloads are byte-identical ELF
  binaries.
- Cumulative: the #572 timing base `74105c8e` already includes N2.77
  (`87a7740` is an ancestor), so the 0.8900 ratio is incremental on top of
  N2.77; no chained cumulative claim is made here.
- Verification: new `tests/test_native_frame_rmw_destination_tree_n278.py` (20
  tests) + `pytest tests/test_native*.py` 1,073 passed (1 skipped, 2,328
  subtests passed); `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS (48
  PASS lines); fresh fuzz seeds `20270131`–`20270133` (1,000 cases each, 0
  mismatch, 0 refused) PASS; Ring3/kernel 164/164 hashes identical; PR #572 CI
  checks pass. Numbers checked against commit `9ecb9d3`.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM and one host, and the percentage is alignment-sensitive. The
  nested destination form only applies to 64-bit canonical operations on
  non-faulting leaf chains (and u32 forms `_emit_leaf_binary` already
  accepted); the indexed frame RMW requires a register-homed variable index and
  a call-free value operand. QEMU Ring3/kernel boot gates were not run in the
  PR #572 sandbox (byte-identical target hashes cover the codegen boundary).

## N2.79 — loop-versioned array bounds guards for bounded leaf loops (#582, 2027-01-02)

Status: **a Linux-only speedup on the `sieve` workload that costs 119 B of
`.text` on `sieve` and leaves every other program unchanged.** Ring3 and
kernel images are byte-identical (164/164 `user`/`kernel` example hashes).
Rule and full evidence:
[N2 backend §86](N2_NATIVE_BACKEND.md#86-n279--loop-versioned-array-bounds-guards-for-bounded-leaf-loops-2027-01-02).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build, 5
warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime` via `wait4`), stdout sha256 identical to the oracle
before timing (`tiny-cpu` → `9e7de317e61c…`, `sieve` → `c3fc390500d8…`,
`fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` → `72cba03e8ecd…`,
`wordcount` → `ea05fa9a3f08…`, `compute` → `3746beb60a15…`, identical for both
builds, rc=0). Ratio = candidate / base median; paired median = median of
per-pair candidate/base ratios; base = `main` `9bb1ed25`.

| workload | base median (IQR) ms | N2.79 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `sieve` (n = 100,000,000) | 243.783 (240.270–248.398) | **216.752** (213.682–221.283) | **0.8891** | **0.8891** |
| `tiny-cpu` (byte-identical) | 40.144 (39.327–41.362) | 40.775 (39.228–41.852) | 1.0157 | 1.0147 |
| `fizzbuzz` (byte-identical) | 6.106 (6.003–6.187) | 6.073 (6.006–6.164) | 0.9946 | 0.9975 |
| `bytes-upper-loop` (byte-identical) | 3.959 (3.866–4.098) | 4.012 (3.881–4.176) | 1.0134 | 1.0088 |
| `wordcount` (byte-identical) | 14.070 (13.839–14.447) | 14.060 (13.775–14.334) | 0.9993 | 0.9960 |
| `compute` control (byte-identical) | 21.565 (21.292–22.137) | 21.524 (21.247–21.922) | 0.9981 | 0.9958 |

- **`sieve` is 11.1 % faster (ratio 0.8891, paired 0.8891; ≈27.0 ms less
  CPU time).** A second independent 101-pair session reproduced it: 244.868
  (240.875–250.140) → 216.752 (213.277–221.828) ms, ratio 0.8852, paired
  0.8832.
- A base-vs-base self control (51 pairs) measured ratio 1.0052, paired
  0.9998.
- The `tiny-cpu`, `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute`
  ELF binaries are **byte-identical** to the base build, so those rows are
  noise-floor controls only.
- What bought the time: `_version_bounded_loops`, called at entry to
  `_proven_array_bounds`, wraps a bounded leaf loop whose runtime-checked
  array access becomes provable under a narrower stable bound in one entry
  guard `if bound < D * length` (`D * length + 1` for an exclusive test),
  emitting a cloned fast loop (whose access proof drops the per-iteration
  bounds guard) and the original slow loop as the fallback (same fault at the
  same iteration). It only accepts a leaf body (`<set>`, `<store>`, `<if>`,
  `<break>`, `<continue>`), a written loop variable `v` capped by an unsigned
  `v <= B` / `v < B` test against a never-written `B`, and an access indexing
  with `v`, `v / D` or `v >> s` before the first write to `v`, and only when
  `_test_range_facts` + `_index_range` predict the fast copy's proof holds.
  In `sieve`, both inner loops version (`limit < 100000064`, i.e. `1562501 *
  64`): the marking loop becomes `MOV R10, RBX; SHR R10, 6; MOV EAX, 1; MOV
  RCX, RBX; SHL RAX, CL; OR [R10*8+abs32], RAX; ADD RBX, R12; CMP RBX, R13;
  JBE` (11 → 9 instructions) and the counting loop drops its `CMP/JAE` guard
  (15 → 13 instructions). Known follow-ups (code duplication only — HTMLK has
  no mutable globals, so a call cannot change `B` or `v`): a `CallIR` nested
  in an expression and unreachable code after an unconditional
  `<break/>`/`<continue/>` still trigger versioning.
- Layout sensitivity (supplementary, diagnostic only — not part of the patch):
  shifting the candidate code image by 0–15 NOP bytes at entry and running 15
  ABBA pairs against the same base, the N2.79 binary was faster in **16 of 16
  placements**, median ratio **0.8873** (range 0.8700–0.9138).
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads sieve
  --trials 21 --warmups 3`, n = 100,000,000): peak RSS is identical at
  **12,228 KiB median** (base samples 12224/12228/12228, candidate
  12220/12232/12228). Child CPU median 244.418 → **215.462 ms**, wall median
  245.538 → **215.486 ms**. Artifact 1,771 → 1,891 B, `.text` 1,243 →
  1,362 B. Single-reading compile / build 8.459 / 8.659 → 9.895 / 10.079 ms.
  Five alternating sessions of 30 compiles each on `sieve.html` gave base
  medians 7.086–7.613 ms (min 6.736–7.022) and candidate medians 8.487–8.913
  ms (min 8.009–8.344): compile time is ~1.2 ms higher for `sieve` because
  the two inner loops are duplicated through the remaining passes and codegen.
  On `tiny-cpu.html` (five alternating sessions of 50 compiles each) base
  medians 13.292–13.765 ms and candidate 13.461–14.104 ms (within ~1–3 %);
  the `tiny-cpu` harness row is unchanged (RSS 24 → 20 KiB, compile 16.422 →
  16.174 ms, artifact 2,288 B, `.text` 1,497 B).
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — 119 B larger for `sieve`, everything else unchanged (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `9bb1ed25` | N2.79 (`efdcd00`) | Delta |
| --- | ---: | ---: | ---: |
| `sieve` `.text` / `.data` | 1,243 B / 139 B | **1,362 B / 139 B** | +119 B / 0 |
| `tiny-cpu`, `fizzbuzz`, `bytes-upper-loop`, `wordcount`, `compute` | — | identical ELF binaries | 0 |
| 14 algorithm programs `.text` / `.data` | 9,250 B / 4,294 B | **9,250 B / 4,294 B** | 0 / 0 |
| 64-program Linux corpus `.text` / `.data` | 35,466 B / 9,397 B | **35,466 B / 9,397 B** | 0 / 0 |
| 14 compute kernels `.text` / `.data` | 4,799 B / 131 B | **4,799 B / 131 B** | 0 / 0 |
| Ring3 + kernel examples (82 × 2 entries, compiled + refused) | 164 hashes | **164 identical** | 0 |

- Only `benchmarks/linux/sieve.html` changes: it grows by one duplicated loop
  body per versioned inner loop plus two short entry guards (+119 B `.text`,
  +120 B artifact 1,771 → 1,891 B). Every other Linux corpus program, compute
  kernel and Ring3/kernel entry is identical; all 17 refused Linux entries are
  unchanged.
- Cumulative: the #582 timing base `9bb1ed25` already includes N2.78
  (`9ecb9d3` is an ancestor) and the intervening merges are boot (`#579`) and
  docs/hint only, so the 0.8891 ratio is incremental on top of N2.78; no
  chained cumulative claim is made here.
- Verification: new `tests/test_native_loop_bound_versioning_n279.py` (14
  tests) + `pytest tests/test_native*.py` 1,086 passed (7 skipped, 2,285
  subtests passed); `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS (48
  PASS lines); fresh fuzz seeds `20270201`–`20270203` (1,000 cases each, 0
  mismatch, 0 refused) PASS; targeted boundary differential 1,385 native ↔ C
  runs over 189 loop programs, 0 mismatches; `pytest
  tests/test_benchmark_linux.py tests/test_benchmark_compute.py` 27 passed, 4
  skipped; Ring3/kernel 164/164 hashes identical; PR #582 CI checks pass
  (Full validation run `53190795017` success 11m 43s on head `422f0835`).
  Numbers checked against commit `efdcd00`.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM and one host. Versioning only covers the listed shapes; other
  bounds guards keep their previous code. The extra `.text` (+119 B on
  `sieve`) and compile time (~+1.2 ms on `sieve`) on versioned loops are the
  explicit cost of the change. QEMU Ring3/kernel boot gates were not run in
  the PR #582 sandbox (byte-identical target hashes cover the codegen
  boundary).

## N2.80 — `read_word` fast-path scanner for Linux word reads (#594, 2027-01-02)

Status: **a Linux-only speedup on the `wordcount` workload that costs 45 B of
`.text` on `wordcount` and leaves every other program unchanged.** Ring3 and
kernel images are byte-identical (164/164 `user`/`kernel` example hashes).
Rule and full evidence:
[N2 backend §87](N2_NATIVE_BACKEND.md#87-n280--read_word-fast-path-scanner-for-linux-word-reads-2027-01-02).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build, 5
warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime` via `wait4`), stdout sha256 identical to the oracle
before timing (`wordcount` → `ea05fa9a3f08…`, `sieve` → `c3fc390500d8…`,
`tiny-cpu` → `9e7de317e61c…`, `fizzbuzz` → `95195a65da8d…`,
`bytes-upper-loop` → `72cba03e8ecd…`, `compute` → `3746beb60a15…`, identical
for both builds, rc=0). Ratio = candidate / base median; paired median =
median of per-pair candidate/base ratios; base = `main` `f243f3fa`.

| workload | base median (IQR) ms | N2.80 median (IQR) ms | ratio | paired median | candidate faster |
| --- | ---: | ---: | ---: | ---: | ---: |
| `wordcount` (22 MiB) — **changed** | 12.999 (12.730–13.224) | **12.549** (12.339–12.917) | **0.9654** | **0.9700** | 87/101 |
| `sieve` (byte-identical) | 204.721 (200.018–207.811) | 206.359 (201.366–209.366) | 1.0080 | 1.0061 | 42/101 |
| `tiny-cpu` (byte-identical) | 38.252 (37.418–39.344) | 38.310 (37.337–39.283) | 1.0015 | 0.9992 | 51/101 |
| `fizzbuzz` (byte-identical) | 5.549 (5.484–5.645) | 5.562 (5.495–5.631) | 1.0023 | 1.0004 | 50/101 |
| `bytes-upper-loop` (byte-identical) | 3.586 (3.495–3.682) | 3.579 (3.487–3.695) | 0.9980 | 1.0020 | 46/101 |
| `compute` control (byte-identical) | 19.243 (19.035–19.470) | 19.247 (19.085–19.599) | 1.0002 | 1.0016 | 47/101 |

- **`wordcount` is 3.5 % faster (ratio 0.9654, paired 0.9700, ≈0.45 ms less
  CPU time; candidate faster in 87/101 pairs).** A second independent 101-pair
  session reproduced it: 13.045 (12.831–13.270) → 12.671 (12.513–12.888) ms,
  ratio 0.9713, paired 0.9725, candidate faster in 86/101 pairs; the other
  five (byte-identical) workloads measured 0.9981–1.0106 ratio.
- A base-vs-base self control (identical binaries, 51 pairs) measured
  `wordcount` ratio 1.0047, paired 1.0007 (25/51 faster); the other five
  workloads stayed within 0.9968–1.0141 ratio (noise floor about ±1.5 %).
- The `sieve`, `tiny-cpu`, `fizzbuzz`, `bytes-upper-loop` and `compute` ELF
  binaries are **byte-identical** to the base build, so those rows are
  noise-floor controls only.
- What bought the time: in the Linux `<read mode="word">` helper, a
  4-instruction gate at the first content byte (`mov r9, rdx; sub r9, rsi;
  sub r9, rcx; jbe word_loop`) sends `avail = RDX - RSI > cap` to a fast
  content loop that drops the per-byte refill check and runs 8 instructions
  per content byte instead of 10; `avail == cap` and `avail < cap` keep the
  verbatim N2.71 slow loop, and the gate never forms `cap + 1`. On the
  22 MiB `wordcount` input (4,352,580 words, 18,716,093 content bytes) the
  dynamic instruction estimate falls **352,558,970 → 332,537,104 (−20,021,866;
  −5.68 %)**, with ≈ −14.36 M net conditional branches. Disassembly of the new
  path is in [N2 backend §87](N2_NATIVE_BACKEND.md#87-n280--read_word-fast-path-scanner-for-linux-word-reads-2027-01-02).
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads
  wordcount --trials 21 --warmups 3`, single reading, not paired): child peak
  RSS 84 KiB both (base samples 84/84/76, candidate 84/84/84); artifact 1,447
  → 1,495 B, `.text` 742 → 787 B; single-reading compile 2.918 → 3.125 ms and
  child CPU 12.327 → 12.888 ms (the paired ABBA figure above is the timing
  claim). Five alternating sessions of 50 in-process compiles gave base
  medians 1.541–1.582 ms and candidate medians 1.607–1.671 ms (+0.06–0.12 ms
  per compile).
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — 45 B larger for `wordcount`, everything else unchanged (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `f243f3fa` | N2.80 (`c83f31c`) | Delta |
| --- | ---: | ---: | ---: |
| `wordcount` `.text` / `.data` | 742 B / 319 B | **787 B / 319 B** | +45 B / 0 |
| `sieve`, `tiny-cpu`, `fizzbuzz`, `bytes-upper-loop`, `compute` | — | identical ELF binaries | 0 |
| 14 algorithm programs `.text` / `.data` | 9,250 B / 4,294 B | **9,250 B / 4,294 B** | 0 / 0 |
| 64-program Linux corpus `.text` / `.data` | 35,466 B / 9,397 B | **35,466 B / 9,397 B** | 0 / 0 |
| 14 compute kernels `.text` / `.data` | 4,799 B / 131 B | **4,799 B / 131 B** | 0 / 0 |
| Ring3 + kernel examples (82 × 2 entries, compiled + refused) | 164 hashes | **164 identical** | 0 |

- Only `benchmarks/linux/wordcount.html` changes (+45 B `.text`, +48 B ELF
  1,447 → 1,495 B; ELF sha256 `b574e8f3d2d8dd82…` → `ec7f92efa3df108d…`).
  The other five Linux benchmarks plus the `compute` fixture (292/8 B) are
  byte-identical ELFs; 14 algorithm programs, the 81-entry Linux `examples/**`
  corpus (64 compiled + 17 refused) and 14 compute kernels are unchanged; all
  17 refused Linux entries are unchanged.
- Cumulative: the #594 timing base `f243f3fa` already includes N2.79
  (`efdcd00` is an ancestor); the intervening merges are #587 (N2.79
  follow-up hardening), #585 (`<switch>` frontend literal fix) and docs/fuzz
  only, so the 0.9654 ratio is incremental on top of N2.79; no chained
  cumulative claim is made here.
- Verification: new `tests/test_native_read_word_fast_n280.py` (18 tests, 19
  subtests) + `pytest tests/test_native_read_word_fast_n280.py
  tests/test_native*.py -q` 1,107 passed (7 skipped, 2,314 subtests passed);
  `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS; dedicated `read_word`
  differential fuzz 250 random cases × 13 caps, 0 mismatches (117 faults
  agreed); `test_native_fuzz.py --cases 200 --seed 20261214` 200 compared / 46
  runtime faults agreed; mutation check 19 failures; Ring3/kernel 164/164
  hashes identical; PR #594 CI checks pass (Full validation run `53199373978`
  success 12m 19s on head `db7c5911`). Numbers checked against commit
  `c83f31c`.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM and one host. The fast path only runs when `avail > cap` at the
  first content byte of a word; words starting within cap (256 B) of a 64 KiB
  chunk end, `avail == cap` and boundary cases keep the N2.71 slow loop. QEMU
  Ring3/kernel boot gates were not run in the PR #594 sandbox (CI
  full-validation ran them; byte-identical target hashes cover the codegen
  boundary). The trade-off is +45 B `.text` on `wordcount` and +0.06–0.12 ms
  per in-process compile.

## N2.81 — non-zero `<for>` index counter aliasing and in-place magic-mod-zero compare (#601, 2027-01-02)

Status: **a Linux-only speedup on the `fizzbuzz` workload that shrinks
`benchmarks/linux/fizzbuzz.html` by 27 B of `.text` and leaves every other
Linux benchmark unchanged.** Ring3 and kernel images are byte-identical
(164/164 `user`/`kernel` example hashes). Rule and full evidence:
[N2 backend §88](N2_NATIVE_BACKEND.md#88-n281--non-zero-for-index-counter-aliasing-and-in-place-magic-mod-zero-compare-2027-01-02).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build, 5
warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime` via `wait4`), stdout sha256 identical to the oracle
before timing (`wordcount` → `ea05fa9a3f08…`, `sieve` → `c3fc390500d8…`,
`tiny-cpu` → `9e7de317e61c…`, `fizzbuzz` → `95195a65da8d…`,
`bytes-upper-loop` → `72cba03e8ecd…`, `compute` → `3746beb60a15…`, identical
for both builds, rc=0). Ratio = candidate / base median; paired median =
median of per-pair candidate/base ratios; base = `main` `996f57e` (the branch
was rebased onto the docs-only `237d5b5`, which does not touch compiler or
tests).

| workload | base median (IQR) ms | N2.81 median (IQR) ms | ratio | paired median | candidate faster |
| --- | ---: | ---: | ---: | ---: | ---: |
| `fizzbuzz` — **changed** | 5.516 (5.448–5.623) | **5.438** (5.348–5.528) | **0.9859** | **0.9807** | **84/101** |
| `wordcount` (byte-identical) | 12.295 (12.033–12.506) | 12.150 (11.886–12.455) | 0.9882 | 0.9931 | 60/101 |
| `sieve` (byte-identical) | 197.129 (194.584–200.824) | 197.095 (192.579–202.143) | 0.9998 | 1.0009 | 49/101 |
| `tiny-cpu` (byte-identical) | 36.787 (35.903–37.819) | 36.750 (35.834–37.831) | 0.9990 | 1.0067 | 46/101 |
| `bytes-upper-loop` (byte-identical) | 3.566 (3.503–3.688) | 3.578 (3.486–3.710) | 1.0034 | 1.0011 | 48/101 |
| `compute` control (byte-identical) | 18.844 (18.721–19.258) | 18.944 (18.682–19.322) | 1.0053 | 1.0036 | 46/101 |

- **`fizzbuzz` is 1.4 % faster (ratio 0.9859, paired 0.9807; candidate faster
  in 84/101 pairs).** A second independent 101-pair session reproduced it:
  5.263 (5.206–5.350) → 5.189 (5.128–5.260) ms, ratio 0.9859, paired 0.9837,
  candidate faster in 81/101 pairs; the other five (byte-identical) workloads
  measured 0.9972–1.0150 ratio.
- A base-vs-base self control (identical binaries, 51 pairs) stayed within
  paired medians 0.9935–1.0062 (noise floor about ±0.7 %); a NOP-alignment
  shift check (0..15 byte slide, 41 pairs per shift) had the candidate faster
  at all 16 shifts (ratio 0.9793–0.9907, 30–37/41), so the gain is not an
  alignment artifact.
- The `wordcount`, `sieve`, `tiny-cpu`, `bytes-upper-loop` and `compute` ELF
  binaries are **byte-identical** to the base build, so those rows are
  noise-floor controls only.
- What bought the time: N2.42/N2.69 aliased a `<for>` index to the hidden
  counter register only for `from=0`; N2.81 lets the counter itself start at
  a non-negative literal `first` when `first + count <= 0x7FFFFFFF`, so
  fizzbuzz's `from=1` loop drops its index slot and the per-iteration
  `LEA home+first -> slot` copy (`PUSH 1; POP RBX` init, bound
  `CMP RBX, 0xF4241`). The magic-reciprocal `x % d == 0` test now compares a
  register-homed dividend in place (`CMP home, RDX`) instead of copying it
  back through `RAX` (3 instructions per iteration). On fizzbuzz's 1,000,000
  iterations the loop runs **384 → 330 instructions per 15 numbers (−54,
  −14.06 %)**, average 25.6 → 22.0 per iteration (**−3.6 M loop instructions**
  over the run). Disassembly and rule details are in
  [N2 backend §88](N2_NATIVE_BACKEND.md#88-n281--non-zero-for-index-counter-aliasing-and-in-place-magic-mod-zero-compare-2027-01-02).
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads fizzbuzz
  --trials 21 --warmups 3`, single reading, not paired): child CPU 5.186 →
  5.081 ms, wall 5.138 → 5.070 ms, compile 2.427 → 2.442 ms, child peak RSS
  76 KiB both, `.text` 436 → 409 B, artifact 1,075 → 1,051 B; five
  alternating sessions of 50 in-process compiles gave base median 1.112 ms
  and candidate 1.098 ms — compile time unchanged.
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — 27 B smaller for `fizzbuzz`, everything else unchanged (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `996f57e` | N2.81 (`ab43965`) | Delta |
| --- | ---: | ---: | ---: |
| `fizzbuzz` `.text` / `.data` | 436 B / 251 B | **409 B / 251 B** | −27 B / 0 |
| `fizzbuzz` ELF | 1,075 B | **1,051 B** | −24 B |
| `wordcount`, `sieve`, `tiny-cpu`, `bytes-upper-loop`, `compute` | — | identical ELF binaries | 0 |
| `examples/algorithms/bitset-sieve.html` `.text` / `.data` | 493 B / 208 B | **479 B / 208 B** | −14 B / 0 |
| `examples/user-programs/html-long-loop.html` `.text` / `.data` | 400 B / 239 B | **388 B / 239 B** | −12 B / 0 |
| other 62 compiled Linux `examples/**` entries + 17 refusals | — | identical | 0 |
| 14 `examples/algorithms/` programs | — | 13 identical + `bitset-sieve` | 1 changed |
| 14 compute kernels | — | identical | 0 |
| Ring3 + kernel examples (82 × 2 entries, compiled + refused) | 164 hashes | **164 identical** | 0 |

- `benchmarks/linux/fizzbuzz.html` ELF sha256 `18f4c1e657e35f17…` →
  `f1a1da342e463d11…`, `.text` sha256 `3e725e3f99bf0852…` →
  `16ffc960d0c6cdc8…`; `bitset-sieve.html` ELF sha256 `f1c0671feffc8293…` →
  `e42f07d46b600207…` (all 128 native sieve cases match the Python oracle);
  `html-long-loop.html` ELF sha256 `4cb2681764df36be…` →
  `f7e2c5d54772edb5…` (`scripts/test_native_linux.py` passes with the expected
  stdout). The other five Linux benchmarks plus the `compute` fixture are
  byte-identical ELFs; 14 algorithm programs (13 identical + `bitset-sieve`),
  the 81-entry Linux `examples/**` corpus (64 compiled + 17 refused: 62
  identical, 2 changed) and 14 compute kernels are otherwise unchanged; all
  17 refused Linux entries are unchanged.
- Cumulative: the #601 timing base `main` `996f57e` already includes N2.80
  (`c83f31c`); the branch was rebased onto the docs-only `237d5b5`, which does
  not touch compiler or tests, so the 0.9859 ratio is incremental on top of
  N2.80; no chained cumulative claim is made here.
- Verification: new `tests/test_native_for_index_alias_n281.py` (15 tests, 14
  subtests) + minimal pinned-byte updates in `tests/test_native_perf_n2.py`
  (4 tests); `pytest tests/test_native*.py -q` 1,134 passed (1 skipped, 2,463
  subtests passed); `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS;
  targeted differential fuzz 3,000 programs, 0 mismatches;
  `test_native_fuzz.py --cases 250 --seed 20270102` 250 compared / 0 refused;
  Ring3/kernel 164/164 hashes identical; PR #601 CI checks pass (Full
  validation run `53280263207` success 15m 53s on head `e3c4fcd1`). Numbers
  checked against commit `ab43965`.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM and one host. The non-zero alias only applies to a non-negative
  literal start whose `first + count` fits the sign-extended imm32 compare
  (`<= 0x7FFFFFFF`); larger bounds, negative/IR-dynamic starts and loops whose
  body writes the index keep the 0-based counter and index slot. QEMU
  Ring3/kernel boot gates were not run in the PR #601 sandbox (CI
  full-validation ran them; byte-identical target hashes cover the codegen
  boundary).

## N2.82 — `read_line` fast-path scanner for Linux line reads (#609, 2027-01-02)

Status: **a Linux-only ~4.7× speedup on line-reading programs that costs 267 B
of `.text` (plus a 256 B `.data` classifier table) on the two Linux
`<read mode="line">` examples and leaves every other program unchanged.**
Ring3 and kernel images are byte-identical (164/164 `user`/`kernel` example
hashes). Rule and full evidence:
[N2 backend §89](N2_NATIVE_BACKEND.md#89-n282--read_line-fast-path-scanner-for-linux-line-reads-2027-01-02).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the built-in `benchmarks/linux` workloads are unchanged by this PR and
serve as byte-identical controls; line reading is measured by a dedicated
harness outside the repo (two HTMLK programs, `linecount256` with bytes cap
256 and `linecount4096` with cap 4096, each looping `read mode="line"
eof=...` over a **16 MiB mixed-line input** — 16,777,301 bytes, 206,158 lines:
165,075 LF and 41,083 CRLF — and printing line count, total bytes and a
running checksum). 5 warmups + 101 ABBA-interleaved paired trials, child CPU
time (`ru_utime + ru_stime` via `wait4`); stdout sha256 identical between base
and candidate (`linecount256` → `5309bd052fc6…`, `linecount4096` →
`6ffc9da69898…`, rc=0). Ratio = candidate / base median; paired median =
median of per-pair candidate/base ratios; base = `main` `ab43965a` (N2.81).

| workload | base median (IQR) ms | N2.82 median (IQR) ms | ratio | paired median | candidate faster |
| --- | ---: | ---: | ---: | ---: | ---: |
| `linecount256` (16 MiB, cap 256) — **changed** | 40.949 (40.314–41.592) | **8.768** (8.567–9.020) | **0.2141** | **0.2142** | **101/101** |
| `linecount4096` (16 MiB, cap 4096) — **changed** | 40.657 (40.187–41.395) | **8.694** (8.495–8.895) | **0.2138** | **0.2125** | **101/101** |
| `fizzbuzz` (byte-identical control) | 5.533 (5.422–5.619) | 5.521 (5.428–5.643) | 0.9978 | 0.9991 | 51/101 |
| `wordcount` (byte-identical control) | 12.691 (12.387–12.932) | 12.647 (12.450–12.932) | 0.9965 | 1.0040 | 42/101 |
| `compute` 20M-loop control (byte-identical) | 19.765 (19.530–20.042) | 19.876 (19.510–20.058) | 1.0056 | 1.0042 | 41/101 |

- **Both line readers are about 4.7× faster (ratio 0.214, paired 0.213–0.214;
  faster in 101/101 pairs).** A second independent 101-pair session
  reproduced it: `linecount256` 39.468 → 8.277 ms (ratio 0.2097, paired
  0.2094, 101/101); `linecount4096` 39.674 → 8.470 ms (ratio 0.2135, paired
  0.2126, 101/101); the three byte-identical controls measured 0.9973–1.0063
  ratio.
- A base-vs-base self control (identical binaries, 51 pairs) measured
  `linecount256` 0.9856 / paired 0.9950 (29/51) and stayed within
  0.9921–1.0048 for the rest — noise floor about ±1.5 %. A NOP-alignment
  shift check (0–15 byte `0x90` slide, 31 ABBA pairs per shift) had the
  candidate faster in 31/31 pairs at every one of the 16 alignments (ratios
  0.1772–0.2174).
- What bought the time: the N2.70 `read_line` called `stdin_getc` and a store
  stub for every byte (~25 instructions and four call/ret). N2.82 keeps the
  stdin cursor (`RSI`), buffer end (`RDX`), buffer (`RDI`), cap (`RCX`) and a
  256-entry classifier table (`R11`) in registers, gates on remaining capacity
  (`A > r` with one-byte CR lookahead, the gate ending in `SUB` + `JBE` so
  `cap + 2` is never formed) and runs **8 instructions per content byte** with
  no calls; `avail <= cap` and boundary cases keep the register-cursor slow
  loop. On the 16 MiB cap-256 input the helper executes roughly **430 M →
  ~140 M instructions** (order of magnitude, not measured by perf counters).
  Disassembly and rule details are in
  [N2 backend §89](N2_NATIVE_BACKEND.md#89-n282--read_line-fast-path-scanner-for-linux-line-reads-2027-01-02).
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — 267 B larger for the two `read_line` examples, everything else unchanged (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `ab43965a` | N2.82 (`828edbd`) | Delta |
| --- | ---: | ---: | ---: |
| `examples/read-lines-count.html` `.text` / `.data` | 669 B / 63 B | **936 B / 319 B** | +267 B / +256 B |
| `examples/read-line-words-upper.html` `.text` / `.data` | 854 B / 90 B | **1,121 B / 346 B** | +267 B / +256 B |
| `linecount256` harness `.text` / `.data` / ELF | 700 B / 63 B / 1,151 B | **967 B / 319 B / 1,671 B** | +267 B / +256 B / +520 B |
| `linecount4096` harness `.text` / `.data` / ELF | 702 B / 63 B / 1,151 B | **969 B / 319 B / 1,679 B** | +267 B / +256 B / +528 B |
| `fizzbuzz`, `wordcount`, `sieve`, `tiny-cpu`, `bytes-upper-loop`, `compute` | — | identical ELF binaries | 0 |
| 64-program Linux `examples/**` corpus | — | 62 identical + the 2 `read_line` examples | 2 changed |
| 14 algorithm programs, 14 compute kernels | — | identical | 0 |
| Ring3 + kernel examples (82 × 2 entries, compiled + refused) | 164 hashes | **164 identical** | 0 |

- The +256 `.data` bytes are the `INPUT_LINE_TABLE` blob, emitted only for
  Linux programs that use `<read mode="line">`. Text sha256 (base → PR):
  `linecount256` `a5f781da3bed…` → `89298b723a55…`, `linecount4096`
  `10a3e31e911a…` → `90b1f1ec21d3…`, `read-lines-count.html`
  `cbda1baf6dd6…` → `c290e0178584…`, `read-line-words-upper.html`
  `e1390fd0fbc4…` → `21adafe0324e…`. Linux benchmarks (5) + `compute`
  fixture are byte-identical (`fizzbuzz` `f1a1da342e46…`, `wordcount`
  `ec7f92efa3df…`, `sieve` `50d7cee519fc…`, `tiny-cpu` `fd85c73d3ac9…`,
  `bytes-upper-loop` `eb8903168a08…`, `compute` `aa1388cb434f…`); 14
  `examples/algorithms/` programs and 14 compute kernels are identical; the
  81-entry Linux `examples/**` corpus (64 compiled + 17 refused) has 62
  identical compiled entries and exactly the 2 `read_line` examples changed;
  all 17 refused entries are unchanged.
- Peak RSS (`/proc/<pid>/status` `VmHWM` probe, 5 probes each): `linecount256`
  base 84 KiB (84/84/84/84/84), PR 80–84 KiB; `linecount4096` base 88 KiB, PR
  84–88 KiB — unchanged within probe granularity. In-process compile time
  (`linecount256` source, 5 alternating sessions × 50 compiles): base median
  1.893 ms → PR 2.147 ms (+0.25 ms per compile; the helper emits ~390 more
  bytes of code plus the table).
- Cumulative: the #609 timing base `main` `ab43965a` is the N2.81 merge
  (`#601`), so the ~4.7× line-reading gain is incremental on top of N2.81; no
  chained cumulative claim is made here.
- Verification: new `tests/test_native_read_line_fast_n282.py` (15 tests, 38
  subtests) + `pytest tests/test_native*.py -q` 1,143 passed (7 skipped, 2,458
  subtests passed); `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS;
  dedicated `read_line` differential fuzz 4,411 + 2,411 + 2,411 cases, 0
  mismatches; `test_native_fuzz.py --cases 200 --seed 20270102` 200 compared /
  99 runtime faults agreed; mutation check 2 failures; Ring3/kernel 164/164
  hashes identical; PR #609 CI checks pass (Full validation run `53284227578`
  success 16m 8s on head `642c9e7a`). Numbers checked against commit `828edbd`.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM and one host. The fast path only runs when `avail > cap` at the
  entry gate; boundary cases and ~6 % of buffer-tail lines keep the slow
  register loop. QEMU Ring3/kernel boot gates were not run in the PR #609
  sandbox (CI full-validation ran them; byte-identical target hashes cover the
  codegen boundary). The trade-off is +267 B `.text` / +256 B `.data` on
  line-reading programs and +0.25 ms per in-process compile on `linecount256`.
  The line-reading harness lives outside the repo; `benchmarks/linux/` has no
  line workload.

## N2.83 — bounded-shift counter scalar homed in RCX (#621, 2027-01-02)

Status: **a Linux-only ~3 % speedup on `sieve` that shrinks
`benchmarks/linux/sieve.html` by 13 B of `.text` (16 B ELF) and leaves every
other program unchanged.** Ring3 and kernel images are byte-identical
(164/164 `user`/`kernel` example hashes). Rule and full evidence:
[N2 backend §90](N2_NATIVE_BACKEND.md#90-n283--home-a-proven-safe-bounded-shift-counter-in-rcx-2027-01-02).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the built-in `benchmarks/linux` workloads; `sieve` is the changed
workload and the other four are byte-identical controls. Same VM (4-vCPU AMD
EPYC 9R45, Linux 6.12.123-guest-1.2), 5 warmups + 101 ABBA-interleaved paired
trials, child CPU time (`ru_utime + ru_stime` via `wait4`); stdout sha256
checked before timing (`sieve` → `c3fc390500d8…`, candidate and base
identical, rc=0). Ratio = candidate / base median; paired median = median of
per-pair candidate/base ratios; base = `main` `151e9285` (N2.82 lineage; the
intervening #617, #618, #620 and docs-only `fc9c215` merges do not touch
`compiler/native_x86.py`).

| session | workload | base median (IQR) ms | N2.83 median (IQR) ms | ratio | paired median | candidate faster |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | `sieve` — **changed** | 198.539 (193.982–202.764) | **192.379** (188.561–196.197) | **0.9690** | **0.9765** | **80/101** |
| 2 | `sieve` — **changed** | 208.240 (202.923–214.091) | **202.696** (197.294–206.337) | **0.9734** | **0.9680** | **78/101** |
| self | `sieve` base vs base | 209.019 (205.012–214.310) | 209.883 (205.589–214.577) | 1.0041 | 1.0041 | 47/101 |

- **Both 101-pair sessions measured `sieve` about 3 % faster (ratio 0.9690 /
  0.9734, paired 0.9765 / 0.9680; candidate faster in 80/101 and 78/101
  pairs).** A 51-pair control pass over the four byte-identical Linux
  benchmarks measured the noise floor (`bytes-upper-loop` 1.0077 / paired
  1.0099, 20/51; `fizzbuzz` 0.9998 / 0.9956, 29/51; `tiny-cpu` 1.0016 /
  0.9954, 29/51; `wordcount` 1.0055 / 0.9985, 28/51), and a second 51-pair
  base-vs-base control on `sieve` gave 1.0130 / paired 1.0261 (19/51).
- A NOP-alignment shift check (0–15 byte `0x90` slides prepended to `.text`;
  the 16 shifted candidate binaries are byte-identical to the production
  build's and the stdout hash is unchanged at every shift; 11 ABBA pairs per
  shift) had the candidate faster at all 16 shifts (ratio 0.9475–0.9997,
  paired 0.9513–0.9978, 6–10/11).
- What bought the time: a loop shifting by `v % 64` (or `v & 63`) must put
  the count in `CL`, so with `v` in a stack slot or a callee-saved home every
  shift first copied it into `RCX` (`MOV RCX, v`). N2.83 homes such a
  counter scalar in `RCX` when its whole live interval is proven free of
  every emitter that writes RCX for its own use, so `SHL/SHR RAX, CL` reads
  the home directly and `CMP RCX, home` / `ADD RCX, home` / `INC RCX` keep
  the counter there. In the sieve the marking fast loop drops **9 -> 8
  instructions** and the counting fast loop **13 -> 12**; over n =
  100,000,000 (242,570,204 marking iterations + 99,999,999 counting
  iterations) that is **-342.6 M instructions per run** (marking 2.183 G ->
  1.940 G, -11.1 %; counting 1.300 G -> 1.200 G, -7.7 %; about -9.8 % of the
  loop instructions). Disassembly and rule details are in
  [N2 backend §90](N2_NATIVE_BACKEND.md#90-n283--home-a-proven-safe-bounded-shift-counter-in-rcx-2027-01-02).
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads sieve
  --trials 21 --warmups 3`, single reading, harness only, not paired): child
  CPU 212.578 -> 199.292 ms, wall 212.666 -> 199.336 ms, child peak RSS
  12,228 KiB both, compile 9.546 -> 9.543 ms, `.text` 1362 -> 1349 B,
  artifact 1891 -> 1875 B.
- **Rejected candidate (measured, not merged):** an earlier candidate from
  the recon report — tiny-cpu caller-saved nested-`let` homes plus `MOVZX`
  for `x & 0xFF` — was measured with the same ABBA/NOP-shift protocol and
  rejected at **ratio 1.2149** (base 37.740 -> candidate 45.850 ms, paired
  1.2164, 0/101 faster, 101/101 slower), slower at 12/16 NOP shifts, because
  that interpreter loop is branch-throughput bound. It was reverted and is
  not part of PR #621.
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — 13 B smaller for `sieve`, everything else unchanged (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `151e928` | N2.83 (`caf5ba2`) | Delta |
| --- | ---: | ---: | ---: |
| `sieve` `.text` / `.data` | 1362 B / 139 B | **1349 B / 139 B** | −13 B / 0 |
| `sieve` ELF | 1891 B | **1875 B** | −16 B |
| `bytes-upper-loop`, `fizzbuzz`, `tiny-cpu`, `wordcount` | — | identical ELF binaries | 0 |
| Linux `examples/**` corpus (86 entries: 69 compiled + 17 refused) | — | 85 identical + `benchmarks/linux/sieve.html` | 1 changed |
| Ring3 + kernel examples (82 × 2 entries, compiled + refused) | 164 hashes | **164 identical** | 0 |
| 14 compute kernels | — | identical | 0 |

- `sieve` ELF sha256 `50d7cee519fc89e5…` → `4a4ed29a1d1f728e…`. The other
  four `benchmarks/linux` workloads (`bytes-upper-loop`, `fizzbuzz`,
  `tiny-cpu`, `wordcount`) are byte-identical ELFs; 14
  `benchmarks/compute/**` kernels are 14/14 identical; the 86-entry Linux
  `examples/**` corpus (69 compiled + 17 refused) has 85 identical entries
  and exactly 1 changed (`benchmarks/linux/sieve.html`).
- Verification: new `tests/test_native_shift_counter_rcx_n283.py` (24 tests,
  4 subtests, incl. execution parity against `scripts.benchmark_linux.oracle`
  and the C backend); `pytest tests/test_native*.py -q` 1,187 passed (1
  skipped, 2,529 subtests passed; base 1,163 / 1 / 2,525, +24 new tests);
  `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS;
  `test_native_fuzz.py --cases 250 --seed 20270102` 250 compared / 0 refused;
  targeted differential fuzz 3 × 1,000 = 3,000 compared, 0 mismatches;
  `scripts/test_native_frame_order.py --cases 60` PASS; Ring3/kernel 164/164
  hashes identical; PR #621 CI checks pass (Full validation run `53294717201`
  success 16m 39s on head `6175988f`). Numbers checked against commit
  `caf5ba2` (PR #621).
- Cumulative: the #621 timing base `main` `151e9285` includes N2.82
  (`828edbd`), and the intervening merges do not touch
  `compiler/native_x86.py`, so the ~3 % sieve gain is incremental on top of
  N2.82; no chained cumulative claim is made here.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM and one host. QEMU Ring3/kernel boot gates were not run in the PR
  #621 sandbox (CI full-validation ran them; byte-identical target hashes
  cover the codegen boundary). The pass only homes a scalar whose whole live
  interval matches the RCX-safe whitelist and that contains a loop with a
  bounded shift reading it as count and at least two reads; every other loop
  keeps its previous allocation.

## N2.84 — bulk `REP MOVSB` fast path for Linux `<read mode="bytes">` reads (#638, 2027-01-03)

Status: **a Linux-only ~6.4–9.0× speedup on the `chunkread` microbench that
costs +83 B of `.text` (80 B ELF) on programs using `<read mode="bytes">` and
leaves every other Linux program unchanged.** Ring3 and kernel images are
byte-identical (84/84 + 84/84 example hashes). Rule and full evidence:
[N2 backend §92](N2_NATIVE_BACKEND.md#92-n284--bulk-rep-movsb-fast-path-for-linux-read-modebytes-reads-pr-638-2027-01-03).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: microbench `chunkread256` / `chunkread4096` — 16 MiB of deterministic
binary stdin (`bytes((i*73+11)&0xFF)`) read to EOF with `<read mode="bytes"
want="256|4096" eof>` in a loop counting chunks and bytes and folding
`buf[0] + buf[n-1]` mod 65536. Same VM (4-vCPU AMD EPYC 9R45, Linux
6.12.123-guest-1.2), 5 warmups + **101 ABBA-interleaved paired trials**, child
CPU time (`ru_utime + ru_stime` via `wait4`); stdout sha256 checked before
timing (`chunkread256` → `7818d0d39fe2…`, `chunkread4096` →
`dc8b408eddc8…`, candidate and base identical, rc=0). Ratio = candidate /
base median; paired = median of per-pair candidate/base ratios; base = `main`
`197221fe` (the branch is rebased on `1dc6f51`, which touches no `compiler/`
file and leaves all five benchmark ELFs byte-identical).

| session | workload | base median (IQR) ms | N2.84 median (IQR) ms | ratio | paired | candidate faster |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | `chunkread256` — **changed** | 19.575 (19.154–19.936) | **2.794** (2.642–3.168) | **0.1427** | **0.1430** | **101/101** |
| 1 | `chunkread4096` — **changed** | 19.352 (18.933–19.675) | **2.285** (2.097–2.495) | **0.1181** | **0.1195** | **101/101** |
| 2 | `chunkread256` — **changed** | 20.544 (20.015–20.969) | **3.215** (2.943–3.380) | **0.1565** | **0.1538** | **101/101** |
| 2 | `chunkread4096` — **changed** | 19.321 (18.972–19.696) | **2.153** (1.960–2.429) | **0.1114** | **0.1124** | **101/101** |
| self | `chunkread256` base vs base | 19.931 | 19.806 | 0.9937 | 0.9954 | 31/51 |
| self | `chunkread4096` base vs base | 18.678 | 18.947 | 1.0144 | 1.0124 | 14/51 |

- **Two independent 101-pair sessions measured `chunkread256` about 6.4–7.0×
  faster and `chunkread4096` about 8.5–9.0× faster (ratio 0.1427 / 0.1181 in
  session 1, 0.1565 / 0.1114 in session 2; candidate faster in 101/101 pairs
  in every session).**
- NOP-alignment shift check (0–15 byte `0x90` slides prepended to `.text`;
  stdout hash unchanged at every shift; 11 ABBA pairs per shift): candidate
  faster at **all 16 shifts** for both workloads (`chunkread256` ratios
  0.1288–0.1621, `chunkread4096` ratios 0.1038–0.1404, 11/11 pairs at every
  shift).
- All five committed `benchmarks/linux/` workloads (`sieve`, `tiny-cpu`,
  `wordcount`, `fizzbuzz`, `bytes-upper-loop`) are **byte-identical** ELFs;
  a 51-pair control pass measured only the noise floor (`sieve`
  1.0104/1.0094, `tiny-cpu` 1.0099/1.0085, `wordcount` 0.9978/1.0057,
  `fizzbuzz` 0.9946/0.9942, `bytes-upper-loop` 1.0212/1.0099).
- What bought the time: the `<read mode="bytes">` helper called `stdin_getc`
  per byte (~17 instructions per copied byte). N2.84 keeps destination
  cursor/end in `R8`/`R9` and stdin cursor/end in `RSI`/`RDX`, takes
  `min(need, avail)` with `CMP`/`CMOVB` and copies each run with one
  `REP MOVSB` (12-instruction loop, was ~17 per byte); a 64 KiB refill is one
  `stdin_getc` call with the consumed byte handed back by `DEC RSI`. Static
  path estimate for 16 MiB: ~285.2 M instructions → ~49 K copy-loop
  instructions + 256 refills (~2.2 M helper/main in 256-byte chunks).
  Disassembly and rule details are in
  [N2 backend §92](N2_NATIVE_BACKEND.md#92-n284--bulk-rep-movsb-fast-path-for-linux-read-modebytes-reads-pr-638-2027-01-03).
- **Rejected candidate (measured, not merged):** home the `wordcount` loop's
  `n` binding in `R15` (counting the loop's `<read count>` writes in heat).
  Both ABBA sessions won ~2 % (51-pair ratio 0.9795 / paired 0.9832, 43/51;
  101-pair ratio 0.9799 / paired 0.9813, 77/101), but the 16-offset NOP-shift
  sweep was slower at shifts 9–15 (7 of 16, ratios 0.998–1.019) and it changed
  7 example binaries plus needed a `LEGACY_LINE_HASH` pinned-test update, so
  it was reverted and is not part of PR #638.
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — +83 B `.text` on `read mode="bytes"` programs, everything else unchanged (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `1dc6f51` | N2.84 (`1cf67fb`) | Delta |
| --- | ---: | ---: | ---: |
| `chunkread256` `.text` / `.data` / ELF | 738 B / 82 B / 1,210 B | **821 B / 82 B / 1,290 B** | +83 B / 0 / +80 B |
| `chunkread4096` `.text` / `.data` / ELF | 740 B / 82 B / 1,210 B | **823 B / 82 B / 1,290 B** | +83 B / 0 / +80 B |
| `sieve`, `tiny-cpu`, `wordcount`, `fizzbuzz`, `bytes-upper-loop` | — | identical ELF binaries | 0 |
| Linux `examples/**` + `benchmarks/linux/**` corpus (89 entries: 69 compiled + 20 refused) | — | **89/89 identical** | 0 |
| Ring3 + kernel examples (84 + 84 entries) | 168 hashes | **168 identical** | 0 |
| `benchmarks/compute/**` kernels | — | 14/14 identical | 0 |

- No committed example or benchmark uses `mode="bytes"`, so only programs
  using it change binary; the measured workloads are the `chunkread` probe.
- Verification: new `tests/test_native_read_bytes_fast_n284.py` (13 tests: 4
  encoding/boundary, 9 execution, incl. every probe compared with the
  generated-C build where gcc is present); `pytest tests/test_native*.py -q`
  1,183 passed (7 skipped, 2,485 subtests passed; no new failures vs base);
  `tests/test_read_bytes.py` 33 passed unchanged; `scripts/test_native_linux.py`
  ALL NATIVE PROOFS PASS; `scripts/test_native_fuzz.py --cases 250 --seed
  20270103` 250 compared / 0 refused; targeted differential fuzz 2 × 3,624 =
  7,248 compared, 0 mismatches; PR #638 CI checks pass (Full validation run
  `53319786860` success 16m 40s on head `746e6585`). Numbers checked against
  commit `1cf67fb` (PR #638).
- Cumulative: the #638 timing base `main` `197221fe` includes N2.83 (#621,
  `caf5ba2`, an ancestor), so the chunk-read gain is incremental on top of
  N2.83; no chained cumulative claim is made here.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM and one host. QEMU Ring3/kernel boot gates were not run in the PR
  #638 sandbox (CI full-validation ran them; byte-identical target hashes
  cover the codegen boundary). `read_line` truncated/cut scanner and
  `read_arg` are unchanged.

## N2.70–N2.75 — cumulative measurement of the run (2027-01-01)

Status: **a descriptive single-VM comparison of the whole N2.70–N2.75 run
against the tree it started from**, recorded after the PR #500 review asked for
a concise cumulative measurement summary before effort moves elsewhere. It
adds no optimization and changes no slice rule — per-slice evidence stays in
the N2.70–N2.75 sections below and in [N2 backend](N2_NATIVE_BACKEND.md).

### What was compared

- **base** `a041e14` (PR #502, the ENTER-prologue revert — the tree N2.70
  started from) against **current** `073c723` (main at measurement time,
  PR #539).
- Each tree's own `compiler.native_x86.compile_source` compiled the same source
  files: `benchmarks/linux/{fizzbuzz,wordcount,bytes-upper-loop,sieve}.html`
  from the current tree (the first three unchanged since #439; `sieve.html`
  arrived in #503 and the base compiler compiles it too, the source language
  did not change).
- Inputs as in `scripts/benchmark_linux.py`: fizzbuzz 1,000,000 lines (no
  stdin), wordcount 22 MiB generated stdin, sieve n = 100,000,000,
  bytes-upper-loop default.
- Every binary's stdout was checked against the independent Python oracle
  before timing: all four matched, and the stdout sha256 is identical between
  base and current (`fizzbuzz` `95195a65da8d…`, 6,274,073 B;
  `bytes-upper-loop` `72cba03e8ecd…`, 6 B; `wordcount` `ea05fa9a3f08…`, 17 B;
  `sieve` `c3fc390500d8…`, 24 B).

### Method

- Same VM, one session, sequential: Intel Xeon 6975P-C, 2 vCPU, Linux 6.18.67,
  Python 3.13.5, load ~0.82 at start, affinity `[0,1]`.
- 5 alternating warmup rounds, then **101 ABBA-interleaved pairs**; child CPU
  time (`ru_utime + ru_stime` via `wait4`, as in `benchmark_linux._run_quiet`),
  stdout/stderr to `/dev/null`; wall time recorded too.
- `ratio` = current median / base median; `paired` = median of the per-pair
  current/base ratios.
- **A/A control** (the current binary in both slots, same 101-pair protocol):
  ratio 1.0000 and paired 1.0000 on all four workloads.
- **compute-only control**: a scratch xorshift loop (20M iterations, prints one
  value, not committed) where base and current emit a **byte-identical binary**
  (sha256 `835dcc23…`, 308 B `.text`) — a pure noise-floor row.

### Results (child CPU median, ms)

| workload | base `a041e14` median (IQR) | current `073c723` median (IQR) | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `fizzbuzz` (1,000,000 lines) | 6.961 (6.923–7.054) | **6.125** (6.088–6.224) | **0.8799** | 0.8808 |
| `bytes-upper-loop` (64 KiB × 64 rounds) | 3.582 (3.538–3.614) | **3.520** (3.457–3.566) | **0.9827** | 0.9848 |
| `wordcount` (22 MiB stdin) | 43.854 (43.709–44.160) | **18.261** (18.227–18.341) | **0.4164** | 0.4170 |
| `sieve` (n = 100,000,000) | 510.377 (503.815–518.946) | **379.886** (375.796–385.674) | **0.7443** | 0.7444 |
| compute control (20M-iteration xorshift) | 31.751 (31.630–31.997) | 31.810 (31.634–32.245) | 1.0019 | 1.0008 |

- Across the run: `wordcount` **2.40× faster** (0.42×, −58.4 % CPU), `sieve`
  **1.34× faster** (0.74×, −25.6 % CPU), `fizzbuzz` −12.0 % (0.88×),
  `bytes-upper-loop` −1.7 % (0.98×). Wall-time ratios agree
  (0.880 / 0.982 / 0.418 / 0.743 / 1.000).
- `bytes-upper-loop`'s −1.7 % is of the size the identical-binary control shows
  as noise (1.0019), so it is not claimed as a speedup.

### Limits

- **One VM, one host, one session** (Xeon 6975P-C, 2 vCPU): a descriptive
  signal, not a certified benchmark.
- **No GCC reference**: `gcc`, `g++` and `rustc` are not on PATH in this VM
  (`detect_tool` → unavailable), so no GCC ratio is claimed.
- **Absolute values are host-specific and must not be compared with the
  per-slice tables in this document** (those were measured on an EPYC host —
  e.g. N2.75's sieve 230.744 ms there against 379.886 ms here). Only the ratios
  are the claim.
- Not certified: the numbers come from one operator's measurement script and
  session, not from a CI job or a reviewed harness run.

### Size — the honest cost (`.text` / `.data`, bytes)

| item | base `a041e14` | current `073c723` | delta |
| --- | ---: | ---: | ---: |
| `fizzbuzz` | 423 / 43 | 436 / 251 | +13 / +208 |
| `wordcount` | 658 / 63 | 742 / 319 | +84 / +256 |
| `bytes-upper-loop` | 409 / 16 | 404 / 16 | −5 / 0 |
| `sieve` | 1,320 / 139 | 1,243 / 139 | −77 / 0 |
| 14 algorithm programs | 9,064 / 1,894 | 9,394 / 4,294 | +330 / +2,400 |
| 64-program Linux corpus (`examples/**` that compile) | 35,186 / 4,432 | 35,747 / 9,432 | +561 / +5,000 |
| 14 compute kernels (`benchmarks/compute/*.html`, full program) | 4,814 / 131 | 4,814 / 131 | 0 / 0 |

- 31 of the 64 corpus programs changed. The growth is the one deliberate
  speed-for-size trade of the run — N2.70's loop-only two-digit decimal printer
  (12 algorithm programs +28 B `.text` / +200 B `.data` each; 25 corpus
  programs +11..+31 B).
- Net cost ≈ **+1.6 % `.text`** on the 64-program corpus and **+3.6 %** on the
  14 algorithm programs, with the largest single growth in `.data` (+5,000 B).
  The 14 compute kernels are unchanged.

### Correction to the N2.70 size table

The N2.70 table's base column printed `424 / 651 / 410 B` for `a041e14`;
recompiling `a041e14` in this measurement gives **423 / 658 / 409 B**, and the
14-algorithm / 64-program aggregates (9,064 / 35,186) match exactly, so that
row is corrected to `423 / 658 / 409 B` with deltas `+13 / −18 / −5 B`. The old
values match an earlier prototype note rather than the merged revert commit;
the Pre-N2.70 (#502) section's own workload row carried the same old pair and
is corrected in the 2027-01-01 docs sync (after #543; see the † note there).

## N2.75 — absolute-addressed static `.bss` word indexing and shift-base trim (#537, 2027-01-01)

Status: **a Linux-only speedup that also shrinks `sieve` by 14 B of `.text`
and the Linux corpus by 10 B.** Behind the existing `_optimize_operands` gate;
Ring3 and kernel images are byte-identical (164/164 `user`/`kernel` example
hashes). Rule and full evidence:
[N2 backend §82](N2_NATIVE_BACKEND.md#82-n275--absolute-addressed-static-bss-word-indexing-and-shift-base-trim-2027-01-01).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build, 5
warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime`), stdout sha256 identical to the oracle before timing
(`sieve` → `c3fc390500d8…`, `fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` →
`72cba03e8ecd…`, `wordcount` → `ea05fa9a3f08…`, `compute` → `3746beb60a15…`,
identical for both builds, rc=0). Ratio = candidate / base median; paired
median = median of per-pair candidate/base ratios; base = the N2.74 code base
`b76c761` (the later #535 IR-only commit changes no generated bytes).

| workload | base median (IQR) ms | N2.75 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `sieve` (n = 100,000,000) | 268.142 (265.543–274.899) | **230.744** (226.667–236.319) | **0.8605** | 0.8572 |
| `fizzbuzz` (1,000,000 lines) | 5.733 (5.633–5.850) | 5.737 (5.612–5.840) | 1.0007 | 0.9991 |
| `bytes-upper-loop` (64 KiB × 64) | 3.728 (3.634–3.814) | 3.715 (3.606–3.836) | 0.9965 | 0.9907 |
| `wordcount` (22 MiB stdin) | 12.817 (12.620–13.027) | 12.882 (12.668–13.118) | 1.0051 | 1.0064 |
| `compute` control (20M xorshift) | 19.848 (19.493–20.157) | 19.852 (19.585–20.150) | 1.0002 | 0.9974 |

- **`sieve` is 1.16× faster (−13.9 %, 37.4 ms less CPU time; ratio 0.8605,
  paired 0.8572).** A second session (51 pairs) reproduced it: 267.689 →
  228.301 ms, ratio 0.8529, paired 0.8485.
- A base-vs-base self control (31 pairs, sieve) measured ratio 1.0026, paired
  0.9993.
- The `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute` ELF binaries
  are **byte-identical** to the base build, so those rows are noise-floor
  controls only.
- What bought the time: the `sieve` marking loop drops from 15 to 11
  instructions per iteration (index computed straight into R10 with no RAX
  copy, guard on R10, `MOV EAX,1` instead of `PUSH/POP`, one
  `OR [R10*8+abs32],RAX` instead of base LEA + load-form OR + separate store;
  53 → 47 bytes) and the counting loop drops from 16 to 15
  (absolute-addressed load replaces LEA+MOV). Marking and counting loop
  bodies are the only code that differs in `sieve`.
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — 14 B smaller for `sieve`, two algorithm programs 6 B smaller (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `b76c761` | N2.75 (`78dfe62`) | Delta |
| --- | ---: | ---: | ---: |
| `sieve` `.text` / `.data` | 1,257 B / 139 B | **1,243 B / 139 B** | −14 B / 0 |
| `fizzbuzz` `.text` / `.data` | 436 B / 251 B | 436 B / 251 B | 0 (identical binary) |
| `bytes-upper-loop` `.text` / `.data` | 404 B / 16 B | 404 B / 16 B | 0 (identical binary) |
| `wordcount` `.text` / `.data` | 742 B / 319 B | 742 B / 319 B | 0 (identical binary) |
| `compute` control `.text` / `.data` | 292 B / 8 B | 292 B / 8 B | 0 (identical binary) |
| `examples/algorithms/bitset-sieve.html` `.text` | 491 B | 493 B | +2 B |
| `examples/quicksort-input.html` `.text` | 1,833 B | 1,827 B | −6 B |
| `examples/sort-input.html` `.text` | 1,776 B | 1,770 B | −6 B |
| 14 algorithm programs `.text` / `.data` | 9,392 B / 4,294 B | 9,394 B / 4,294 B | +2 B / 0 |
| 64-program Linux corpus `.text` / `.data` | 35,757 B / 9,432 B | **35,747 B / 9,432 B** | −10 B / 0 |
| 14 compute kernels `.text` / `.data` | 4,814 B / 131 B | 4,814 B / 131 B | 0 |

- `sieve` shrinks 14 B (marking loop body −6 B, counting loop −3 B, plus the
  smaller guard/copy offsets elsewhere). Every other corpus program is
  byte-identical except the three named above; the algorithm programs' +2 B
  is the literal shift base on a stack-array bounded shift in
  `examples/algorithms/bitset-sieve.html`; `quicksort-input.html` and
  `sort-input.html` each shrink by 6 B.
- Verification: new `tests/test_native_bss_abs_index_n275.py` (15 tests) and
  updated `tests/test_native_rw_index_n272.py` (12 tests) + `test_native*`
  1,012 tests OK (7 skipped); `scripts/test_native_linux.py` ALL NATIVE PROOFS
  PASS (49 PASS lines); fresh fuzz seeds `20270107`–`20270109` (1000 cases
  each, 0 refused, runtime-fault agreements 227/209/244) PASS; Ring3/kernel
  164/164 hashes identical to `b76c761`; PR #537 CI all required checks pass.
  Sizes above were re-measured in this docs-sync worktree on `46e419b`.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM. The absolute-SIB form relies on the fixed low Linux image address
  (`ELF_BASE = 0x400000`, resolved `.bss` address < 2**31) and is never
  emitted for Ring3/kernel; the shift-base trim covers only `SHL` by a literal
  1..127 with a bounded `x % 64` / `x & 63` leaf count.

## N2.74 — branchless bit-tested counter/accumulator increments (#528, 2026-12-31)

Status: **a Linux-only speedup that costs 6 B of `.text` on `sieve`.** Behind
the existing `_optimize_operands` gate; Ring3 and kernel images are
byte-identical (164/164 `user`/`kernel` example hashes). Rule and full
evidence: [N2 backend §80](N2_NATIVE_BACKEND.md#80-n274--branchless-bit-tested-counteraccumulator-increments-2026-12-31).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build, 5
warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime`), stdout sha256 identical to the oracle before timing
(`sieve` → `c3fc390500d8…`, `fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` →
`72cba03e8ecd…`, `wordcount` → `ea05fa9a3f08…`, `compute` → `3746beb60a15…`,
identical for both builds). Ratio = candidate / base median; paired median =
median of per-pair candidate/base ratios; base = the N2.73 code base `0511564`
(docs-only #525/#526 and the #527 structural split do not touch
`native_x86.py`).

| workload | base median (IQR) ms | N2.74 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `sieve` (n = 100,000,000) | 294.342 (287.935–300.672) | **257.704** (253.390–263.346) | **0.8755** | 0.8796 |
| `fizzbuzz` (1,000,000 lines) | 5.462 (5.401–5.522) | 5.479 (5.398–5.528) | 1.0031 | 1.0017 |
| `bytes-upper-loop` (64 KiB × 64) | 3.589 (3.478–3.729) | 3.568 (3.493–3.677) | 0.9941 | 0.9986 |
| `wordcount` (22 MiB stdin) | 13.620 (13.371–14.106) | 13.739 (13.410–14.354) | 1.0087 | 1.0098 |
| `compute` control (20M xorshift) | 18.855 (18.554–19.139) | 18.821 (18.607–19.130) | 0.9982 | 1.0016 |

- **`sieve` is 1.14× faster (36.6 ms less CPU time, −12.4 %; ratio 0.8755,
  paired 0.8796).** A second session (51 pairs) reproduced it: 288.041 →
  251.981 ms, ratio 0.8748, paired 0.8783.
- A base-vs-base self control (51 pairs, sieve) measured ratio 1.0043, paired
  1.0006.
- The `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute` ELF binaries
  are **byte-identical** to the base build, so those rows are noise-floor
  controls only.
- What bought the time: the sieve counting loop's `<if>` over one bitset bit
  (`<set name="count" value="count + 1"/><set name="sum" value="sum + k"/>`)
  is lowered branchless — the tested low bit becomes a 0/−1 mask in RAX
  (`AND RAX, 1` / `DEC RAX` or `NEG RAX`) and both updates are unconditional
  (`SUB A, RAX` / `AND RAX, V` / `ADD B, RAX`), replacing the data-dependent
  `TEST AL, 1 / JNE / INC / ADD`. The counting loop is the only code that
  differs in `sieve`; its marking loop and the rest of the program are
  unchanged.
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — 6 B larger for `sieve`, every other program identical (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `0511564` | N2.74 (`94d840e`) | Delta |
| --- | ---: | ---: | ---: |
| `sieve` `.text` / `.data` | 1,251 B / 139 B | **1,257 B / 139 B** | +6 B / 0 |
| `fizzbuzz` `.text` / `.data` | 436 B / 251 B | 436 B / 251 B | 0 (identical binary) |
| `bytes-upper-loop` `.text` / `.data` | 404 B / 16 B | 404 B / 16 B | 0 (identical binary) |
| `wordcount` `.text` / `.data` | 742 B / 319 B | 742 B / 319 B | 0 (identical binary) |
| `compute` control `.text` / `.data` | 292 B / 8 B | 292 B / 8 B | 0 (identical binary) |
| 14 algorithm programs `.text` / `.data` | 9,392 B / 4,294 B | 9,392 B / 4,294 B | 0 |
| 64-program Linux corpus `.text` / `.data` | 35,757 B / 9,432 B | 35,757 B / 9,432 B | 0 (every program identical) |
| 14 compute kernels | 1,183 B | 1,183 B | 0 |

- `sieve` pays 6 B of `.text` for the mask sequence (the old
  `TEST AL,1 / JNE / INC / ADD` is 10 B, the new `AND RAX,1 / DEC RAX /
  SUB r14,RAX / AND RAX,r12 / ADD r15,RAX` is 16 B).
- Verification: new `tests/test_native_bit_count_n274.py` (16 tests) +
  `tests/test_native*` 986 tests OK (7 skipped); `scripts/test_native_linux.py`
  ALL NATIVE PROOFS PASS (49 PASS lines); fresh fuzz seeds `20261294`–`20261296`
  (1000 cases each, 0 refused, runtime-fault agreements 230/244/223) PASS;
  Ring3/kernel 164/164 hashes identical to `0511564`; PR #528 CI all required
  checks pass.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM. The lowering covers only the two-assignment `A = A + 1` then
  `B = B + V` shape on a single-bit test; the marking loop, `fizzbuzz`,
  `bytes-upper-loop`, `wordcount` and integer-compute code are unchanged.

## N2.73 — drop the redundant shift-count mask on bounded `u64` shifts (#523, 2026-12-31)

Status: **a Linux-only speedup that also shrinks `sieve` and the one example
using the shape.** Behind the existing `_optimize_operands` gate; Ring3 and
kernel images are byte-identical (164/164 `user`/`kernel` example hashes). Rule
and full evidence: [N2 backend §79](N2_NATIVE_BACKEND.md#79-n273--drop-the-redundant-shift-count-mask-on-bounded-u64-shifts-2026-12-31).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build, 5
warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime`), stdout sha256 identical to the oracle before timing
(`sieve` → `c3fc390500d8…`, `fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` →
`72cba03e8ecd…`, `wordcount` → `ea05fa9a3f08…`, `compute` → `3746beb60a15…`,
identical for both builds). Ratio = candidate / base median; paired median =
median of per-pair candidate/base ratios; base = the #521 compiler tree
`b6b15fa` (#522's diagnostics split does not touch `native_x86.py`).

| workload | base median (IQR) ms | N2.73 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `sieve` (n = 100,000,000) | 292.280 (287.608–297.048) | **285.560** (282.255–290.712) | **0.9770** | 0.9829 |
| `fizzbuzz` (1,000,000 lines) | 5.294 (5.224–5.421) | 5.290 (5.216–5.385) | 0.9992 | 0.9989 |
| `bytes-upper-loop` (64 KiB × 64) | 3.444 (3.364–3.606) | 3.459 (3.372–3.598) | 1.0044 | 1.0038 |
| `wordcount` (22 MiB stdin) | 13.023 (12.636–13.327) | 12.884 (12.633–13.208) | 0.9893 | 0.9961 |
| `compute` control (20M xorshift) | 18.560 (18.305–18.869) | 18.558 (18.226–18.908) | 0.9999 | 0.9967 |

- **`sieve` −6.72 ms (−2.3 % CPU time; ratio 0.9770, paired 0.9829).** Consistent
  with the audit's prototype-B sessions (306.0 → 299.7 ms, ratio 0.977, paired
  −7.2 ms; second session −10.4 ms).
- The `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute` ELF binaries are
  **byte-identical** to the base build, so those rows (including the 0.9893
  wordcount noise draw) are noise-floor controls only.
- What bought the time: `SHL/SHR r64, CL` reads only the low six bits of CL, so
  a bounded 64-bit shift whose count is `x % 64` or `x & 63` loads `x` straight
  into RCX and drops the `AND RCX, 0x3F` mask. A sieve-shaped loop emits
  `MOV RCX, k` / `SHL RAX, CL` instead of `MOV RCX, k` / `AND RCX, 0x3F` /
  `SHL RAX, CL`.
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### Size — smaller for `sieve` and the one example using the shape (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `b6b15fa` | N2.73 (`0511564`) | Delta |
| --- | ---: | ---: | ---: |
| `sieve` `.text` / `.data` | 1,271 B / 139 B | **1,251 B / 139 B** | −20 B / 0 |
| `fizzbuzz` `.text` / `.data` | 436 B / 251 B | 436 B / 251 B | 0 (identical binary) |
| `bytes-upper-loop` `.text` / `.data` | 404 B / 16 B | 404 B / 16 B | 0 (identical binary) |
| `wordcount` `.text` / `.data` | 742 B / 319 B | 742 B / 319 B | 0 (identical binary) |
| `compute` control `.text` / `.data` | 292 B / 8 B | 292 B / 8 B | 0 (identical binary) |
| `examples/algorithms/bitset-sieve.html` `.text` / `.data` | 499 B / 208 B | **491 B / 208 B** | −8 B / 0 |
| 14 algorithm programs `.text` / `.data` | 9,400 B / 4,294 B | **9,392 B / 4,294 B** | −8 B / 0 |
| 64-program Linux corpus `.text` / `.data` | 35,765 B / 9,432 B | **35,757 B / 9,432 B** | −8 B / 0 |
| 14 compute kernels | 1,183 B | **1,183 B** | 0 |

- `sieve` drops three `AND RCX, 0x3F` sites (init, marking, counting loops;
  4 B each) plus 8 B of branch relaxation; `bitset-sieve.html` is the one
  example that uses the shape, and every other program is byte-identical.
- Verification: new `tests/test_native_shift_mask_n273.py` (16 tests) +
  `tests/test_native*` 970 tests OK (7 skipped); `scripts/test_native_linux.py`
  ALL NATIVE PROOFS PASS; fresh fuzz seeds `20261291`–`20261293` (1000 cases
  each, 0 refused, runtime-fault agreements 220/219/228) PASS; Ring3/kernel
  164/164 hashes identical to `b6b15fa`; PR #523 CI all required checks pass.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM. The optimization only covers bounded 64-bit `x % 64` / `x & 63`
  shift counts on a non-forwarded leaf, so `fizzbuzz`, `bytes-upper-loop`,
  `wordcount` and integer-compute code are unchanged.

## N2.72 — one-index memory-operand read-modify-write for static `.bss` word arrays (#516, 2026-12-31)

Status: **a Linux-only speedup that also shrinks the one program using it —
the next measured bottleneck after N2.71 was the `sieve` marking loop
(`#503`), which evaluated and bounds-guarded the same computed array index
twice per step.** Behind the existing `_optimize_operands` gate; Ring3 and
kernel images are byte-identical (164/164 `user`/`kernel` example hashes).
Rule and full evidence: [N2 backend §76](N2_NATIVE_BACKEND.md#76-n272--one-index-memory-operand-read-modify-write-for-static-bss-word-arrays-2026-12-31).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build,
5 warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime`), stdout sha256 identical to the oracle before timing
(`sieve`, `fizzbuzz`, `bytes-upper-loop`, `wordcount`), self-vs-self control
on this VM (base vs base, 51 pairs): 1.0003 for `sieve` (paired 0.9941) and
1.0010 for `fizzbuzz`. Ratio = candidate / base pooled median (`n=101`),
paired median = median of per-pair ratios; base = the N2.71 compiler tree
`086636c` (the #515 merge `9b316e8` does not touch `native_x86.py`).

| workload | base median (IQR) ms | N2.72 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `sieve` (n = 100,000,000) | 373.387 (367.134–379.134) | **302.179** (298.058–307.576) | **0.8093** | 0.8129 |
| `fizzbuzz` (1,000,000 lines) | 5.231 (5.187–5.306) | 5.243 (5.170–5.282) | 1.0023 | 0.9983 |
| `bytes-upper-loop` (64 KiB × 64) | 3.340 (3.280–3.448) | 3.359 (3.274–3.465) | 1.0057 | 1.0062 |
| `wordcount` (22 MiB stdin) | 12.498 (12.309–12.795) | 12.494 (12.309–12.712) | 0.9997 | 0.9999 |
| `compute` control (20M xorshift) | 18.519 (18.340–18.737) | 18.589 (18.361–18.848) | 1.0038 | 1.0015 |

- `sieve` is **1.24× faster** (19 % less CPU time); an independent second
  session (51 pairs) reproduced it: 357.591 → 289.304 ms, ratio 0.8090,
  paired 0.8088.
- The `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute` ELF binaries
  are **byte-identical** to the base build, so their rows are noise-floor
  controls only. The absolute base numbers come from a different session than
  the N2.71 table below (`wordcount` 12.498 ms here vs 12.706 ms there), so
  compare ratios within one session only.
- Loop attribution on scratch variants of `sieve` (median of 9): marking phase
  267.7 → 198.8 ms (**−25.7 %**, the new path); counting phase 50.9 → 51.3 ms
  (unchanged, noise).
- What bought the time: `<store name="composite" index="m / 64"
  value="composite[m / 64] | (1 << (m % 64))"/>` on a static `.bss` word
  array now evaluates and guards the index **once**
  (`CMP RAX, length` / `JAE fault_array_bounds`), keeps it in a reserved
  scratch register (R10, then R9/R11/R8/RSI/RDI) and combines the element with
  one memory-operand ALU instruction `OR RAX, [RCX + R10*8]`
  (`alu_r64_indexed_base`) followed by the store — 16 instructions per marking
  step instead of 24 (the old path re-ran the index computation, guard,
  `PUSH`/`POP` and `LEA`). Shapes that do not match (load on the right of
  SUB, mismatching index, multiply, any call, small stack arrays, `.data`
  read-only arrays, by-reference arrays) keep the general path.

### Size — smaller for the program that uses it (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `086636c` | N2.72 (`a45e4ec`) | Delta |
| --- | ---: | ---: | ---: |
| `sieve` `.text` / `.data` | 1,303 B / 139 B | **1,271 B / 139 B** | −32 B / 0 |
| `fizzbuzz` `.text` / `.data` | 436 B / 251 B | 436 B / 251 B | 0 (identical binary) |
| `bytes-upper-loop` `.text` / `.data` | 404 B / 16 B | 404 B / 16 B | 0 (identical binary) |
| `wordcount` `.text` / `.data` | 742 B / 319 B | 742 B / 319 B | 0 (identical binary) |
| `compute` control `.text` / `.data` | 292 B / 8 B | 292 B / 8 B | 0 (identical binary) |
| 14 algorithm programs `.text` / `.data` | 9,400 B / 4,294 B | **9,400 B / 4,294 B** | 0 |
| 64-program Linux corpus `.text` / `.data` | 35,765 B / 9,432 B | **35,765 B / 9,432 B** | 0 |
| 14 compute kernels | 1,183 B | **1,183 B** | 0 |

- No example currently uses the shape, so no other program pays for the code;
  `sieve` shrinks because the removed duplicate index computation, guard,
  `PUSH`/`POP` and `LEA` outweigh the extra `MOV R10,RAX`.
- Verification: new `tests/test_native_rw_index_n272.py` (12 tests) +
  `tests/test_native*` 926 tests OK (7 skipped); `scripts/test_native_linux.py`
  ALL NATIVE PROOFS PASS (49 PASS lines); fuzz PASS on seeds 20261261 (500),
  20261262 (300), 20261263 (400); Ring3/kernel 164 hashes identical;
  `check_docs.py` OK.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM. The counting phase of `sieve`, the two-digit print helper,
  `fizzbuzz`, `bytes-upper-loop` and integer-compute code are untouched by
  this slice.

## N2.71 — register-resident `<read mode="word">` table scanner (#513, 2026-12-31)

Status: **a Linux-only speed-for-size trade behind the existing
`_optimize_operands` gate — the measured bottleneck after N2.70 was the
per-byte `stdin_getc` call in `<read mode="word">`.** Ring3 and kernel images
are byte-identical (164/164 `user`/`kernel` example hashes) and never emit the
scanner or the table. Rule and full evidence: [N2 backend §75](N2_NATIVE_BACKEND.md#75-n271--register-resident-table-word-scanner-for-read-modeword-2026-12-31).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build,
5 warmups + 101 ABBA-interleaved paired trials, child CPU time
(`ru_utime + ru_stime`), stdout sha256 identical to the oracle (`wordcount`
22 MiB input), self-vs-self control 0.995–1.003 (±0.5 % noise). Ratio =
candidate / base pooled median (`n=101`); base = `24aa512` (N2.70 compiler
tree).

| workload | base median (IQR) ms | N2.71 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `wordcount` (22 MiB stdin) | 35.346 (34.991–35.874) | **12.706** (12.463–13.021) | **0.3595** | 0.3589 |
| `fizzbuzz` (1,000,000 lines) | 5.301 (5.216–5.376) | 5.294 (5.203–5.404) | 0.9987 | 0.9992 |
| `bytes-upper-loop` (64 KiB × 64) | 3.515 (3.445–3.603) | 3.492 (3.433–3.584) | 0.9935 | 0.9944 |
| `compute` control (20M xorshift) | 18.671 (18.423–19.069) | 18.773 (18.464–19.034) | 1.0055 | 0.9999 |

- `wordcount` is **2.78× faster** (64 % less CPU time); an independent second
  session on another 22 MiB input reproduced it (35.369 → 12.710 ms, ratio
  0.3594, paired 0.3595).
- The `fizzbuzz`, `bytes-upper-loop` and `compute` ELF binaries are
  byte-identical to the base build, so those rows are noise-floor controls
  only; this slice changes no code they contain. The absolute base numbers
  come from a different session than the N2.70 table above (`wordcount`
  42.073 ms there vs 35.346 ms here), so compare ratios within one session
  only.
- What bought the time: `read_word` keeps the stdin cursor (`RSI`), end
  (`RDX`), buffer (`RDI`) and capacity (`RCX`) in registers for the whole
  call and classifies every byte through one 256-entry `.data` table
  (`INPUT_WORD_TABLE`, `CMP byte [r11+rax], 0` via the new
  `cmp_byte_base_index_imm8`) — 10 instructions per content byte, no `CALL`
  and no `.bss` access (before: 23 instructions including `CALL stdin_getc`
  and two pointer-memory round trips per byte). `stdin_getc` still refills
  the 64 KiB buffer (flushing buffered stdout first) and reports EOF through
  two cold stubs that write the cursor back on entry and reload state on
  return, so a following line/word read continues where the scanner stopped.

### Size — the honest cost (`.text` bytes; `.data` noted separately)

| Workload / corpus | Base `24aa512` | N2.71 (`086636c`) | Delta |
| --- | ---: | ---: | ---: |
| `wordcount` `.text` / `.data` | 640 B / 63 B | **742 B / 319 B** | +102 B / +256 B |
| `fizzbuzz` `.text` / `.data` | 436 B / 251 B | 436 B / 251 B | 0 (identical binary) |
| `bytes-upper-loop` `.text` / `.data` | 404 B / 16 B | 404 B / 16 B | 0 (identical binary) |
| `compute` control `.text` / `.data` | 292 B / 8 B | 292 B / 8 B | 0 (identical binary) |
| 14 algorithm programs `.text` / `.data` | 9,400 B / 4,294 B | **9,400 B / 4,294 B** | 0 |
| 64-program Linux corpus `.text` / `.data` | 35,765 B / 9,432 B | **35,765 B / 9,432 B** | 0 |
| 14 compute kernels | 1,183 B | **1,183 B** | 0 |

- Only programs that emit `read_word` pay: inside `wordcount` the helper grows
  from 135 B to ~244 B (inline scan loop + two duplicated cold refill stubs)
  and adds the 256 B table (4 cache lines). No example uses `mode="word"`, so
  the algorithm, corpus and compute-kernel totals are unchanged.
- Verification: new `tests/test_native_word_scan_n271.py` (12 tests) +
  updated `HotPathTrimN270Tests`; `test_native*` 914 tests OK (7 skipped);
  `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS (49 PASS lines); fuzz
  PASS on seeds 20261241 (500) and 20261242 (300); Ring3/kernel 164 hashes
  identical; `check_docs.py` OK.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM. `fizzbuzz`, `bytes-upper-loop` and the integer-compute code are
  untouched by this slice.

## Whole-process Linux harness: child peak RSS and HTMLK compile time (#544, 2027-01-01)

Status: **the harness now records the child's peak resident memory and the
HTMLK compile stage separately, alongside wall time, child CPU and `.text`; no
compiler change and no timing claim.** `scripts/benchmark_linux.py` adds
`peak_rss` (KiB) and `compile_ns` (ns) per backend and workload and the JSON
report moves to **schema 2** (fields added only; every schema-1 field keeps its
name and meaning). This is the first runtime-RAM figure in the ledger and the
first time the HTMLK compile stage is separated from the whole build — the two
runtime/build costs engineering requirement 5 asks to track separately from
code size, CPU time and tail latency.

- `compile_ns` is the HTMLK compile stage alone: `compile_source(text)` for
  `direct`, the generated-C step `compile_html(text, target="linux")` for
  `gcc`, and `null` for `g++`/`rustc` (their committed independent sources have
  no HTMLK compile stage). `build_ns` keeps its whole-build meaning; the `gcc`
  build now includes the HTML→C translation, which the README wording already
  implied but the harness did not measure.
- `peak_rss` is the child's peak resident set in KiB — the highest `VmHWM` read
  from `/proc/<pid>/status` while the process runs, sampled in **untimed probe
  runs** (`RSS_PROBES` = 3 fresh processes per backend and workload, after every
  timed trial so sampling cannot perturb wall or child CPU) and reported as
  median, min, max and all samples; a program that ends before the first sample
  is re-run (up to `RSS_PROBE_ATTEMPTS` = 3), and when no sample lands `peak_rss`
  is `null` with `peak_rss_unavailable` saying why. A sample counts only once
  `/proc/<pid>/status` shows the target program's own name, because before
  `exec` the child shares the harness's mm and reports the harness's resident
  set (measured: 247 such samples, up to ~20 MB). `wait4`'s `ru_maxrss` is
  deliberately not used: Linux carries a forked child's high-water RSS from its
  parent, so a 2,392-byte static ELF reported ≈60 MB (the harness's own resident
  set), and the kernel's batched per-CPU RSS counters read 0 for a process with
  only a few dozen page faults (measured: 0 KiB for four of the five fixtures,
  12,160 KiB for `sieve`). A value sampled only up to the last read before exit
  is a lower bound on the true peak.
- `tests/test_benchmark_linux.py` adds presence/unit/positivity checks for the
  two fields, a 4 MiB ceiling test that catches parent-RSS contamination (probe
  repeated 10 times) and a fail-closed probe test (exit 3 / timeout) — 22 tests
  OK (1 skipped: needs a reference toolchain).

Measured (descriptive, one VM: shared Xeon 6975P-C host, `taskset -c 0`,
21 trials, 3 warmups, ABBA, Linux 6.18.67, Python 3.13.5; `direct` backend):

| workload | peak RSS median | compile median | build median | wall median | child CPU median | `.text` / image |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `tiny-cpu` (`--aa`, limit 5,000,000) | 20 KiB | 14.795 ms | 14.973 ms | 108.007 ms | 108.294 ms | 1,607 B / 2,392 B |
| `bytes-upper-loop` | 80 KiB | 3.004 ms | 3.085 ms | 3.478 ms | 3.455 ms | 404 B / 808 B |
| `fizzbuzz` | 80 KiB | 2.022 ms | 2.104 ms | 6.102 ms | 6.074 ms | 436 B / 1,075 B |
| `wordcount` | 80 KiB | 2.461 ms | 2.608 ms | 18.244 ms | 18.202 ms | 742 B / 1,447 B |
| `sieve` | 12,224 KiB | 10.481 ms | 10.615 ms | 378.061 ms | 377.966 ms | 1,243 B / 1,771 B |

- `tiny-cpu` `--aa` (the A/A noise floor, both arms the same direct binary):
  wall ratio 1.000, child CPU ratio 0.997.
- `gcc`, `g++` and `rustc` are `unavailable` on that host for every workload
  (`<tool> not found on PATH`), so no reference peak RSS, compile time or ratio
  is recorded here.
- What the numbers say: peak RSS separates the workloads by their static
  footprint — the 0.8–2.4 KiB direct images sit at the 20–80 KiB floor of
  process startup, while `sieve`'s 1,562,501-word `.bss` bitset shows up as
  12,224 KiB (≈11.9 MiB) — and HTMLK compilation of these fixtures is
  2–15 ms, under a tenth of the `tiny-cpu` run time.
- Not claimed: these are single-VM descriptive observations, not a timing or
  memory promise. Peak RSS is a sampled resident-set high-water mark, not
  allocated bytes, and it varies with page-cache state, ASLR/code layout and
  kernel accounting; no threshold is asserted in CI.

## Whole-process Linux harness: the tiny-cpu workload fixture (2027-01-01)

Status: **a fifth whole-process Linux benchmark fixture — a real program (a
bounded virtual CPU interpreter) rather than a synthetic loop; no compiler
change and no timing claim.** `benchmarks/linux/tiny-cpu.html` interprets the
eight-opcode ISA of `examples/algorithms/tiny-cpu.html` over a fixed ten-word
guest program that sums 1..limit; stdin is `fuel limit` (the interpreter step
budget and the guest loop count, both runtime values, so no reference compiler
can fold the answer) and stdout is 23 integers — guest status, fetched step
count, program counter, four registers and sixteen memory cells (92 B at the
default limit 5,000,000). `scripts/benchmark_linux.py` adds the `tiny-cpu`
workload, `tiny_cpu_input(limit)`, `tiny_cpu_fuel(limit)` (`4 * limit + 16`),
a step-by-step Python interpreter oracle, `--tiny-cpu-limit` (1..10,000,000,
default 5,000,000), parameter validation and a `tiny_cpu_limit` report field;
`benchmarks/linux/README.md` documents the fixture and its input formula.

- `tests/test_benchmark_linux.py` adds pinned oracle values (limit 1/3/1000),
  a fuel-bound case, generator determinism/bounds, bad-input rejection,
  parameter bounds and a real direct-backend run at limit 1000 — 19 tests OK
  (1 skipped locally without a reference toolchain).
- The PR body records one descriptive observation (shared Xeon 6975P-C host,
  `taskset -c 0`, 21 trials, 3 warmups, ABBA, `--aa`, default limit
  5,000,000): direct wall 108.582 ms / child CPU 108.790 ms (min–max
  105.466–119.955 / 105.415–119.851 ms), A/A wall ratio 1.002 and CPU 1.004;
  gcc, g++ and rustc unavailable (no compiler on that host). It is not a
  ledger entry, no timing threshold is asserted in CI, and no timing claim is
  made here.
- Local measure on `91c18e8`: `tiny-cpu` `.text` 1,607 B, direct image
  2,392 B.

## Whole-process Linux harness: the sieve workload fixture (#503, 2026-12-31)

Status: **a fourth whole-process Linux benchmark fixture — an
algorithm-centred, compute-heavy workload; no compiler change and no timing
claim.** `benchmarks/linux/sieve.html` runs an Eratosthenes sieve (bitset in
a 1,562,501-word `u64` array) over 2..n for the decimal limit `n` read from
stdin at run time and prints the prime count and the prime sum (24 B output
at n=100,000,000); `sieve.cpp` and `sieve.rs` are independent C++20 / Rust
references. `scripts/benchmark_linux.py` adds the `sieve` workload,
`sieve_input(n)`, a Python bytearray-slice oracle, `--sieve-n`
(2..100,000,000, default 100,000,000), parameter validation and a `sieve_n`
report field; `benchmarks/linux/README.md` documents the fixture.

- `tests/test_benchmark_linux.py` adds pinned oracle values
  (n=100/1000/10000), generator determinism/bounds, bad-input rejection,
  parameter bounds and a real direct-backend run at n=10000 — 16 tests OK
  (1 skipped locally without a reference toolchain).
- The PR body records one descriptive observation (shared Xeon 6975P host,
  `taskset -c 0`, 9 trials, 2 warmups, ABBA, `--aa`, n=100,000,000): direct
  wall 983.0 ms / child CPU 640.4 ms, gcc `-O2` 753.5 / 489.1 ms, g++ `-O2`
  743.4 / 481.9 ms (direct/reference CPU 1.31× gcc, 1.33× g++; A/A CPU ratio
  1.039, wall 1.174 on the shared host; rustc unavailable). It is not a
  ledger entry, no timing threshold is asserted in CI, and no timing claim
  is made here.
- Local measure on `086636c` (this docs sync): `sieve` `.text` 1,303 B,
  `.data` 139 B.

## N2.70 — hot-path codegen trims and the #500 for-index alias fix (#510, 2026-12-31)

Status: **Linux-only codegen trims behind the existing `_optimize_operands`
gate, plus the P1 `#500` for-index alias write fix — the first slice with a
deliberate, measured size-for-speed trade.** Ring3 and kernel images are
byte-identical (164/164 `user`/`kernel` example hashes). Rule and full
evidence: [N2 backend §74](N2_NATIVE_BACKEND.md#74-n270--hot-path-codegen-trims-and-the-500-for-index-alias-fix-2026-12-31).

### Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build,
5 warmups + 101 ABBA-interleaved trials, child CPU time
(`getrusage(RUSAGE_CHILDREN)`), stdout sha256 identical to the oracle,
self-vs-self control 0.999–1.006 (±0.5 % noise). Ratio = candidate / base
pooled-median (`n=101`).

| workload | base median (IQR) ms | N2.70 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `fizzbuzz` (1,000,000 lines) | 6.628 (6.567–6.722) | **5.690** (5.625–5.792) | **0.8585** | 0.8568 |
| `bytes-upper-loop` (64 KiB × 64 rounds) | 3.731 (3.666–3.836) | **3.670** (3.584–3.802) | **0.9837** | 0.9875 |
| `wordcount` (22 MiB stdin) | 43.201 (42.098–44.044) | **42.073** (39.050–44.017) | **0.9739** | 0.9552 |
| `compute` control (20M-iteration xorshift loop) | 19.781 (19.502–20.034) | 19.814 (19.538–20.057) | 1.0017 | 1.0012 |

- Output-heavy numeric printing (`fizzbuzz`, 1,000,000 lines) is ~14 % faster
  with non-overlapping IQRs; an independent earlier session with the same
  build gave 0.8515 / 0.8533. `bytes-upper-loop` ~1.3–1.6 % faster;
  `wordcount` ~2.6–4.5 % faster (its IQR is wider; 101 paired trials); the
  compute-only control is unchanged.
- `wordcount`'s gain is within a noisier IQR; the paired median (0.955) and
  two independent sessions agree in direction (0.94–0.97). No GCC ratio is
  claimed (`benchmarks/linux/*.cpp` use iostream/endl; fizzbuzz 65.8 ms).
- What bought the time: magic-modulo zero tests (`(x % d) == 0` → one
  `CMP RAX, RDX`), a reloaded leaf dividend in magic remainders, direct
  indexed `bytes` RMW, stdin/`<input>` helper folds, and a **loop-only**
  two-digit decimal printer (two digits per multiply-high, 100-entry `.data`
  pair table) for programs that print a value inside a loop. The `#500` fix
  (audit Bug 1, P1) counts `<read count>`/`<input ok>`/bytes `<let count>`
  writes when deciding the zero-based `<for>` index alias.

### Size — the honest cost (`.text` bytes; `.data` noted separately)

| Corpus | Base `a041e14` (#502 post-revert) | N2.70 (`24aa512`) | Delta |
| --- | ---: | ---: | ---: |
| Benchmark workloads (fizzbuzz / wordcount / bytes-upper-loop) | 423 / 658 / 409 B† | **436 / 640 / 404 B** | +13 / −18 / −5 B |
| 14 algorithm programs `.text` | 9,064 B | **9,400 B** | +336 B (+3.7 %) |
| 14 algorithm programs `.data` | 1,894 B | **4,294 B** | +2,400 B |
| 64-program Linux corpus `.text` | 35,186 B | **35,765 B** | +579 B |
| 64-program Linux corpus `.data` | 4,432 B | **9,432 B** | +5,000 B |
| 14 compute kernels | 1,183 B | **1,183 B** | 0 |

- 12 of 14 algorithm programs take the loop-only two-digit printer: **+28 B
  `.text` / +200 B net `.data` each** (200-byte table, `/10` reciprocal word
  swapped for `/100`); `crc32` (362 B) and `monte-carlo-pi` (870 B) are
  unchanged. Across the 64-program corpus, 25 loop-printing programs net
  +11..+31 B, 6 shrink (`input-ok-flag` −32, `primes-input` −15,
  `read-line-words-upper` −11, `read-lines-count` −11, `bytes-buffer` −3,
  `division-kernel` −3) and 33 are unchanged.
- Programs that print values only outside loops keep the smaller one-digit
  helper and pay no table; Ring3 and kernel keep the one-digit helper.
- Verification: new `HotPathTrimN270Tests` (11 tests) + 4 for-index regression
  tests; `test_native*` 902 tests OK (7 skipped); `scripts/test_native_linux.py`
  ALL NATIVE PROOFS PASS; fuzz PASS on seeds 20261233/20261234/20261214;
  Ring3/kernel 164 hashes identical; `check_docs.py` OK.
- Not claimed: no GCC ratio, no cross-host or kernel/Ring3 timing; the timing
  is one VM.

† The base column was corrected from the earlier `424 / 651 / 410 B` to the
`a041e14` re-measurement (`423 / 658 / 409 B`, deltas `+13 / −18 / −5 B`); see
[N2.70–N2.75 cumulative measurement](#n270n275--cumulative-measurement-of-the-run-2027-01-01).

## Pre-N2.70 baseline — ENTER frame prologue reverted after a timing check (#502, 2026-12-31)

Status: **a revert of one N2.68 change after a direct execution-time check; the
rest of N2.68 and all of N2.69 stay.** `_Assembler.enter_frame` emits
`PUSH RBP; MOV RBP, RSP; ADD RSP, -N` again instead of `ENTER imm16, 0`.
Linux-only, behind the existing `_optimize_operands` gate, so Ring3 and kernel
images stay byte-identical. Rule and full evidence: [N2 backend §73](N2_NATIVE_BACKEND.md#73-revert--the-enter-frame-prologue-is-three-instructions-again-2026-12-31).

### Timing check (same VM, one host)

Method (PR #502 body, [N2 §73.1](N2_NATIVE_BACKEND.md#731-timing-measurement-same-vm-one-host)):
the three `benchmarks/linux` programs built with
`compiler.native_x86.compile_source`, 5 warmups + 101 ABBA-interleaved trials
per pair, child CPU time (`getrusage(RUSAGE_CHILDREN)`), stdout hash identical
to the oracle, self-vs-self control ratio 1.00. This is a single-VM signal,
not a certified benchmark; the repo harness `scripts/benchmark_linux.py` was
not used for the cross-commit comparison.

| pair | fizzbuzz | wordcount (22 MiB stdin) | bytes-upper-loop |
| --- | ---: | ---: | ---: |
| N2.66 → N2.67 (`910501e` → `af5623e`) | 0.99× | 0.99× | 0.99× |
| N2.67 → N2.68 (`af5623e` → `38f865f`, ENTER) | **1.17–1.19×** | **1.06–1.08×** | 1.00–1.03× |
| N2.68 (`38f865f`) → ENTER reverted (all sites) | **0.89×** | **0.90×** | 1.06× |

- Base `c203e6e` (N2.69) → PR #502: fizzbuzz child CPU **−16.6 %** (wall
  −22.9 %), wordcount 22 MiB stdin CPU **−12.0 %** (wall −31.0 %),
  bytes-upper-loop +4.2 %, compute-heavy 20M loop +0.11 % (unchanged).
- The ENTER cost shows on programs that call helpers often (`print_u64`,
  `stdin_getc`), not on tight loops (20M-iteration compute loop 1.00× across
  N2.67 → N2.68 and after the revert).
- Reverting only the helper-site ENTER recovers it; reverting only the codegen
  frame sites does not (1.00× / 0.99×).
- The PR method line names `917613f` as N2.69; `917613f` is the N2.68 docs-sync
  merge (same compiler tree as `38f865f`, merged before N2.69's code commit
  `c203e6e`), so the 1.00 / 1.01 / 0.96 row recorded against it is a
  same-code control rather than an N2.68 → N2.69 comparison. It does not
  affect the ENTER revert signal.

### Size cost of the revert (baseline the N2.70 slice started from)

| Corpus | N2.69 (before #502) | After #502 (`a041e14`) | Delta |
| --- | ---: | ---: | ---: |
| 14 algorithm programs `.text` | 2,662 insns / 8,888 B | **2,738 insns / 9,064 B** | +76 insns / +176 B |
| 14 compute kernels | 371 insns / 1,157 B | **381 insns / 1,183 B** | +10 / +26 |
| 64-program Linux corpus `.text` | 34,552 B | **35,186 B** | +634 B (62/64 larger, 2 unchanged) |
| Linux workloads (fizzbuzz / wordcount / bytes-upper-loop) | 415 / 643 / 405 B † | 423 / 658 / 409 B | +8 / +15 / +4 B |

`.data` stays 1,894 B (14 algorithm programs) and 4,432 B (Linux corpus);
runtime bounds guards stay 2; Ring3 and kernel images are byte-identical (164
`user`/`kernel` hashes unchanged). This post-revert tree was the starting
baseline for the N2.70 slice (recorded above). Not claimed: any speedup
beyond the measured ratios above; the measurement is one VM, and the other
N2.68 changes (32-bit helper encodings, `out_bytes` tail jump, merged literal
prints) are untouched. Verification: `test_native*` 887 tests OK (1 skipped),
`scripts/test_native_linux.py` ALL NATIVE PROOFS PASS, fuzz 200 cases PASS,
`check_docs.py` OK.

† Corrected in the 2027-01-01 docs sync (after #543): the row printed
`416 / 644 / 406 B` → `424 / 651 / 410 B` (`+8 / +7 / +4 B`). Re-measured with
`len(compiler.native_x86.compile_source(source).text)` on the same three
`benchmarks/linux` programs: N2.69 (`c203e6e`; the pre-#502 tree `0c45568`
gives the same) **415 / 643 / 405 B** → #502 (`a041e14`) **423 / 658 / 409 B**,
deltas `+8 / +15 / +4 B`. The old pair came from the earlier prototype note
that also produced the N2.70 table's `424 / 651 / 410 B` base column (corrected
in PR #542); the `a041e14` column now agrees with that re-measurement, and the
aggregate rows above (9,064 B / 35,186 B) already matched it.

## N2.69 — a zero-based `<for>` index shares the counter slot, print helpers swap with XCHG and tail-jump (2026-12-31)

Status: **a Linux-only N2 code-size slice behind the existing
`_optimize_operands` gate; no timing claim** (size baseline superseded by
[#502 above](#pre-n270-baseline--enter-frame-prologue-reverted-after-a-timing-check-502-2026-12-31):
after the ENTER revert the 14 algorithm programs are 2,738 insns / 9,064 B and
the 64-program corpus is 35,186 B). Three codegen trims:

- Zero-based `<for>` index alias (`_Frame.repeat_index_aliases`,
  `_repeat_index_written`): a `<for>` index that starts at 0, is not
  register-homed and is never stored to in the body gets no slot of its own.
  `slots[index.id]` names the loop's hidden counter temp slot instead, and the
  loop head's per-iteration copy (`MOV RAX,[counter]; ADD RAX,first;
  MOV [index],RAX`) disappears.
- Print helper entry `XCHG`: `_emit_print_u64_raw`, `_emit_print_u64`,
  `_emit_eprint_u64_raw` and `_emit_eprint_u64` begin with `XCHG RAX, RDI`
  (2 B, `REX.W 90+rd`) instead of `MOV RAX, RDI` (3 B); RDI is dead after entry
  and `XCHG` changes no flag.
- Helper tail jumps: `print_i64(_raw)` ends with `LEAVE; JMP print_u64(_raw)`,
  `eprint_i64(_raw)` with `LEAVE; JMP eprint_u64(_raw)` and `eprint_u64(_raw)`
  with `LEAVE; JMP write_fd`, replacing `CALL H; LEAVE; RET`.

14 algorithm programs `.text` 8,952 → **8,888 B** (−64 B, −0.71 %),
2,670 → **2,662** instructions (−8, −0.30 %), `.data` 1,894 B unchanged.
Whole Linux corpus (64 Linux-compiled programs) `.text` 34,704 → **34,552 B**
(−152 B, −0.44 %), 61/64 smaller, `.data` 4,432 B unchanged. 14 compute
kernels unchanged at 371 instructions / 1,157 B. Runtime bounds guards stay 2;
Ring3 and kernel images 0 changes (164 `user`/`kernel` hashes identical).
Verification: new `RepeatIndexAliasAndHelperTrimN269Tests` (4 tests);
`test_native*` 887 tests OK (1 skipped); `scripts/test_native_linux.py`
ALL NATIVE PROOFS PASS; fuzz 200 cases PASS; `check_docs.py` OK.

## N2.68 — ENTER frame prologues, 32-bit helper encodings, an out_bytes tail jump and merged literal prints (2026-12-31)

Status: **a Linux-only N2 code-size slice behind the existing
`_optimize_operands` gate; no timing claim** (its `ENTER` frame prologue was
reverted by #502 above; the other three changes remain). Four codegen trims:

- `ENTER imm16, 0` frame prologue (`_Assembler.enter_frame`): a frame of
  0 < size <= 0xFFFF uses one `ENTER imm16, 0` (`C8 iw 00`, 4 B) instead of
  `PUSH RBP; MOV RBP, RSP; ADD RSP, -N` (8 B with an imm8 reservation, 11 B
  with imm32). Applied to the entry, framed function and framed helper
  prologues; a zero-size frame and a frame above 0xFFFF keep the old form.
  `ENTER` with nesting level 0 does the same push/mov/sub, changes no flags
  and still pairs with `LEAVE; RET`.
- 32-bit helper encodings: `cmp_r32_imm` (`83 /7 ib` for a small immediate,
  `81 /7 id` otherwise), `mov_store_rip_bss_imm8` (`C6 05 disp32 ib`, 7 B) and
  `mov_store_rip_bss32` (`89 05 disp32`, 6 B) — used on the `write_fd` failure
  path (32-bit fd compare, one-byte stdout error-word store) and the
  `flush_stdout` count clear.
- `out_bytes` tail jump: the direct path of `out_bytes` ends with
  `JMP write_fd` instead of `CALL write_fd; RET` (`out_bytes` has no frame
  and returns nothing).
- Adjacent literal stdout `<print>` merge (`_emit_print_text_run`): two or
  more consecutive stdout `PrintTextIR` statements in one statement list
  append their payloads to one `_data_blob` and reach it with one `out_bytes`
  call; the byte stream and `.data` total are unchanged.

14 algorithm programs `.text` 9,238 → **8,952 B** (−286 B, −3.10 %),
2,786 → **2,670** instructions (−116, −4.16 %), `.data` 1,894 B unchanged.
Whole Linux corpus (64 Linux-compiled programs) `.text` 35,758 → **34,704 B**
(−1,054 B, −2.95 %), 64/64 smaller, `.data` 4,432 B unchanged. 14 compute
kernels 381 instructions / 1,183 B → **371 / 1,157 B** (−10 / −26). Runtime
bounds guards stay 2; Ring3 and kernel images 0 changes (164 `user`/`kernel`
hashes identical). Verification: new `PrologueAndHelperTrimN268Tests`
(5 tests) plus 4 updated assertions; `test_native*` 883 tests OK (1 skipped);
`scripts/test_native_linux.py` ALL NATIVE PROOFS PASS; fuzz 200 cases PASS;
`check_docs.py` OK.

## N2.67 — loop-head test bounds, in-place BSS count add and loop counter INC/DEC (2026-12-31)

Status: **a Linux-only N2 code-size slice behind the existing
`_optimize_operands` gate; no timing claim**. One range-analysis extension
and three small codegen trims:

- Loop-head test range facts (`_head_test_facts`, `_expr_read_bindings`): at a
  loop head the loop test now contributes its range fact for a binding the
  loop writes, as long as the other side of the test reads no binding the loop
  writes. `while i > 0` with `i ∈ (0,8)` now yields `i ∈ (1,8)` through
  `_lower_bound_fact`; `sort-search` and `min-heap` drop 15 of the 17
  remaining runtime bounds guards (`min-heap` 11, `sort-search` 4; the two
  left need element-level content reasoning).
- In-place `.bss` count add (`alu_store_rip_bss`): the `out_bytes` append path
  adds the copied length straight into the `.bss` count with
  `ADD qword [RIP+disp32], RCX` (7 B) before `REP MOVSB` instead of
  `ADD R8, RCX; REP MOVSB; MOV [RIP+disp32], R8` — −3 B and −1 instruction per
  program.
- Loop counter INC/DEC in memory (`_emit_repeat`, `_emit_while`): a frame-slot
  loop counter advances with `INC/DEC qword [rbp+disp]` (4 B) instead of
  `ADD qword [rbp+disp], ±1` (5 B) — 6 sites (`monte-carlo-pi` 2,
  `xoshiro256` 4).
- `delta == 1` conditional increment: the branchless
  `<if test="CMP"><set name="x" value="x + 1"/></if>` adds the 0/1 spare
  register directly (`ADD dst, spare`, 3 B) instead of `LEA dst, [dst+spare*1]`
  (4–5 B) — `xoshiro256` 1 site.

14 algorithm programs `.text` 9,535 → **9,238 B** (−297 B, −3.11 %),
2,864 → **2,786** instructions (−78, −2.72 %), `.data` 1,932 → **1,894 B**
(−38 B); `min-heap` 727 → 558 B, `sort-search` 563 → 479 B. Runtime bounds
guards 17 → 2 (remaining: `graph-bfs` 1, `rle-roundtrip` 1). Whole Linux
corpus (63 Linux-compiled programs) `.text` 35,828 → **35,378 B** (−450 B,
−1.26 %), `.data` 4,431 → **4,393 B** (−38 B). 14 compute kernels 381
instructions / 1,183 B unchanged; Ring3 and kernel images 0 changes (162
`user`/`kernel` hashes identical). Verification: new
`LoopHeadTestBoundsAndTrimN267Tests` (6 tests); `test_native*` 878 tests OK
(1 skipped); `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS; fuzz
200 cases PASS; `check_docs.py` OK.

## N2.66 — store RCX-index fold skips literals that materialise into RCX (2026-12-31)

Status: **a correctness fix, not a code-size slice; no size or timing claim**.
The rule lives in `compiler/native_x86.py` (`_rcx_free_literal`). The N2.48
indexed-store fast path keeps a plain-slot array index in `RCX` while it
evaluates the stored value, which is safe only when that lowering leaves `RCX`
alone. `_rcx_free_value` accepted `Var/Field ± LiteralIR` for any literal,
but a literal in `2**31 .. 2**32-1` (like `4294967295`) has neither a
sign-extending imm32 nor a RIP-relative `.data` word: `_emit_right_operand`
materialised it with `MOV ECX, imm32`, overwriting the index and turning the
store into a wild write (`SIGBUS`, exit −7, found by the round-4 fuzzer,
seed `202612338` case `760`). `_rcx_free_literal` now accepts a literal only
when it is a sign-extended imm32, a RIP `.data` literal where
`_allow_rip_literal()` is true, or pooled in a constant home other than
`RAX`; otherwise `_emit_store` takes the existing PUSH/POP path.

Static size is unchanged by the fix: 14 algorithm programs `.text` 9,535 B,
63-program Linux corpus `.text` 35,828 B and `.data` 4,431 B — identical
before and after; Ring3 and kernel images 0 changes. Verification:
`tests/test_native_store_rcx_clobber.py` (12 tests); `test_native*` 872
tests OK (7 skipped); `scripts/test_native_linux.py` `ALL NATIVE PROOFS
PASS`; fuzz seed `202612338` × 1,000 cases PASS (0 mismatches); `check_docs.py`
OK.

## N2.65 — byte-width TEST, PUSH/POP slot stores, digit XCHG and shared input failure tails (2026-12-31)

Status: **a Linux-only N2 code-size slice behind the existing
`_compact_immediates` gate, measured in static bytes and instructions; no
timing claim**. Rule, exactness argument and verification:
[N2 backend §69](N2_NATIVE_BACKEND.md). Ring3 and kernel emission is
byte-identical. The rule lives in `compiler/native_x86.py`.

Five Linux-only encoding changes: `TEST r/m64, imm32` with a mask in `0..255`
becomes byte-width `TEST r/m8, imm8` (`A8 imm8` 2 B on `RAX`, 4 B on a high
register, instead of 7 B `F7 /0`) because every caller reads only ZF; a small
literal slot store in `-128..127` becomes `PUSH imm8; POP qword [rbp+disp]`
(5 B disp8 / 8 B disp32 instead of 8/11 B); the BSS stdout-error marker store
is `PUSH 1; POP qword [RIP+disp32]` and its load is 32-bit
(`mov_load_rip_bss32`, 6 B instead of 7 B); the decimal print helpers swap the
quotient into RAX with the 2-byte accumulator `XCHG RAX, RDX` (`REX.W 92`) and
multiply from RAX (`IMUL rdx, rax, -10`); and the Linux `<input>` parser shares
one failure stub per distinct fault helper instead of a 22-byte inline block at
every failure site.

14 algorithm programs `.text` before -> after:

| workload | bytes | instructions | stack operands |
| --- | ---: | ---: | ---: |
| bitset-sieve | 497 -> **479** (−18) | 152 -> 154 (+2) | 19 -> 19 |
| crc32 | 378 -> **370** (−8) | 116 -> 117 (+1) | 13 -> 13 |
| fibonacci | 411 -> **400** (−11) | 126 -> 128 (+2) | 17 -> 17 |
| graph-bfs | 504 -> **494** (−10) | 150 -> 151 (+1) | 21 -> 21 |
| hash-table | 589 -> **572** (−17) | 162 -> 167 (+5) | 38 -> 38 |
| memory-pool | 723 -> **709** (−14) | 191 -> 195 (+4) | 52 -> 52 |
| min-heap | 732 -> **727** (−5) | 193 -> 194 (+1) | 38 -> 38 |
| monte-carlo-pi | 925 -> **910** (−15) | 266 -> 269 (+3) | 65 -> 65 |
| ring-buffer | 472 -> **458** (−14) | 138 -> 142 (+4) | 23 -> 23 |
| rle-roundtrip | 593 -> **585** (−8) | 168 -> 170 (+2) | 29 -> 29 |
| rule30 | 903 -> **892** (−11) | 264 -> 266 (+2) | 50 -> 50 |
| sort-search | 568 -> **563** (−5) | 169 -> 170 (+1) | 35 -> 35 |
| tiny-cpu | 862 -> **828** (−34) | 232 -> 241 (+9) | 57 -> 57 |
| xoshiro256 | 1,571 -> **1,548** (−23) | 412 -> 418 (+6) | 117 -> 117 |
| **14 algorithm programs** | **9,728 -> 9,535 (−193)** | **2,739 -> 2,782 (+43)** | **574 -> 574 (0)** |

All 14 algorithm programs keep identical stdout/stderr and exit status before
vs after (sha256 match). The static instruction count rises by 43 because each
small slot store is two instructions (`PUSH` + `POP`) instead of one; `.text`
is 193 B smaller. No timing claim.

Whole Linux corpus (`examples/**`, 63 Linux-compiled programs): `.text`
**37,348 -> 35,828 B (−1,520 B, −4.07%)**, 63/63 programs smaller, none larger;
`.data` **4,431 B unchanged**. Largest reductions:
`examples/input-ok-flag.html` 2,173 -> 1,817 (−356),
`examples/primes-input.html` 1,357 -> 1,167 (−190),
`examples/primes-list.html` 1,343 -> 1,153 (−190),
`examples/quicksort-input.html` 2,008 -> 1,834 (−174),
`examples/sort-input.html` 1,949 -> 1,775 (−174),
`examples/algorithms/tiny-cpu.html` 862 -> 828 (−34),
`examples/algorithms/xoshiro256.html` 1,571 -> 1,548 (−23).

14 compute kernels (`benchmark_compute.function_bytes`): all 14 extractable,
total **1,195 -> 1,183 B (−12 B)** — `branch` 54 -> 51, `compound` 89 -> 80,
the other 12 unchanged (`mix` 87, `array` 89, `calls` 61, `phases` 199,
`dead-stores` 34, `loop-constants` 55, `invariant-prefix` 57, `local-cse` 45,
`constant-branch` 31, `dyn-array` 173, `noninline` 61, `stream` 160). Ring3
HKEX: 0 changed; kernel object: 0 changed (all 81 example keys hash-identical
for `user` and `kernel` targets). Tests: new
`tests/test_native_n265_encodings.py` (16 tests, 14 subtests), updated
`tests/test_native_literal_array.py`, `tests/test_native_perf_n2.py`,
`tests/test_native_small_immediates.py` and `tests/test_native_x86_n29.py`;
`pytest -q tests/test_native_*.py` 844 passed, 1 skipped, 1,795 subtests
passed; `scripts/test_native_linux.py` `ALL NATIVE PROOFS PASS`; fuzz seeds
`20261214` and `20261215` (600 cases each) PASS; dependent modules 71 passed,
8 skipped plus target parity 44 passed, 3 skipped; `check_docs.py` OK.

## N2.64 — compact small immediate moves and print digit step (2026-12-31)

Status: **a Linux-only N2 code-size slice behind the existing
`_compact_immediates` gate, measured in static bytes and instructions; no
timing claim**. Rule, exactness argument and verification:
[N2 backend §68](N2_NATIVE_BACKEND.md). Ring3 and kernel emission is
byte-identical. The rule lives in `compiler/native_x86.py`.

On the Linux optimize path a small immediate in `-128..127` is now
materialised with `PUSH imm8; POP r64` (3 B for a low register, 4 B with REX)
instead of `MOV r32, imm32` (5/6 B) for non-negative values or `REX.W C7 /0`
(7 B) for negative ones. `PUSH imm8` sign-extends to 64 bits and both
instructions leave the flags untouched; `RSP` is never the destination, a
32-bit move of a negative value keeps its zero-extending `MOV`, and values
outside the range keep their existing forms. The decimal print helpers
(`print_u64`, `print_u64_raw`, `eprint_u64`, `eprint_u64_raw`) keep the
original digit in `RCX` and compute `x + (-10*q) + '0'` with one
`IMUL rdx, rdx, -10` and one `LEA rcx, [rcx+rdx+0x30]` (plus
`MOV [rsi], cl`), replacing the R9 `IMUL 10` + `SUB` + `ADD` sequence:
2 B and 1 instruction shorter per digit.

14 algorithm programs `.text` before -> after:

| workload | bytes | instructions | stack operands |
| --- | ---: | ---: | ---: |
| bitset-sieve | 510 -> **497** (−13) | 148 -> 152 (+4) | 19 -> 19 |
| crc32 | 389 -> **378** (−11) | 113 -> 116 (+3) | 13 -> 13 |
| fibonacci | 430 -> **411** (−19) | 119 -> 126 (+7) | 17 -> 17 |
| graph-bfs | 525 -> **504** (−21) | 142 -> 150 (+8) | 21 -> 21 |
| hash-table | 608 -> **589** (−19) | 155 -> 162 (+7) | 38 -> 38 |
| memory-pool | 740 -> **723** (−17) | 185 -> 191 (+6) | 52 -> 52 |
| min-heap | 579 -> **566** (−13) | 149 -> 153 (+4) | 38 -> 38 |
| monte-carlo-pi | 950 -> **925** (−25) | 256 -> 266 (+10) | 65 -> 65 |
| ring-buffer | 483 -> **472** (−11) | 135 -> 138 (+3) | 23 -> 23 |
| rle-roundtrip | 618 -> **593** (−25) | 158 -> 168 (+10) | 29 -> 29 |
| rule30 | 944 -> **903** (−41) | 246 -> 264 (+18) | 50 -> 50 |
| sort-search | 502 -> **487** (−15) | 142 -> 147 (+5) | 35 -> 35 |
| tiny-cpu | 879 -> **862** (−17) | 226 -> 232 (+6) | 57 -> 57 |
| xoshiro256 | 1,618 -> **1,571** (−47) | 391 -> 412 (+21) | 117 -> 117 |
| **14 algorithm programs** | **9,775 -> 9,481 (−294)** | **2,565 -> 2,677 (+112)** | **574 -> 574 (0)** |

All 14 algorithm programs keep identical stdout/stderr and exit status before
vs after (sha256 match). The static instruction count rises by 112 because
each compact immediate is two instructions (`PUSH` + `POP`) instead of one;
`.text` is 294 B smaller. Process-launch timings on the 14 algorithms are
unchanged within noise (medians ~60–100 ms, launch dominated), so this is a
code-size slice with no timing claim.

Whole Linux corpus (`examples/**`, 63 Linux-compiled programs): `.text`
**38,594 -> 37,101 B (−1,493 B)**, 63/63 programs smaller, none larger;
`.data` **4,393 B unchanged**. Largest reductions: `examples/input-ok-flag.html`
2,236 -> 2,173 (−63), `examples/quicksort-input.html` 2,069 -> 2,008 (−61),
`examples/sort-input.html` 2,002 -> 1,949 (−53), `examples/primes-input.html`
1,406 -> 1,357 (−49), `examples/primes-list.html` 1,392 -> 1,343 (−49),
`examples/algorithms/xoshiro256.html` 1,618 -> 1,571 (−47).

14 compute kernels (`benchmark_compute.function_bytes`): all 14 extractable
and smaller, total **1,241 -> 1,195 B (−46 B)** — `mix` 89 -> 87, `branch`
56 -> 54, `array` 91 -> 89, `calls` 63 -> 61, `compound` 91 -> 89, `phases`
215 -> 199, `dead-stores` 36 -> 34, `loop-constants` 59 -> 55,
`invariant-prefix` 59 -> 57, `local-cse` 47 -> 45, `constant-branch` 33 -> 31,
`dyn-array` 177 -> 173, `noninline` 63 -> 61, `stream` 162 -> 160. Ring3 HKEX:
0 changed; kernel object: 0 changed (all 81 example keys hash-identical for
`user` and `kernel` targets). Tests: new
`tests/test_native_small_immediates.py` (15 tests), updated
`tests/test_native_backend.py`, `tests/test_native_branch_relaxation.py`,
`tests/test_native_literal_array.py`, `tests/test_native_nested_let_homes.py`
and `tests/test_native_perf_n2.py`; `test_native_*` 810 tests OK (1 skipped),
`scripts/test_native_linux.py` `ALL NATIVE PROOFS PASS`, fuzz PASS (600
cases × 2 seeds), dependent modules 80 tests OK (3 skipped),
`check_docs.py` OK.

## N2.63 — name MOVABS-only literals through `.data` words in entry and helpers (2026-12-31)

Status: **a Linux-only N2 code-size slice behind the existing `_optimize_operands`
gate, measured in static bytes and instructions; no timing claim**. Rule,
exactness argument and verification: [N2 backend §67](N2_NATIVE_BACKEND.md).
Ring3 and kernel emission is byte-identical. The rule lives in
`compiler/native_x86.py`.

On the Linux optimize path a 64-bit literal whose only immediate form is the
ten-byte `MOVABS` (below `-2**31` or at/above `2**32`) is now named by its
pooled `.data` word in entry and runtime-helper code: a seven-byte
`MOV r64, [RIP+disp32]` load, a seven-byte ALU/CMP memory operand
(`alu_r64_rip`, `03/0B/23/2B/33/3B`) or an eight-byte `IMUL`
(`imul_r64_rip`, `REX.W 0F AF /r`). Values in `0 .. 2**32-1` keep the 5/6-byte
`MOV r32, imm32` and `-2**31 .. 2**31-1` the 7-byte `C7 /0` form; a
register-homed pooled constant still wins over memory. Function bodies
(`<function>`) keep `MOVABS` because the compute-kernel extraction
(`benchmark_compute.function_bytes`) accepts no data fixup inside its function
region (N2.55); entry code, runtime helpers and pure helpers inlined into the
entry follow the `.data` rule.

14 algorithm programs `.text` before -> after: only four changed.

| workload | bytes | instructions | stack operands |
| --- | ---: | ---: | ---: |
| memory-pool | 743 -> **740** (−3) | 185 -> 185 | 52 -> 52 |
| monte-carlo-pi | 974 -> **950** (−24) | 260 -> **256** (−4) | 65 -> 65 |
| rule30 | 950 -> **944** (−6) | 246 -> 246 | 50 -> 50 |
| xoshiro256 | 1,642 -> **1,618** (−24) | 395 -> **391** (−4) | 117 -> 117 |
| **14 algorithm programs** | **9,832 -> 9,775 (−57)** | **2,573 -> 2,565 (−8)** | **574 -> 574 (0)** |

The other ten of the 14 are byte-identical (`bitset-sieve` 510, `crc32` 389,
`fibonacci` 430, `graph-bfs` 525, `hash-table` 608, `min-heap` 579,
`ring-buffer` 483, `rle-roundtrip` 618, `sort-search` 502, `tiny-cpu` 879).
All 14 produce byte-identical stdout/stderr and exit status before vs after
(sha256 match). The eight remaining `movabs` in `xoshiro256`/`monte-carlo-pi`
are inside the `splitmix64_mix` and `popcount64` function bodies, which keep
`MOVABS`.

Whole Linux corpus (`examples/**`, 81 sources: 63 compile on Linux): `.text`
**38,828 -> 38,594 B (−234 B)**, 18 programs shrink, none grows; `.data`
**4,121 -> 4,393 B (+272 B)** — one 8-byte word per distinct pooled literal.
The 14 compute kernels are unchanged (`scripts/bench_disasm.py` identical for
every backend and metric: `mix` 89, `branch` 56, `array` 91, `calls` 63,
`compound` 91, `phases` 215, `dead-stores` 36, `loop-constants` 59,
`invariant-prefix` 59, `local-cse` 47, `constant-branch` 33, `dyn-array` 177,
`noninline` 63, `stream` 162; `benchmark_compute.function_bytes` accepts all
14). Ring3 HKEX: 0 changed; kernel object: 0 changed. Tests: new
`tests/test_native_wide_literal_memory.py` (12 tests), updated
`tests/test_native_perf_n2.py` and `tests/test_native_register_updates.py`;
`test_native_*` 787 tests OK (1 skipped), `scripts/test_native_linux.py`
`ALL NATIVE PROOFS PASS`, fuzz PASS (600 cases × 2 seeds + 100 cases seed
20261216), dependent modules 315 tests OK, `check_docs.py` OK.

## N2.62 — loop-body and branch-body scalar lets take leftover registers (2026-12-30)

Status: **a Linux-only N2 code-size slice behind the existing
`_optimize_operands` / `register_locals` gate, measured in static bytes and
instructions; no timing claim**. Rule, exactness argument and verification:
[N2 backend §66](N2_NATIVE_BACKEND.md). Ring3 and kernel emission is
byte-identical. The rule lives in `compiler/native_x86.py`.

`_nested_let_homes` runs in `_make_frame` after top-level scalars, array
elements, loop counters, pooled constants and array views are placed, and
chooses only registers none of them took (`occupied`). Statements are numbered
in pre-order; a nested scalar binding's weighted read interval starts at its
declaration and ends at the last read/write, and intervals are coloured in
weighted-read order so the two arms of an `<if>` can reuse one leftover
register. A binding declared before a loop and reached inside it is extended to
the loop's last position (back edge); a binding declared inside the loop body is
re-created each iteration and keeps its within-iteration interval. Bindings
with fewer than two weighted reads, bodies with no leftover register,
Ring3/kernel (`register_locals=False`) and non-scalar types keep their slots.
The same slice fixes the memory-homed scalar shift path: literal `<< 0` / `>> 0`
treat 0 as a no-op and `>= 64` as clearing the slot (previously
`NativeBackendError: invalid immediate shift count`), matching the
register-home branch and the generated-C backend.

Compute kernels (`scripts/bench_disasm.py`, exact extracted function bytes):
only `local-cse` and `dyn-array` changed; the other 12 workloads are
byte-for-byte identical (sha256 prefixes match), so their timing cannot differ.

| workload | bytes | instructions | stack operands | oracle parity |
| --- | ---: | ---: | ---: | --- |
| local-cse | 63 -> **47** (−16) | 20 -> **15** (−5) | 7 -> **0** | identical checksum |
| dyn-array | 183 -> **177** (−6) | 47 -> **46** (−1) | 12 -> **9** | identical checksum |

`local-cse` now has no frame at all (`frame.size == 0`, frameless leaf); both
loop-body lets (`a`, `b`) are in leftover caller-saved registers `R10`/`R11`
while `v` stays `R8` and the counter `R9`. `dyn-array`'s nested `t` moves to
`R11` (no store/2 loads per iteration). Wall time is unchanged within noise
(this host hides the removed store-forwarding chain; this slice is a code-size
win, not a timing claim): `local-cse` direct 3.803 -> 3.869 ms (IQR 0.101 ->
0.125), gcc 3.796 -> 3.847, direct/gcc 1.002 -> 1.006; `dyn-array` 11.244 ->
11.535 ms (IQR 0.431 -> 0.407), gcc 11.672 -> 11.974, ratio 0.963 both sides
(`benchmarks/compute/measure.py --calls 50000 --trials 21 --workload <w>`,
`taskset -c 0`, ABBA x2 = 42 samples/backend/side; reference backends drifted
+1.3 %/+2.6 % in the same blocks).

14 algorithm programs `.text`: **2,618 instructions / 10,032 bytes / 646 stack
refs → 2,573 / 9,832 B / 574 (−45 insns, −200 B, −72 stack refs)**. Changed:
`bitset-sieve` 527 -> 510, `graph-bfs` 537 -> 525, `hash-table` 639 -> 608,
`min-heap` 613 -> 579, `sort-search` 540 -> 502, `tiny-cpu` 947 -> 879; the
other eight are unchanged (`crc32` 389, `fibonacci` 430, `memory-pool` 743,
`monte-carlo-pi` 974, `ring-buffer` 483, `rle-roundtrip` 618, `rule30` 950,
`xoshiro256` 1,642). All 14 outputs are byte-identical before vs after (rc 0,
sha256 match). Whole Linux corpus (`examples/**`, 81 sources: 63
Linux-compiled): `.text` total **39,054 -> 38,828 B (−226 B)**; `.data`
unchanged for every program. 12 programs shrink: the six above plus
`primes-input` 1,433 -> 1,430, `primes-list` 1,419 -> 1,416,
`quicksort-input` 2,093 -> 2,090, `read-arg-upper` 598 -> 593,
`read-line-words-upper` 946 -> 939, `scoped-functions-kernel` 400 -> 395.
Ring3 HKEX: 29 compiled images, 0 changed; kernel object: 23 compiled images, 0
changed. Tests: new `tests/test_native_nested_let_homes.py` (12 tests), new
`test_memory_homed_shift_by_zero_and_overshift` in
`tests/test_native_register_updates.py`, 4 updated fixtures;
`test_native_*` 769 tests OK (1 skipped), `scripts/test_native_linux.py` PASS,
`tests.test_target_parity` 31 OK, algorithm/benchmark suites 94 OK (1 skipped),
`check_docs.py` OK. Post-merge fuzz re-verification at `7d9067a` (5 seeds ×
1,000: `202612301` and `202612306`–`202612309`): 5,000 / 5,000 compared, 0
refused, 824 runtime faults agreed, 0 mismatches, 5/5 PASS.

## N2.61 — pure let-temporary helpers inline and unreachable inlined functions are dropped (2026-12-30)

Status: **a Linux-only N2 slice behind the existing `_optimize_operands`
gate, measured on the `noninline` and `calls` compute
kernels and static disassembly; a descriptive shared-host observation, not a
general throughput claim**. Rule, exactness argument and verification: [N2
backend §65](N2_NATIVE_BACKEND.md). Ring3 and kernel emission is byte-identical.

`_small_inline_expression` accepts a callee body of zero or more scalar `<let>`
bindings followed by the single `<return>` when every local's value is a pure
expression and the binding is read exactly once in a later value or in the
returned expression; each local value is substituted into the returned
expression (so no work is duplicated) before the existing 12-node non-faulting
whitelist checks the expanded tree. A local read zero or two-plus times, a
faulting value (division, checked access, call), or a non-`<let>` statement
falls back to a normal call; actual arguments are still evaluated once in
source order. `_live_language_functions` stops emitting a Linux function that
has no remaining non-inlined call site (fully inlined or never called); a
function with any non-inlined call site (a call-bearing argument, >4
parameters, recursion, or a larger body) keeps its standalone copy.

`noninline` and `calls` before vs after (local
`benchmarks/compute/measure.py`, 50,000 calls, `taskset -c 0`, ABBA, 21
trials/block x 2 blocks = 42 samples/backend/side):

| workload | metric | before | after |
| --- | --- | ---: | ---: |
| noninline | direct wall median (IQR) | 3.815 ms (0.212) | **3.351 ms (0.232), −12.2 %** |
| noninline | gcc / g++ / rustc median | 3.318 / 3.822 / 3.839 ms | 3.346 / 3.905 / 3.912 ms (reference code unchanged) |
| noninline | direct function bytes / instructions | 82 B / 30 | **63 B / 21** |
| noninline | direct stack operands / calls | 4 / 1 | **0 / 0** |
| noninline | checksum | 14315735986755901996 | 14315735986755901996 |
| calls | direct wall median (IQR) | 3.360 ms (0.109) | 3.276 ms (0.127), within reference drift |
| calls | gcc / g++ / rustc median | 3.340 / 3.340 / 3.336 ms | 3.287 / 3.295 / 3.289 ms |
| calls | direct function bytes / instructions | 87 B / 27 | **63 B / 21** |
| calls | checksum | 14315735986755901996 | 14315735986755901996 |

`noninline` direct/gcc was 3.815/3.318 = 1.150 before and 3.351/3.346 = 1.001
after; both workloads now compile to the same 63-byte, 21-instruction inlined
`mix` (sha256 prefix `bb81e7f89916`). Only `calls` and `noninline` changed in
static disassembly; the other 12 of 14 compute workloads are byte-for-byte
identical, so their timing deltas are shared-host noise, and all 14 kept
identical checksums matching the Python oracle. Whole Linux image `.text` (all
examples/algorithms): **10,252 -> 10,032 B (−220 B)** — `monte-carlo-pi`
1,070 -> 974, `rule30` 978 -> 950, `xoshiro256` 1,738 -> 1,642; all 14 compute
images 5,251 -> 5,208 B (−43 B). Tests: new
`tests/test_native_inline_locals.py` (17 tests), 4 updated fixtures,
`test_native_*` 756 tests OK (1 skipped), `test_benchmark_compute` +
`test_benchmark_disasm` 11 OK, `test_target_parity` 31 OK, `scripts` tests 93
OK, `scripts/test_native_linux.py` `ALL NATIVE PROOFS PASS`,
`scripts/test_native_fuzz.py --cases 600 --seed 20261214` / `20261215` PASS
(434 / 430 compared programs matched the C backend).

## N2.60 — SSE2 16-byte `PSADBW` byte-sum reduction for counted `<bytes>` loops (2026-12-30)

Status: **a Linux-only N2 slice behind the existing `_optimize_operands` gate,
measured on the `stream` compute workload and static disassembly; a descriptive
shared-host observation, not a general throughput claim**. Ring3 and kernel
emission is unchanged (`<bytes>` is already refused there). The rule lives in
`compiler/native_x86.py`; the encodings and plan detection are pinned by
`tests/test_native_sse2_bytes.py` (12 tests) and `tests/test_native_perf_n2.py`.
Rule and verification: [N2 backend §64](N2_NATIVE_BACKEND.md).

A counted `<while test="k < B" max=...>` (or an unbounded Linux
`<while test="k < B">`) whose compile-time entry index is `start < B` and
whose body is exactly, in this order, `acc = acc + buf[k]` and `k = k + 1`
(operands in either order, `acc` a 64-bit `u64`/`i64` binding, `k` a `u64`
index, `buf` a local fixed-length `<bytes>` buffer whose load is already
bounds-proven and unguarded) is emitted as a baseline SSE2 16-byte reduction
instead of the scalar unroll. An indexed `<for>` whose whole body is the
single accumulation `acc = acc + buf[j]` (count >= 16) gets the same plan,
including a nonzero `from` and the from-zero alias-homed index.

The vector loop is baseline SSE2 only: `PXOR` zero, then per 16 bytes
`MOVDQU` + `PSADBW` against the zero vector + `PADDQ` over the two 64-bit
lanes, with `ADD`/`CMP`/`JB` control, then a horizontal `MOVQ` + `PSRLDQ` +
`MOVQ` + `ADD` and one 64-bit add into the accumulator. The remaining
`count % 16` elements (1-15) run through the original statements in a
bottom-tested scalar tail; no tail is emitted for a multiple of 16. No AVX or
SSE4 instruction is used, and `XMM0`-`XMM2` are caller-saved with no generated
helper touching them. Wrapping and aliasing stay exact: the body has no
store, the buffer is a local stack block, the load is bounds-proven,
`start + count <= length <= 65536`, so the vector total is at most
`255 * count` and no lane wraps; the single final 64-bit add equals the
scalar wrapping adds for unsigned and signed two's-complement accumulators.

`stream` before vs after (`benchmarks/compute/measure.py --workload stream`,
50,000 calls, 9 trials, one local shared host; reference code unchanged):

| Metric | Before | After |
| --- | ---: | ---: |
| direct wall median (IQR) | 121.825 ms (2.050) | 32.589 ms (0.674), −73.2 % (3.74× faster; 1.80× faster than gcc) |
| gcc / g++ / rustc wall median | 60.327 / 59.610 / 68.923 ms | 58.629 / 58.943 / 67.871 ms |
| direct function bytes | 171 B | 162 B |
| direct static instructions | 42 | 41 (loads 8 → 5, memory operands 10 → 7, stack operands 11 → 8, jmp 0) |
| inner sum loop | 3.5 instructions per byte (4× scalar unroll) | 0.375 instructions per byte (6 per 16 bytes) |
| dynamic instructions per call | ~37.9k | ~12.4k (−67 %) |
| gcc / g++ / rustc function bytes | 331 / 330 / 779 B | 331 / 330 / 779 B |

Static disassembly (`scripts/bench_disasm.py`, all 14 compute workloads
before vs after): only `stream` direct changed; every other workload and
backend is identical. Tests: new `tests/test_native_sse2_bytes.py` (12 tests:
exact encodings, plan detection and rejections, odd lengths 1-1025 against the
oracle, nonzero start, `<for>` from 0 and offset, wrapping, no AVX/SSE4
opcodes), two updated N2.59 stream assertions, `tests.test_native_perf_n2`
(239 tests), `tests.test_benchmark_compute`, `tests.test_benchmark_disasm`,
all `tests/test_native_*.py` modules, `scripts/test_native_linux.py` PASS, and
`scripts/test_native_fuzz.py --cases 600 --seed 20261214` / `20261215` PASS
(434 / 430 compared programs matched the C backend). Not claimed: a general
throughput or cross-host figure; the numbers are one kernel on one shared host
with shared-machine load and no clock isolation. Scope is counted `<bytes>`
sum loops only.

## N2.59 — direct `<bytes>` addressing, nested-`<repeat>` rotation, in-place `<set>` and tiny loop unroll (2026-12-30)

Status: **a Linux-only N2 slice behind the existing `_optimize_operands` gate,
measured on the `stream` compute workload and static disassembly; a descriptive
shared-host observation**. Ring3 and kernel emission is unchanged. The rule
lives in `compiler/native_x86.py`; tests are in `tests/test_native_perf_n2.py`
(`BytesStreamAndTinyLoopUnrollN259Tests`, 6 new tests). Rule and verification:
[N2 backend §63](N2_NATIVE_BACKEND.md).

Four Linux-only changes: a `<bytes>` load or store whose index is in a register
(or already in RAX) uses one `[rbp + index + disp]` SIB operand instead of a
`LEA` into RAX/RCX followed by the access; `_redundant_loop_counters` scans
positive `<repeat>` bodies once with only the facts that survive each
iteration, so a provably-entered counted `<while>` inside a repeat rotates to
the N2.58 bottom test (head compare/branch and unconditional `JMP` removed);
`<set>` of the form `x = x op <expression>` evaluates the right side into RAX
with any RAX-forwarding fact intact and applies the result to the home in
place (trailing `MOV home, RAX` removed); and a branch-free counted loop body
of at most 12 estimated IR nodes (plain `let`/`set`/`store` only) unrolls 4×
or 2× when the trip count is exactly divisible.

`stream` before vs after (`benchmarks/compute/measure.py --workload stream`,
50,000 calls, 9 trials, one local shared host):

| Metric | Before | After |
| --- | ---: | ---: |
| direct wall median (IQR) | 135.058 ms (3.950) | 125.053 ms (4.225), −7.4 % |
| direct function bytes | 135 B | 171 B (the unroll duplicates the body) |
| direct static insns / jmp | 37 / 1 | 42 / 0 |
| dynamic instructions per call | ~75.8k | ~37.9k (−50 %) |
| inner sum loop | 8 instructions per byte | 3.5 instructions per byte |
| gcc / g++ / rustc wall median | 60.874 / 60.167 / 69.795 ms | 62.102 / 60.834 / 70.472 ms (reference code unchanged) |

Same-harness sanity checks (before → after, direct): `dyn-array` 11.018 →
10.839 ms, 184 → 183 B (loads 11 → 10); `array` 3.818 → 3.732 ms, 91 → 91 B;
`mix` 9.765 → 9.709 ms, 89 → 89 B. Static disassembly: only `stream` direct and
`dyn-array` direct changed. The scalar loop reached scalar-gcc parity (gcc
`-O2 -fno-tree-vectorize` ~124 ms in a side harness); the remaining gap to
gcc (~62 ms) was gcc's SSE2 vectorization of the byte-sum loop, which N2.60
adds (above; N2.60's own before-run measured 121.825 ms for `stream`). Tests:
`tests.test_native_perf_n2`, `tests.test_benchmark_compute`,
`tests.test_benchmark_disasm`, all `tests/test_native_*.py` modules,
`tests.test_target_parity`, `scripts/test_native_linux.py` PASS,
`scripts/test_native_fuzz.py --cases 600 --seed 20261214` / `20261215` PASS
(434 / 430 compared programs matched the C backend).

## N2.58 — bare constant bounds fold into loop tests, provably-entered count-up `<while>` loops test at the bottom, and one-LEA buffer addressing (2026-12-30)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §62](N2_NATIVE_BACKEND.md). Everything
stays under the Linux `_optimize_operands` path, so Ring3 and kernel artifacts
stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 256 / 879 | 256 / 879 | 0 / 0 |
| 14 algorithm programs (`.text`) | 2,875 / 10,380 | 2,829 / 10,254 | −46 / −126 (−1.60 % insns, −1.21 % B) |
| 11 compute programs (whole images) | 1,169 / 3,959 | 1,158 / 3,948 | −11 / −11 |

Three Linux-only trims: a bare loop-invariant constant whose binding is a
signed-`imm32` constant folds into a test compare (`v < length` becomes
`CMP R12, 9`; `<while test=...>` uses the same facts; masked `TEST` shapes
unchanged), and an unread binding's store disappears; a provably-entered
count-up `<while v < B max=M>` (unsigned `<`, constant entry value below the
bound, single unconditional `v = v + 1`, no `continue`) tests at the bottom
(body then `CMP; Jcc head`, one instruction and one 2-byte `JMP` fewer per
loop); and `out_bytes` adds its buffered count to the buffer address with one
`LEA RDI, [R8 + addr32]` instead of `MOV EDI, addr` + `ADD RDI, R8`. Per
program (instructions / bytes): `bitset-sieve` 154/528 → 152/528, `crc32`
119/400 → 115/389, `fibonacci` 124/436 → 121/431, `graph-bfs` 151/538 →
150/537, `hash-table` 179/653 → 175/639, `memory-pool` 208/757 → 204/743,
`min-heap` 175/624 → 171/613, `monte-carlo-pi` 303/1,071 → 302/1,070,
`ring-buffer` 145/497 → 141/483, `rle-roundtrip` 175/629 → 171/618, `rule30`
273/1,001 → 267/978, `sort-search` 157/555 → 151/540, `tiny-cpu` 259/952 →
257/947, `xoshiro256` 453/1,739 → 452/1,738. `.data` stays 1,854 B
(algorithms) / 88 B (compute), runtime bounds-check sites stay 2. Tests:
`test_native*` 721 tests OK (1 skipped; new `LoopTestFoldAndRotateN258Tests`,
7), `scripts/test_native_linux.py` PASS, `scripts/test_native_fuzz.py` PASS
(857 cases), `scripts/test_native_frame_order.py` PASS (200 cases); Ring3 and
kernel images byte-identical over 160 corpus keys. No timing claim.

## Compute kernels: guarded array, non-inlined call and bytes streaming (PR #443, 2026-12-30)

Status: **workload and harness extension only; no compiler change and no
timing claim**. CI checks extraction and correctness only; any local timing in
the N2.59 and N2.60 entries above is a descriptive shared-host observation.
Details and the guarded-extraction rule: [compute benchmarks](../benchmarks/compute/README.md).

`benchmarks/compute/` grew from 11 to 14 fixed workloads, each with an
independent C++20 and Rust reference and a Python oracle: `dyn-array`
(64-entry `u64` fill, then 64 data-dependent indexed load/store rounds whose
wrap is outside the interval proof, so both dynamic accesses keep their
runtime bounds guard `CMP/JAE` to `fault_array_bounds`), `noninline` (the
arithmetic of `calls` through a two-statement helper the emitter does not
inline, so each round is a real `call`/`ret`), and `stream` (1024-byte
`<bytes>` buffer filled in a proven-bounded loop, then summed sequentially in
eight passes). The extraction contract gained one narrow allowlist: a guarded
kernel may name the compiler's own `fault_array_bounds` helper and its rel32
displacement is resolved to the helper's real ELF address; every other
outside target is still refused. `measure.py` and `bench_disasm.py` reuse the
shared workload metadata, and `measure.py` sizes each workload from its own
C++/Rust fixture. Recursion is deliberately excluded (a recursive function
tests the `R14` depth counter initialised only by `_start`, which the
extracted region does not link). Tests: `tests.test_benchmark_compute` and
`tests.test_benchmark_disasm` (11 tests), including a negative bounds-trap
test (raw index 64 traps `HTMLK_ARRAY_BOUNDS`, exit 66).

## N2.57 — consecutive literal equality chains as a range test, a 32-bit buffered count and loop-if constant folding (2026-12-30)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §61](N2_NATIVE_BACKEND.md). Everything
stays under the Linux `_optimize_operands` path, so Ring3 and kernel artifacts
stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 887 | 256 / 879 | −2 / −8 |
| 14 algorithm programs (`.text`) | 2,901 / 10,450 | 2,875 / 10,380 | −26 / −70 (−0.90 % insns, −0.67 % B) |

Five Linux-only trims: a consecutive equality chain (`x == a or x == b or ...`,
at least three operands, one binding, consecutive `imm32` literals) becomes one
unsigned range test `LEA RAX, [x - low]; CMP RAX, high - low; JBE`, and the
AND-NE form uses the same test with the opposite condition; `flush_stdout`
loads its buffered count with a 32-bit `MOV ESI, [RIP+disp32]` (the count
never exceeds 0x10000); `out_bytes` adds count and length with one `LEA RAX,
[R8 + RSI]` and a 6-byte `CMP RAX, 0x10000`; a loop-if test folds constants
from the loop's known values (`rule30`'s `col == width - 1` becomes `CMP R12,
30`, while masked tests keep their `TEST reg, imm` shape); and an unread
scalar let is not stored. Per program (instructions / bytes): `bitset-sieve`
155/530 → 154/528, `crc32` 120/402 → 119/400, `fibonacci` 125/438 → 124/436,
`graph-bfs` 152/540 → 151/538, `hash-table` 180/655 → 179/653,
`memory-pool` 211/766 → 208/757, `min-heap` 176/626 → 175/624,
`monte-carlo-pi` 304/1,073 → 303/1,071, `ring-buffer` 146/499 → 145/497,
`rle-roundtrip` 176/631 → 175/629, `rule30` 284/1,038 → 273/1,001,
`sort-search` 158/557 → 157/555, `tiny-cpu` 260/954 → 259/952, `xoshiro256`
454/1,741 → 453/1,739. The fixed kernels drop only in `loop-constants`
(67 → 59 B from the loop-if fold and the removed unread `bias` store); the
other ten are unchanged. `.data` stays 1,854 B, runtime bounds-check sites
stay 2. No timing claim.

## N2.56 — bottom-tested write loop, rotated indexed for, and a codegen size combination (2026-12-30)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §60](N2_NATIVE_BACKEND.md). Everything
stays under the Linux `_optimize_operands` path, so Ring3 and kernel artifacts
stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 259 / 890 | 258 / 887 | −1 / −3 |
| 14 algorithm programs (`.text`) | 2,974 / 10,690 | 2,901 / 10,450 | −73 / −240 (−2.45 % insns, −2.25 % B) |

Thirteen Linux-only trims: the `write_fd` loop tests its count at the bottom
and its failed-write marker is one immediate store; an indexed `<for>` with a
positive literal count rotates to a bottom test; a leaf array load goes
straight into the destination register; a call-free parameter keeps its ABI
register; a proven u32 leaf binary needs no `MOV EAX, EAX`; a slot compare
swaps its operands; a literal call argument is a `PUSH imm`; a following
`TEST reg, reg` after `AND`/`OR`/`XOR` is dropped; a constant select arm
moves straight into its parked register; the print helpers store the newline
at `[rsi]`; an inline call reads a single-use leaf slot argument directly; a
compare's left slot is not reloaded by the first body statement; and a proven
64-bit indexed array compare uses `CMP [mem], imm32`. Per program
(instructions / bytes): `bitset-sieve` 160/552 → 155/530, `crc32` 124/417 →
120/402, `fibonacci` 127/447 → 125/438, `graph-bfs` 156/553 → 152/540,
`hash-table` 182/663 → 180/655, `memory-pool` 216/781 → 211/766, `min-heap` 179/639 → 176/626, `monte-carlo-pi` 310/1,097 → 304/1,073, `ring-buffer` 147/505 → 146/499, `rle-roundtrip` 177/637 → 176/631, `rule30` 299/1,073 →
284/1,038, `sort-search` 160/566 → 158/557, `tiny-cpu` 271/985 → 260/954,
`xoshiro256` 466/1,775 → 454/1,741. The fixed kernels drop only in
`invariant-prefix` (62 → 59 B from the ABI-register parameter home); the
other ten are unchanged. `.data` stays 1,854 B, runtime bounds-check sites
stay 2. No timing claim.

## N2.55 — a data-word reciprocal, one-TEST masks, direct guard branches and slot-index folds (2026-12-30)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §59](N2_NATIVE_BACKEND.md). Everything
stays under the Linux `_optimize_operands` path, so Ring3 and kernel artifacts
stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 251 / 890 | 251 / 890 | 0 / 0 |
| 14 algorithm programs (`.text`) | 3,017 / 10,810 | 2,974 / 10,690 | −43 / −120 (−1.43 % insns, −1.11 % B) |

Four independent trims: the print helper multiplies by a decimal reciprocal
held in an 8-byte `.data` word instead of `MOVABS RCX` (`.data` grows
1,742 → 1,854 B); a single-bit mask equality and a power-of-two remainder
comparison become one `TEST`; an `if` whose body is a bare `break`/`continue`
branches true straight to the loop edge; a slot-homed array index plus a
literal folds into the load's displacement. Every program drops 6 B for the
print-helper reciprocal; `min-heap` −6 / −19, `sort-search` −5 / −14,
`crc32` −4 / −10, `fibonacci` −4 / −9, `monte-carlo-pi` −4 / −10,
`xoshiro256` −4 / −10 and `bitset-sieve`, `graph-bfs`, `hash-table`,
`memory-pool`, `ring-buffer`, `rle-roundtrip`, `rule30`, `tiny-cpu` −2 / −6
each. Runtime bounds-check sites stay 2. No timing claim.

## N2.54 — the last `max=` loops are proven from their own bounds (2026-12-30)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §58](N2_NATIVE_BACKEND.md). Everything
stays under the Linux `_optimize_operands` path, so Ring3 and kernel artifacts
stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 251 / 890 | 251 / 890 | 0 / 0 |
| 14 algorithm programs (`.text`) | 3,042 / 10,886 | 3,017 / 10,810 | −25 / −76 (−0.82 % insns, −0.70 % B) |

All seven remaining `max=` loops are proven from facts the loop already
establishes: append-only tails, a bounded array store, seeded ranges, array
contents and binary-search halving. `graph-bfs` −8 / −22, `ring-buffer`
−4 / −11, `rle-roundtrip` −9 / −31, `sort-search` −4 / −12; the other ten
programs are unchanged. `.data` stays 1,742 B and runtime bounds-check sites
stay 2. No timing claim.

## N2.53 — four small codegen trims (2026-12-30)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §57](N2_NATIVE_BACKEND.md). Everything
stays under the Linux `_optimize_operands` path, so Ring3 and kernel artifacts
stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 251 / 890 | 251 / 890 | 0 / 0 |
| 14 algorithm programs (`.text`) | 3,054 / 10,918 | 3,042 / 10,886 | −12 / −32 (−0.39 % insns, −0.29 % B) |

Four independent trims: a homed-index LEA fold for `a[i ± k]` loads, a no-op
u64 → u32 narrowing used as a leaf, a literal-zero select arm going straight
into its register, and a dead zero-init store before a select. `fibonacci`
−2 / −10, `rule30` −9 / −19, `tiny-cpu` −1 / −3; the other eleven programs are
unchanged. `.data` stays 1,742 B and runtime bounds-check sites stay 2. No
timing claim.


## N2.52 — a read-only literal array stays in `.data` (2026-12-30)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §56](N2_NATIVE_BACKEND.md). Everything
stays under the Linux `_optimize_operands` path, so Ring3 and kernel artifacts
stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 251 / 890 | 251 / 890 | 0 / 0 |
| 14 algorithm programs (`.text`) | 3,113 / 11,190 | 3,054 / 10,918 | −59 / −272 (−1.89 % insns, −2.43 % B) |

N2.49 copies a fully literal array from its `.data` blob into a frame block
with `REP MOVSB`. This slice drops the copy when the array is only ever read:
the blob itself is the array. Thirteen read-only literal arrays in nine
programs (`crc32`, `graph-bfs`, `hash-table`, `memory-pool`, `min-heap`,
`ring-buffer`, `rle-roundtrip`, `sort-search`, `tiny-cpu`) stop being copied
and lose their frame block; `.data` stays 1,742 B. `hash-table` −13 / −60,
`memory-pool` −15 / −66, `ring-buffer` −10 / −47, `sort-search` −4 / −22,
`graph-bfs` −4 / −19, `tiny-cpu` −4 / −19, `crc32` −3 / −13, `min-heap` −3 / −13,
`rle-roundtrip` −3 / −13; the other five are unchanged. Runtime bounds-check
sites stay 2. No timing claim.

## N2.51 — a loop's own test bounds its `max=` counter (2026-12-29)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §55](N2_NATIVE_BACKEND.md). Everything
stays under the Linux `proven_loop_counters` / `_optimize_operands` path, so
Ring3 and kernel artifacts stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 251 / 890 | 251 / 890 | 0 / 0 |
| 14 algorithm programs (`.text`) | 3,133 / 11,252 | 3,113 / 11,190 | −20 / −62 (−0.64 % insns, −0.55 % B) |

The N2.50 `max=` proof now also accepts an interval bound, a `<=` test, a
count-down, a non-unit step and a halving descent: the loop's own test already
bounds the iteration count, so the hidden counter init, `cmp`, `jae` and `inc`
are dropped (four instructions per loop). Five more loops drop their counter —
`bitset-sieve` `m <= limit`, `min-heap` `i > 0` and `size > 0`, `rle-roundtrip`
`r < runs`, `sort-search` `j > 0` — so 22 loops are proven across `examples/**`
(was 16). `bitset-sieve` −4 / −12, `min-heap` −8 / −27, `rle-roundtrip`
−4 / −11, `sort-search` −4 / −12; the other ten are unchanged. Runtime
bounds-check sites stay 2 (`graph-bfs` 1, `rle-roundtrip` 1). No timing claim.

## N2.50 — a call-free parameter stays in its ABI register and a proven loop drops its `max=` counter (2026-12-29)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §54](N2_NATIVE_BACKEND.md). Everything
stays under `_make_frame` / `_optimize_operands`, so Ring3 and kernel
artifacts stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 251 / 890 | −7 / −24 |
| 14 algorithm programs (`.text`) | 3,215 / 11,548 | 3,133 / 11,252 | −82 / −296 (−2.55 % insns, −2.56 % B) |

A call-free function's scalar parameter takes `ARGUMENT_REGISTERS[index]` as
its home in `_make_frame` when that register is a caller-saved home (the
prologue skips the move and the parameter needs no slot), and
`_redundant_loop_counters` proves `v < B` count-up loops with a constant
start, an invariant bound, `B - start <= max`, a single unconditional
`v = v + 1` and no `continue`, so `_emit_while` emits them without the
hidden counter (Linux only). By piece: the ABI register is −34 insns / −137 B,
the loop counter −48 / −159. `fibonacci` −13 / −36, `monte-carlo-pi` −12 / −49,
`xoshiro256` −12 / −49, `sort-search` −12 / −37, `rule30` −8 / −35,
`crc32` −5 / −16, `hash-table` −4 / −15, `memory-pool` −4 / −15,
`min-heap` −4 / −18, `ring-buffer` −4 / −15, `rle-roundtrip` −4 / −11;
`bitset-sieve`, `graph-bfs` and `tiny-cpu` are unchanged. Runtime
bounds-check sites stay 2 (`graph-bfs` 1, `rle-roundtrip` 1); 12 loops drop
their counter. No timing claim.

## N2.49 — a literal array is one data-blob copy, and the Linux helpers shrink their encodings (2026-12-29)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §53](N2_NATIVE_BACKEND.md). Everything
stays under `_optimize_operands` / `_optimize_constants`, so Ring3 and kernel
artifacts stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs (`.text`) | 3,407 / 12,463 | 3,215 / 11,548 | −192 / −915 (−5.64 % insns, −7.34 % B) |

A fully literal `<array values=...>` (length ≥ 3, imm32 element values, no
register-homed element) now initialises with one `MOV esi, blob; LEA rdi,
[slot]; MOV ecx, 8*n; REP MOVSB` from a packed read-only blob instead of two
instructions per element, and the per-element stores are skipped
(`_literal_array_initializers`); an all-zero literal array keeps its `REP STOSQ`
zero fill and skips the stores with no blob. `print_u64` computes `10*q` with
one `IMUL rdx, rdx, 10` instead of two `LEA` scale steps, and `flush_stdout` /
`out_bytes` address their `.bss` buffers with `MOV edi, abs32` (5 B) instead of
`LEA rdi, [rip+buf]` (7 B). By piece: the blob copy is −178 insns / −801 B, the
`IMUL` −14 insns / −56 B, the `.bss` address −56 B. `memory-pool` −41 / −220,
`hash-table` −28 / −141, `graph-bfs` −23 / −99, `ring-buffer` −18 / −77,
`sort-search` −17 / −77, `crc32` −15 / −64, `tiny-cpu` −15 / −68, `min-heap`
−13 / −54, `rle-roundtrip` −13 / −54, `rule30` −5 / −29, `bitset-sieve` −1 / −8,
`fibonacci` −1 / −8, `monte-carlo-pi` −1 / −8, `xoshiro256` −1 / −8. Runtime
bounds-check sites stay 2 (`graph-bfs` 1, `rle-roundtrip` 1). The win is in
`.text`: `.data` grows 726 → 1,742 B as the packed element bytes move out of
the code, so total ELF size grows 18,622 → 18,702 B (+80 B, +0.4 %). No timing
claim.

## N2.48 — a register-homed add/sub folds into LEA and an array store keeps its index in RCX (2026-12-29)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §52](N2_NATIVE_BACKEND.md). Everything
stays under `_optimize_operands`, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 3,424 / 12,493 | 3,407 / 12,463 | −17 / −30 (−0.50 % insns, −0.24 % B) |

A `MOV dst, reg; ADD/SUB dst, imm` sequence on a register-homed value now emits
one `LEA dst, [reg + imm]` (`_Assembler.lea_disp`), and a plain local
fixed-length non-bytes array store whose index is a slot-homed scalar loads the
index straight into RCX instead of pushing it around the value (admitted by the
`_rcx_free_value` whitelist). By piece: the LEA fold is −7 insns / −16 B, the
RCX-index store the remaining −10 insns / −14 B. Runtime bounds-check sites stay
2 (`graph-bfs` 1, `rle-roundtrip` 1). `min-heap` and `tiny-cpu` −4 insns each,
`rule30` −3 / −5, `fibonacci` −2 / −3, `sort-search` −2 / −2, `rle-roundtrip`
−1 / −5, `bitset-sieve` −1 / −3; the other seven programs are unchanged. No
timing claim.

## N2.47 — array contents and relational bounds join the range proof; literal arrays skip the zero fill (2026-12-29)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §51](N2_NATIVE_BACKEND.md). Everything
stays under `_optimize_operands`, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 3,519 / 12,867 | 3,424 / 12,493 | −95 / −374 (−2.70 % insns, −2.91 % B) |

The proof now bounds an array load used as an index by a hull of the values
stored into that fixed-length array, proves `lo + (hi - lo) / k` inside
`lo .. hi - 1` for the binary-search midpoint, records a loop test `a < b` as a
relational fact, and skips the `REP STOSQ` zero fill for an array whose slots
are all overwritten by literal stores before any read. The subtracted-index
interval now uses the far endpoints, so an underflowing `a[i - j]` keeps its
check. Remaining bounds and divide guards branch straight to their fault
helper. Runtime bounds-check sites in the 14 programs drop from 5 to 2
(`graph-bfs` 1, `rle-roundtrip` 1). `sort-search` −19 insns / −79 B,
`graph-bfs` −17 / −69, `hash-table` −11 / −46, `memory-pool` −11 / −46;
`bitset-sieve` and `fibonacci` are unchanged. No timing claim.

## N2.46 — the range proof bounds loop counters, iterations and guarded cases (2026-12-29)


Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §50](N2_NATIVE_BACKEND.md). Everything
stays under `_optimize_operands`, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 3,686 / 13,468 | 3,519 / 12,867 | −167 / −601 (−4.53 % insns, −4.46 % B) |

The proof now keeps a narrowing conversion's range, bounds a `<for>` counter
through a bounded increment, a `<repeat times=n>` and a `<while max=n>` counter,
carries facts from a completed `if` branch as conditional implications, and
uses ranged test bounds on both operand orders (fixing a latent `n > i`
inversion). A u32 result proven to fit skips its `MOV EAX,EAX` clear. Runtime
bounds-check sites in the 14 programs drop from 38 to 5 (`graph-bfs` 3,
`rle-roundtrip` 1, `sort-search` 1), and where a program's last check goes the
`fault_array_bounds` helper and its message data drop out too. `min-heap`
−53 insns / −185 B, `rle-roundtrip` −41 / −151, `tiny-cpu` −29 / −104; the
other seven programs are unchanged. No timing claim.

## N2.45 — the range proof sees guard clauses, loop invariants and shift counts (2026-12-29)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §49](N2_NATIVE_BACKEND.md). The widened
static range proof and the codegen above it sit under `_optimize_operands`, so
Ring3 and kernel artifacts stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 3,919 / 14,210 | 3,686 / 13,468 | −233 / −742 (−5.22 % B) |

The proof now bounds unsigned `>> k` and constant `// d` results, carries
negated tests past a guard clause that always leaves, keeps loop-invariant
intervals through a loop, merges both arms' intervals at an if join, and drops
over-shift checks whose count is provably below the width. Above it, u32→u64
widening is free, a computed-index array load whose bounds are already proven
is a single memory load, and a 64-bit leaf-ALU right operand (including
unsigned `% 2^k` and `>>`) stays in RCX. A removed check also lets an
unreferenced `fault_array_bounds` helper and its message data drop out. Every
program except `min-heap` and `rle-roundtrip` shrinks and none grows. No
timing claim.

## N2.44 — the Linux helpers swap their arguments with XCHG and keep the span in RBP (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §48](N2_NATIVE_BACKEND.md). These helper
bodies are emitted only for the optimized Linux target, so Ring3 and kernel
artifacts stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 3,989 / 14,392 | 3,919 / 14,210 | −70 / −182 (−1.26 %) |

`write_fd` swaps `(bytes, length, fd)` into the syscall's `(fd, buf, count)`
with two XCHG instructions instead of four MOVs through R10 and compares
the file descriptor in RDI, so it clobbers no register but its own loop state
and `flush_stdout` drops its `push r10` / `pop r10` pair. `print_u64` /
`eprint_u64` use RBP directly as the end pointer and drop the R8 copy. Every
one of the 14 programs shrinks by exactly 5 instructions / 13 bytes and no
program grows. No timing claim.


## N2.43 — the Linux runtime helpers drop a dead frame and redundant moves (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §47](N2_NATIVE_BACKEND.md). These helper
bodies are emitted only for the optimized Linux target, so Ring3 and kernel
artifacts stay byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,143 / 14,756 | 3,989 / 14,392 | −154 / −364 (−2.47 %) |

The Linux runtime helpers drop a dead frame and redundant moves: `write_fd`
reorders its arguments once into the syscall registers (rdi=fd, rsi=buf,
rdx=count), keeps the loop state there and drops the unused push/pop/leave
frame; `flush_stdout` saves only R10; `out_bytes` adds the length to the
buffered count before REP MOVSB and drops the RDX copy; `print_u64` /
`eprint_u64` use RBP as the end pointer so the newline span needs no
ADD RSI, 1. Every one of the 14 programs shrinks by exactly 11 instructions /
26 bytes and no program grows. No timing claim.

## N2.42 — a zero-start `<for>` index is its loop counter register (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §46](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,187 / 14,973 | 4,143 / 14,756 | −44 / −217 (−1.45 %) |

A zero-start `<for>` index whose counter already lives in a register is that
counter register itself: the index binding needs no separate 8-byte slot and
no loop-head store, so `bitset-sieve`, `graph-bfs`, `memory-pool`, `rule30`
and `tiny-cpu` shrink and no program grows. No timing claim.

## N2.41 — a nested commutative operand spills the left to a scratch register (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §45](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,219 / 15,005 | 4,187 / 14,973 | −32 / −32 (−0.21 %) |

A non-leaf right operand of a commutative operator (`ADD`, `MUL`, `AND`, `OR`,
`XOR`) now spills the left value to a free caller-saved scratch register
(`R8`, `R9`, `R10`, `R11`, `RSI`, `RDI`) instead of `PUSH RAX` / `POP RAX`
around a call-free RHS. `xoshiro256` saves 8 instructions, `rule30` 6,
`monte-carlo-pi` and `tiny-cpu` 4, `bitset-sieve`, `fibonacci`, `memory-pool`,
`min-heap` and `rle-roundtrip` 2 each; `crc32`, `graph-bfs`, `hash-table`,
`ring-buffer` and `sort-search` are unchanged, and no program grows. No timing
claim.

## N2.40 — a zero store after the array zeroing reuses its zero RAX (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §44](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,234 / 15,035 | 4,219 / 15,005 | −15 / −30 (−0.20 %)

After the array and struct zero-initialiser's `REP STOSQ`, RAX is still zero,
so the following literal-zero store emits nothing instead of another
`XOR EAX, EAX`. `hash-table`, `memory-pool` and `sort-search` each save 2
instructions; `fibonacci`, `graph-bfs`, `min-heap`, `monte-carlo-pi`,
`ring-buffer`, `rle-roundtrip`, `rule30`, `tiny-cpu` and `xoshiro256` save 1
each; no program grows. No timing claim.

## N2.39 — a zero store reuses an RAX that is already zero (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §43](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,262 / 15,091 | 4,234 / 15,035 | −28 / −56 (−0.37 %)

A literal-zero store now reuses an RAX that is already zero: after the gate's
`XOR EAX, EAX` the codegen records the assembler position, instructions that
leave RAX alone carry the fact forward, and a later zero load at the same
position emits nothing. `rule30` and `memory-pool` each save 7 instructions,
`xoshiro256` saves 5 and `ring-buffer` saves 3; no program grows. No timing
claim.


## N2.38 — a computed-index array element updates in place (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §42](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,287 / 15,175 | 4,262 / 15,091 | −25 / −84 (−0.55 %) |

A computed-index array element now updates in place: `a[i] = a[i] op k` becomes
`INC/DEC [rbp+index*8+disp]` or `op [rbp+index*8+disp], imm32` instead of a
load / apply / store round trip. `xoshiro256` 551 → 541 insns,
`rle-roundtrip` 288 → 278 and `memory-pool` 337 → 332; no program grows.
No timing claim.

## N2.37 — a slot-homed local stores a leaf register directly (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §41](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,291 / 15,187 | 4,287 / 15,175 | −4 / −12 (−0.08 %) |

A slot-homed local bound from a leaf value that already lives in a register now
stores that register straight into the slot (`MOV [rbp+disp], reg`) instead of
copying it through RAX. `min-heap` 293 → 292 insns (1,021 → 1,018 B) and
`sort-search` 265 → 262 insns (939 → 930 B); no program grows. A leaf still in
memory keeps the general path. No timing claim.

## N2.36 — a slot-homed array element updates in place (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §40](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,299 / 15,215 | 4,291 / 15,187 | −8 / −28 (−0.18 %) |

A static-index array element whose home is a stack slot now updates in place:
`a[i] = a[i] + 1` becomes `INC QWORD PTR [rbp+disp]` (or `op [slot], imm32`)
instead of load / apply / store. `monte-carlo-pi` 368 → 364 insns
(1,265 → 1,251 B) and `xoshiro256` 555 → 551 insns (2,037 → 2,023 B); no
program grows. A computed index and a non-literal operand stay on the general
path. No timing claim.

## N2.35 — three more u32 results skip the trailing `MOV EAX,EAX` (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §39](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,303 / 15,223 | 4,299 / 15,215 | −4 / −8 (−0.05 %) |

Three more producers of an unsigned 32-bit value cannot leave a bit above bit
31 set, so the trailing clear is skipped: constant-strength `_FORM_ZERO`,
`_FORM_SHR` or `_FORM_AND` forms, `u32(x >> k)` of a wide logical right shift,
and a call returning u32. `crc32` 579 → 577 B (176 → 175 insns), `rule30`
1,423 → 1,417 B (414 → 411 insns); no program grows. No timing claim.

## N2.34 — a slot-homed scalar updates in place through a memory destination (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §38](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,311 / 15,254 | 4,303 / 15,223 | −8 / −31 (−0.20 %) |

A scalar whose home is a stack slot used to load into RAX, apply and store
back. `_emit_scalar_update()` now accepts a slot home and emits each plan step
as a memory-destination instruction (`mem_alu_imm`, `mem_alu_rr`, `mem_inc_dec`,
`mem_shift_imm` on `[rbp + disp]`). 5 sites over the corpus move
(`bitset-sieve`, `hash-table`, `min-heap`, `rule30`, `sort-search`); no program
grows. No timing claim.

## N2.33 — an inlined call's result is computed straight into its destination home (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §37](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,327 / 15,302 | 4,311 / 15,254 | −16 / −48 (−0.31 %) |

A small call-free function inlined into the caller has its parameters homed in
the caller's own registers, so the body's result used to land in RAX and be
copied to the destination home (`MOV dst, RAX`). `_emit_destination_form()` now
also accepts a `CallIR`: the existing two-operand leaf, shift-and-xor and LEA
destination forms compute the result in `dst` itself. 8 sites drop the copy
(`monte-carlo-pi`, `xoshiro256`); no program grows. No timing claim.


## N2.32 — a u32 XOR, OR, AND or right shift skips the trailing MOV EAX,EAX (2026-12-28)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §36](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,336 / 15,320 | 4,327 / 15,302 | −9 / −18 (−0.12 %) |

A 32-bit unsigned result is kept canonical by `_normalize()`, which emits
`MOV EAX,EAX` (89 C0) to clear the upper half. XOR and OR of two canonical u32
operands, AND with a u32 side and a right shift of a u32 left value cannot set
a bit above bit 31, so the clear would rewrite the same bits. `_normalize_binary()`
now skips it for those shapes; ADD, SUB, MUL and SHL still normalize. 9 clears
drop (`crc32` 6, `rule30` 3); no program grows. No timing claim.

## N2.31 — a `<for>` index stored before the body is not reloaded (2026-12-26)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §35](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 914 | 258 / 914 | 0 / 0 |
| 14 algorithm programs | 4,092 / 15,370 | 4,081 / 15,320 | −11 / −50 (−0.33 %) |

A `<for>` loop stores its index into the variable's frame slot with
`MOV [rbp+disp], RAX` before the body. When the body reads that index first,
the emitter now skips the `MOV RAX, [rbp+disp]` reload it would have followed
with, using the same adjacency record it keeps after a load (N2.7). No program
grows; 6 of 14 shrink. No timing claim.

## N2.30 — a shift by one uses the two-byte D1 form (2026-12-26)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §34](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 916 | 258 / 914 | 0 / −2 |
| 14 algorithm programs | 4,092 / 15,377 | 4,092 / 15,370 | 0 / −7 (−0.05 %) |

A shift by the literal count 1 is `C1 /4 ib`, `C1 /5 ib` or `C1 /7 ib` (4 B
with REX.W); the D1 form with an implicit count of 1 (`D1 /4`, `D1 /5`,
`D1 /7`) is 3 B. `shift_imm` and `sar_imm` emit it for count 1. No instruction
is added or removed; 5 of 14 programs shrink. No timing claim.

## N2.29 — ADD/SUB by one use the one-byte shorter INC/DEC form (2026-12-26)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §33](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 258 / 917 | 258 / 916 | 0 / −1 |
| 14 algorithm programs | 4,092 / 15,440 | 4,092 / 15,377 | 0 / −63 (−0.41 %) |

A 64-bit `ADD r, 1` / `SUB r, 1` is three bytes (`83 /0 ib`, `83 /5 ib`);
`INC r64` (`FF /0`) and `DEC r64` (`FF /1`) are two. INC/DEC set ZF/SF/OF/PF
exactly as ADD/SUB and wrap the same way; CF is untouched, and no carry-reading
branch, SETcc or CMOV follows an INC/DEC in the corpus because each comparison
emits its own CMP first. No instruction is added or removed; 13 of 14 programs
shrink. No timing claim.

## N2.28 — a forwarded leaf operand operates on itself in RAX (2026-12-26)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §32](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 266 / 917 | 266 / 917 | 0 / 0 |
| 14 algorithm programs | 4,353 / 15,464 | 4,347 / 15,440 | −6 / −24 (−0.16 %) |

When both sides of a 64-bit ALU or multiply are the same forwarded leaf
(`x * x`, `x + x`), the value is already in RAX, so the operation is one
`IMUL RAX, RAX` / `op RAX, RAX` instead of copying through RCX.
`bitset-sieve`, `monte-carlo-pi` and `xoshiro256` each lose 2 instructions /
8 bytes; no program grows. No timing claim.

## N2.27 — a JMP to the very next byte is not emitted (2026-12-26)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §31](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 266 / 917 | 266 / 917 | 0 / 0 |
| 14 algorithm programs | 15,492 | 15,464 | −28 (−0.18 %) |

A `<halt/>` at the end of the entry body emitted `JMP` to the exit label bound
on the next byte; N2.14 had shrunk that to `EB 00`. The jump is now dropped, so
each of the 14 programs loses 1 instruction / 2 bytes and none grows. No
timing claim.

## N2.26 — zero registers and the accumulator with the 2-byte 32-bit XOR (2026-12-26)

Status: **a Linux-only N2 slice, measured in instruction and byte counts on the
11 fixed compute kernels and the 14 algorithm programs**. Rule, exactness
argument and verification: [N2 backend §30](N2_NATIVE_BACKEND.md). Everything is
inside the `_optimize_operands` gate, so Ring3 and kernel artifacts stay
byte-identical.

| Corpus | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| 11 fixed kernels | 266 / 918 | 266 / 917 | 0 / −1 |
| 14 algorithm programs | 15,610 | 15,492 | −118 (−0.76 %) |

The RAX zero accumulator, the literal-zero leaf and the helper zero sites take
`XOR r32, r32` (2 B) instead of `XOR r64, r64` (3 B); a register at R8 or
above keeps the 64-bit form. `memory-pool` −21 B, `rule30` −17 B, `hash-table`
−14 B, `ring-buffer` −11 B, `xoshiro256` −10 B, `graph-bfs` −8 B,
`monte-carlo-pi`/`rle-roundtrip`/`sort-search`/`tiny-cpu` −6 B each, `min-heap`
−5 B, `fibonacci` −4 B, `bitset-sieve`/`crc32` −2 B; no program grows. No
timing claim.

## Linux program measurements at `160eb17` (2026-12-20 audit: I/O buffering, large arrays, recursion)

This section records an independent same-host whole-program measurement at
`origin/main` `160eb17c2ccdfa9bc02adde6482d8fc556b31ef0` (the PR #310 merge),
after the Linux language additions (#298–#303, #306, #308–#310) and the N2
stdin/stdout buffering change (#305). It measures the actual example programs
and a few scratch workloads, not fixed compute kernels, so build/launch and
output serialisation are included in every number.

- **Host and tools:** AMD EPYC 9R14 96-Core Processor, Linux
  `6.12.118-guest-1.2` x86-64, a shared guest (load average `0.75 0.70 0.33`
  at start, `0.87 0.72 0.34` at end), Python 3.12.16, GCC 11.2.1 20211120 with
  `-O2 -static`. The N2 program is the direct Linux ELF from
  `compiler/native_x86.py`.
- **Method:** pinned to CPU 2 with `taskset -c 2`; each trial used
  `os.posix_spawn` and `os.wait4` for wall time and child CPU (user+sys);
  stdout/stderr were `/dev/null` and input files were in the page cache.
  Three warmups, then alternating A/B order (even trials N2→GCC, odd trials
  GCC→N2): 21 trials for fast workloads, 15 for `wordcount`, 11 for the 1M
  `primes-input`. Tables give the median (ms); the ratio is `N2 / GCC`
  (above 1.00 means N2 is slower). Every workload's stdout and stderr bytes
  were confirmed identical with `cmp`.

| Program | Input / condition | N2 median (min–max) ms | GCC median (min–max) ms | N2/GCC |
| --- | --- | ---: | ---: | ---: |
| `examples/bytes-buffer.html` | 25 bytes | 0.055 (0.052–0.082) | 0.068 | **0.805** |
| `examples/read-line-words-upper.html` | one 255-byte line | 0.070 (0.053–0.228) | 0.078 | **0.896** |
| `examples/read-lines-count.html` | 200 bytes | 0.213 (0.060–0.726) | 0.207 | 1.030 (noise-dominated; CPU ratio 0.853) |
| `examples/sort-input.html` | N=50,000 (`sort50k.in`) | 9.138 (8.972–10.092) | 5.344 (5.14–6.30) | **1.710** |
| `examples/recursion-fib.html` | `fib(30)` + `sum_to(5000)` | 11.665 (11.323–12.085) | 6.176 (6.00–6.45) | **1.889** |
| `examples/primes-input.html` | N=100,000 | 5.687 (5.594–5.800) | 5.466 | 1.040 |
| `examples/primes-input.html` | N=1,000,000 | 135.146 (132.00–141.02) | 131.111 (130.11–147.90) | **1.031** |
| `examples/primes-list.html` | N=100,000 | 5.729 (5.659–5.959) | 5.452 | 1.051 |
| `wordcount.html` (scratch) | 22 MiB text, 23,068,672 B | 56.897 (55.28–65.52) | 67.712 (65.52–69.20) | **0.840** |
| `fizzbuzz.html` (scratch) | 1,000,000 lines | 11.893 (9.20–12.26) | 18.484 (18.20–18.99) | **0.643** |
| `bytes-upper-loop.html` (scratch) | 64 KiB buffer × 64 rounds, `i % 26` fill + `text[j]-32` | 12.471 (11.94–18.75) | 4.787 (4.58–6.33) | **2.605** |

`wordcount.html` and `fizzbuzz.html` are the local fixtures from the earlier
N2 I/O-buffering work (kept under a local scratch directory, not in
`examples/`); `bytes-upper-loop.html` is a scratch loop added for this audit
because the repository's bytes examples are only 25–255 bytes long. Recorded
outputs matched on both backends, for example `recursion-fib` 16 bytes
(`832040\n12502500\n`), `primes-input` 100k→`9592` and 1M→`78498`, and
`wordcount` `4352580\n18716093\n`. The raw JSON and harness stayed in the
audit workspace; the table above is the recorded result.

### What the numbers say (and do not say)

- **I/O buffering (#305) shows where N2 already wins.** With the two 64 KiB
  `.bss` buffers, `wordcount` over 22 MiB is `0.840×` GCC
  (56.897 vs 67.712 ms) and one million `fizzbuzz` lines is `0.643×`
  (11.893 vs 18.484 ms). A separate phase fixture confirmed the same for
  output-only work: 50,000 eight-digit `<print>` calls were `0.596×` GCC
  (0.871 vs 1.461 ms) and parsing 50,000 `<input>` integers was `0.600×`
  (1.551 vs 2.583 ms). The gain belongs to stdin/stdout handling; it does not
  say anything about compute-bound loops.
- **`sort-input` at N=50,000 (#309) is `1.710×` slower, and the gap is the
  sort, not input.** Its phase breakdown was: parse `0.600×`, array fill
  `0.860×`, and heapsort `2.438×` (5.273 vs 2.191 ms). The hot `sift` loop's
  data-dependent `if a[child] < a[child+1] { child = child + 1 }` is a branch
  in N2 while GCC emits `cmov`, and the array reference parameter's
  `(ptr,len)` view is reloaded from frame slots on every access. Neither a
  bounds-check removal (`0.991×`) nor a constant-condition removal (`1.000×`)
  moved the time, so bounds guards are not the cause.
- **`recursion-fib` (#310) is `1.889×` slower, almost all in `fib(30)`.**
  `fib(30)` alone (11.966 vs 6.333 ms) is `1.889×`, while `sum_to(5000)` is
  `0.886×` (0.098 vs 0.111 ms). A measurement-only probe with `max_depth=0`
  (guards removed) brought `fib(30)` to 3.825 ms (`0.342×`), showing the
  global `.bss` depth counter's read-modify-write chain on every call is the
  dominant cost; a callee-saved register prototype reached 4.146 ms
  (`0.345×`, `0.651×` GCC). These are prototypes, not merged behavior.
- **`primes-input` at N=1,000,000 is `1.031×` — parity within noise.** Both
  backends spend nearly all time on the same 64-bit `DIV` for `p % d`; moving
  loop variables into registers was `0.989×` (no measurable effect).
- **`bytes-upper-loop` is `2.605×` slower and is dominated by `i % 26`.**
  Replacing `% 26` with `% 16` cut 4.59 ms from N2; a constant-divisor
  magic-multiply prototype reached 8.344 ms (`0.703×` of the current N2) and
  exposed a second, ~2× slot-traffic cost in the bytes load/store path.

These are whole-process numbers on one shared host with tiny fixtures. They
are not a language ranking, not steady-state CPU throughput, not kernel
performance, and not a before/after claim for any individual PR (no pre-#305
or pre-#309 baseline was re-run in this audit): the attribution above comes
from the recorded phase decomposition, and all new optimization ideas remain
unmerged. Reproduce with the same GCC/flags and inputs once the harness is
committed; treat cross-host differences as noise.

## Linux program measurements at `a7954ca` (2026-12-21 fresh benchmark: PR #313–#316)

This section is a fresh same-host whole-program measurement at `origin/main`
`a7954caae18a9aa228e4e4bc6bfc4a43174217d1` (the PR #316 merge, containing
#311–#316). It adds first entries for `examples/quicksort-input.html` and
`examples/bytes-ref-param.html` (merged in #314 and #308), re-measures the
Linux examples from the 2026-12-20 audit after #313's N2 changes, and repeats
the three local scratch workloads. It measures whole programs, so build,
launch and output serialisation are included; it is not the fixed-kernel
comparison above.

- **Host and tools:** AMD EPYC 9R45 96-Core Processor (4 vCPU guest), Linux
  `6.12.118-guest-1.2` x86-64, a shared guest (one-minute load average `0.80`
  at pass 1 start and `1.07` at pass 3 end), Python 3.12.16. GCC is
  `gcc (GCC) 11.2.1 20211120` (x86_64-linux-musl-native) invoked as
  `gcc -std=c11 -O2 -static -Wall -Wextra`, producing static ELFs of
  15,352–21,352 bytes with no warnings on any of the twelve compiled C files.
  The N2 program is the direct Linux ELF from `compiler/native_x86.py`
  (873–2,576 bytes). Both sides of every pair are static ELFs with no
  `PT_INTERP` segment.
- **Method:** pinned to CPU 2 with `taskset -c 2`; each trial used
  `os.posix_spawn` and `os.wait4` for wall time and child CPU (user+sys);
  wall time is measured from `posix_spawn` return to the `wait4` reap.
  stdout/stderr were `/dev/null` and input files were in the page cache.
  Three warmups per arm per workload, then alternating A/B order (even trials
  N2→GCC, odd trials GCC→N2). Three independent passes were run; each pass
  ran **31 trials** for `bytes-buffer`, `bytes-ref-param`,
  `read-line-words-upper`, `read-lines-count`, `recursion-fib`, `fizzbuzz`
  and `bytes-upper-loop`, **21** for `primes-input` 100k, `primes-list`
  100k, `sort-input` 50k and `quicksort-input` 20k, **15** for
  `quicksort-input` 50k and `wordcount`, and **11** for `primes-input` 1M.
  The table below pools the three passes (93 / 63 / 45 / 33 samples per
  program pair) and gives the median (min–max) in ms; the ratio is
  `N2 / GCC` of the pooled medians (above 1.00 means N2 is slower).
- **Output equality:** before timing, every case was run once on both
  backends and full stdout, stderr and exit status were compared
  byte-for-byte: all 14 timed cases matched with exit 0 (for example
  `recursion-fib` 16 B `832040\n12502500\n`; `primes-input` 100k `9592`,
  1M `78498`; `wordcount` 17 B `4352580\n18716093\n`, sha256 `ea05fa9a…`;
  `fizzbuzz` 6,274,073 B, sha256 `95195a65…`; `sort-input` 50k and
  `quicksort-input` 50k both 444,435 B with the same sorted output sha256
  `1d3cee5b…`; `quicksort-input` 20k 177,766 B, sha256 `99161b60…`;
  `primes-list` 100k 56,126 B, sha256 `448c035b…`; `bytes-buffer` 30 B,
  `bytes-ref-param` 30 B, `read-line-words-upper` 114 B,
  `read-lines-count` 6 B `4\n197\n`, `bytes-upper-loop` 6 B `65\n80\n`).
  Sorted 20,000 input to `quicksort-input` exits 68 with
  `HTMLK_STACK_OVERFLOW\n` identically in C and N2, as #314 documents, so it
  is not a timing case.
- **Inputs:** `sort50k.in` and `quicksort50k.in` hold the same values,
  `(i * 1103515245 + 12345) % 100000003` for `i = 0..49999` prefixed by the
  count `50000` (444,441 B, sha256 `a0cc3151…`); `quicksort20k.in` is the
  same generator with `N = 20000` (177,772 B, sha256 `aa92ce4c…`).
  `line255.txt` is one 255-byte line (sha256 `7c9bbdec…`), `text200.txt` is
  200 bytes in 4 lines (sha256 `d793a80f…`), and `text22m.txt` is 23,068,672
  bytes (sha256 `4a26a79b…`). `wordcount.html` (sha256 `f5d376a3…`),
  `fizzbuzz.html` (`902d18b4…`) and `bytes-upper-loop.html` (`5a625519…`)
  are the same local scratch fixtures used by the 2026-12-20 audit, not
  repository examples.

| Program | Input / condition | N2 median (min–max) ms | GCC median (min–max) ms | N2/GCC | 2026-12-20 `160eb17` ratio |
| --- | --- | ---: | ---: | ---: | ---: |
| `examples/bytes-buffer.html` | 25-byte buffer, 30 B output | 0.037 (0.017–0.129) | 0.043 (0.022–0.150) | **0.877** | 0.805 |
| `examples/bytes-ref-param.html` | 5+20-byte buffers via reference params | 0.034 (0.017–0.159) | 0.045 (0.008–0.202) | **0.756** | — |
| `examples/read-line-words-upper.html` | one 255-byte line | 0.026 (0.003–0.326) | 0.029 (0.021–0.622) | **0.902** | 0.896 |
| `examples/read-lines-count.html` | 200-byte text, 4 lines | 0.020 (0.004–0.138) | 0.025 (0.004–0.480) | **0.819** | 1.030 |
| `examples/recursion-fib.html` | `fib(30)` + `sum_to(5000)` | 3.144 (3.053–3.709) | 2.822 (2.700–3.831) | **1.114** | 1.889 |
| `examples/primes-input.html` | N=100,000 | 4.706 (4.614–5.213) | 4.453 (4.390–6.645) | 1.057 | 1.040 |
| `examples/primes-input.html` | N=1,000,000 | 110.779 (104.081–118.692) | 108.823 (107.340–115.014) | **1.018** | 1.031 |
| `examples/primes-list.html` | N=100,000, 9,592 lines | 4.760 (4.605–5.278) | 4.580 (4.411–4.943) | 1.039 | 1.051 |
| `examples/sort-input.html` | N=50,000 LCG (`sort50k.in`) | 4.098 (4.010–4.717) | 4.413 (4.300–4.847) | **0.929** | 1.710 |
| `examples/quicksort-input.html` | N=20,000 random LCG | 1.920 (1.833–2.163) | 1.646 (1.585–1.921) | 1.166 | — |
| `examples/quicksort-input.html` | N=50,000 random LCG | 5.279 (5.000–7.350) | 4.242 (3.991–5.494) | 1.245 | — |
| `wordcount.html` (scratch) | 22 MiB text, 23,068,672 B, 4,352,580 words | 43.135 (37.851–45.362) | 47.506 (46.265–52.115) | **0.908** | 0.840 |
| `fizzbuzz.html` (scratch) | 1,000,000 lines, 6,274,073 B | 6.449 (6.283–6.854) | 11.245 (10.767–12.128) | **0.573** | 0.643 |
| `bytes-upper-loop.html` (scratch) | 64 KiB buffer × 64 rounds, `i % 26` fill + `-32` | 5.921 (5.746–8.610) | 3.660 (3.563–5.281) | **1.618** | 2.605 |

Run-to-run stability: the per-pass median ratios (passes 1/2/3) agreed
within 0.05 on every row above 1 ms — `recursion-fib` 1.113/1.116/1.117,
`fizzbuzz` 0.571/0.568/0.573, `bytes-upper-loop` 1.621/1.628/1.622,
`primes-input` 100k 1.055/1.055/1.061, `primes-list` 1.032/1.047/1.042,
`sort-input` 0.926/0.967/0.931, `quicksort-input` 20k 1.166/1.188/1.176,
`quicksort-input` 50k 1.255/1.278/1.234, `wordcount` 0.929/0.883/0.929,
`primes-input` 1M 1.017/1.024/1.023. The four sub-0.1 ms examples are
launch-dominated and their per-pass ratios were not stable (`bytes-buffer`
0.743/0.840/0.829, `bytes-ref-param` 0.904/0.770/0.664,
`read-line-words-upper` 0.844/0.790/0.762, `read-lines-count`
1.155/0.829/0.791); read those rows as startup/loading observations, not
compute results.

### What the numbers say (and do not say)

- **The large post-#313 moves are clear only directionally.** The
  2026-12-20 column was recorded on a different guest (EPYC 9R14) in another
  session and no pre-#313 arm was re-run here, so it is not a paired
  before/after attribution: `recursion-fib` 1.889× → 1.114×,
  `sort-input` 1.710× → 0.929× (now faster than GCC), `bytes-upper-loop`
  2.605× → 1.618× and `fizzbuzz` 0.643× → 0.573× are consistent with #313's
  R14 recursion depth, branchless single increment, magic-constant division
  and array-ref view cache, but this session measures `a7954ca` only.
- **The two new examples:** `quicksort-input` (void recursion, signed i64
  indexes, up to six parameters) is 1.166× GCC at N=20,000 and 1.245× at
  N=50,000, slower than GCC on both sizes unlike the heapsort `sort-input`
  row; its residual is not decomposed here. `bytes-ref-param` runs in
  0.03–0.04 ms whole-process (30 B of output) and is a startup observation
  only.
- **Parity rows:** `primes-input` is 1.018× at 1M and 1.057× at 100k, and
  `primes-list` 1.039×, consistent with the 2026-12-20 finding that both
  backends spend nearly all time on the same 64-bit `DIV` for `p % d`.
  `recursion-fib` is 1.114×, much closer than the 2026-12-20 audit.
  `sort-input` 50k is 0.929× GCC, and the I/O-buffered scratch programs are
  faster than GCC: `fizzbuzz` 1M 0.573× and `wordcount` 22 MiB 0.908×.
- **`bytes-upper-loop` remains the largest gap at 1.618×** (5.921 vs
  3.660 ms) even after the magic-constant division change; it is the
  bytes-load/store loop of the scratch fixture, not a repository example.

Limitations: one shared 4-vCPU guest with no frequency, scheduler or code
placement control; whole-process wall time includes child startup and
syscalls even with stdout/stderr on `/dev/null`; three passes in one session
at load average 0.80–1.07; cross-session `160eb17` ratios are on a different
host; scratch fixtures are not committed; the harness stayed in the audit
workspace and is not committed. Not claimed: a language ranking,
steady-state CPU throughput, kernel performance, QEMU timing or physical
hardware results. To reproduce at `a7954ca`, compile each source with
`compiler.htmlk.compile_html(source, target="linux")` and
`gcc -std=c11 -O2 -static -Wall -Wextra`, emit the N2 ELF with
`compiler.native_x86.compile_source(source).write(path)`, generate the LCG
inputs with the formula above, and time alternating N2/GCC order under
`taskset -c 2` with the `posix_spawn`/`wait4` loop described in Method.
