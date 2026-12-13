# Performance contract — native C++/Rust-class ambition

**Status:** project performance goal plus an exploratory fixed-program build/launch baseline; no CPU throughput, kernel performance, or release claim.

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
