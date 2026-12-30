# N5 arithmetic compute baseline (experimental)

Refs [#118](https://github.com/Eun-si123/html-kernel-os/issues/118). This is distinct from the whole-program build/launch benchmark: process startup, compilation and output are outside the measured interval. It tests one fixed, input-dependent u64 function, not a general CPU benchmark, kernel performance or a public callable HTMLK ABI.

## Reproduce

On a trusted x86-64 Linux host with Python, GCC, binutils (`objcopy`), G++ and rustc:

```sh
python3 -m unittest tests.test_benchmark_compute -v
# Choose a CPU in your own permitted affinity mask.
taskset -c 2 python3 scripts/benchmark_compute.py --calls 50000 --trials 9 --out /tmp/htmlk-compute.json
```

Use `--htmlk-only` for just the direct/GCC comparison. The output must be a new path. The fixture is repository-owned; do not use this experimental driver for arbitrary model or user code.

## Method and boundaries

- The [HTMLK function](mix.html) performs 64 rounds of unsigned wrapping multiplication, addition, XOR and shifts. The [C++](mix.cpp) and [Rust](mix.rs) functions use identical operations, independent source and the same one-u64-in/one-u64-out calling convention. This mixing workload is synthetic, not a PRNG quality or cryptographic test.
- The direct backend's existing Linux emitter generates the actual executable. The harness identifies the function using the internal generator's labels, independently resolves its relative fixups and requires the resulting bytes to match the actual ELF text. It refuses an incompatible signature or any fixup targeting outside the function (including fault helpers). Only this fixed self-contained function is eligible; no production compiler changes, generic function-export ABI, arbitrary code loader, or safety checks are introduced or bypassed. The assembler packages the already emitted bytes into an object for the experiment; `objcopy` verifies identical section contents. The actual original ELF is also executed and checked before timing.
- The generated-C path uses the original emitted function, compiling the translation unit with the fixture main renamed. All paths link against the same separately compiled [driver](driver.c); no LTO. Rust uses `no_std` object emission. GCC/G++ use `-O2`, Rust `opt-level=2`. The driver reads runtime seed and call count, carries each result into the next call and prints the final checksum after timing, preventing constant folding of the complete workload or deleting the calls. The driver itself is compiled with GCC `-O2`.
- Every backend checks seed 0, maximum u64 and the selected seed at 17 calls, then warms up at the full workload. Nine measured trials per backend, order shuffled using the input seed. Every trial must match an independent Python integer oracle, with empty stderr and successful exit. Timing is `CLOCK_PROCESS_CPUTIME_ID` and `CLOCK_MONOTONIC_RAW` around the call loop, including identical driver overhead and clock read overhead, excluding launch, output and checksum validation. No timing thresholds in CI.
- The driver's repeated calls are outside the bounded HTMLK program, not a change to HTMLK's per-program resource policy. Do not interpret this harness as permitting unrestricted loops or external callers in normal HTMLK programs.

## Results

Host: AMD Ryzen 5 5625U with Radeon Graphics, Linux 7.0.0-48-generic, microcode 0xa500012, CPU affinity [2], governor powersave. Compiler base `5f45d2107781ccdbd86fa1c8435f141641b10d32`. Shared machine load was 6.07–5.99; no clock isolation or exclusive core reservation. Seed 20261212, 50,000 calls × 64 rounds, checksum `14014068777135859040`. Direct function: 349 bytes. All exact tool versions, compiler flags, source hashes and per-trial results are in the [raw JSON](ryzen5625u-20261212.json).

| Backend | Median CPU (ms) | Median wall (ms) |
| --- | ---: | ---: |
| direct | 22.019 | 22.035 |
| gcc | 11.743 | 11.746 |
| g++ | 11.742 | 11.745 |
| rustc | 11.744 | 11.747 |

The direct emitter is slower on this arithmetic workload, despite its much smaller whole-program artifacts and faster in-process compilation in the separate launch benchmark. This supports investigating redundant stack spills/reloads, constant shift lowering and register allocation. It does not establish a general speed ratio, memory safety, optimizer correctness or comparative language quality. The unrecorded pilot gave the same qualitative result; a quiet-host repeat, multiple workload families (including guarded arrays and branches) and correctness-first before/after comparisons are needed before any general performance claim.

## N2.8 constant folding and strength reduction (before → after)

The direct emitter now folds constant subtrees, drops identity operations and
strength-reduces a constant operand (`* 2**k` → shift, `* 3/5/9` → one `LEA`,
`/ 2**k` and `% 2**k` → shift/mask or the signed bias sequence, so no `IDIV`).
`array`, `branch` and `calls` multiply by three in their loop, which is the form
that changes: code bytes are unchanged, a 3-cycle `IMUL` becomes a 1-cycle
`LEA`. Measured on the hand-assembled TSC protocol used for N2.5–N2.8 (16 code
placements, ABBA, 200,000 calls; this host has no C toolchain, so the harness
below was not run). Ratio of ticks per call, after/before the change: `array`
0.746, `calls` 0.671, `branch` 0.980, `mix` 1.002 (noise control — it has no
eligible form). Division forms have no timing row because the harness refuses a
function whose fixups reach the fault helpers. Artifacts: 23 accepted Linux
images `.text` 9,811 → 9,403 bytes (−4.16%), no image larger. Details, code
placement ranges and reproduction: [N2 backend §12](../../docs/N2_NATIVE_BACKEND.md).

## Additional workload families (N2.1 vs N2.2)

The same driver and runner now accept `--workload mix|branch|array|calls`. The three new workloads compare direct and generated GCC only (`--htmlk-only` required); C++ and Rust independent references remain available for `mix` only. All four use runtime-dependent inputs, 64 rounds/call and a distinct independent Python oracle. The array workload uses statically in-range literal indices, **not** dynamically guarded accesses. The calls workload permits the exact contiguous `mix` and `step` code group; the extraction still refuses all external fixups, checks the actual ELF and object bytes, and does not introduce a general function export. GCC may inline the internal call or scalarize arrays; those are legitimate optimization advantages, not equivalent instruction counts.

```sh
for workload in mix branch array calls; do
  taskset -c 2 python3 scripts/benchmark_compute.py --workload "$workload" --htmlk-only --calls 50000 --trials 9 --out "/tmp/$workload.json"
done
```

[Raw measurements](workload-comparison-20261212.json): N2.1 (`032aa9d`) versus exact N2.2 PR #182 compiler (`d387664`); ABBA batches, four workloads each, same CPU affinity/host, 9 trials/backend, 50,000 calls. Exact compiler and harness hashes, samples, environment and checksums included. All outputs matched the oracle. These are descriptive shared-host measurements; the host load/frequency and instruction alignment are not controlled. Code byte counts for `calls` include both functions.

| Workload | N2.1 direct/GCC CPU ratio A / B | N2.2 ratio A / B | Native text bytes N2.1 -> N2.2 |
| --- | ---: | ---: | ---: |
| mix | 1.265 / 1.284 | 1.199 / 1.106 | 232 -> 184 |
| branch | 1.936 / 1.867 | 1.896 / 1.894 | 205 -> 144 |
| array | 2.387 / 4.180 | 3.956 / 3.949 | 406 -> 333 |
| calls | 4.050 / 4.183 | 3.728 / 3.738 | 204 -> 155 |

The compact backend reduced code bytes in every workload. Arithmetic and calls ratios improved in both pairs; branch is mixed, and array has a large baseline spread, so neither is a reproducible speed improvement. In particular the earlier near-GCC arithmetic result does not generalize to array-heavy or call-heavy workloads. Inspect literal array addressing and register traffic next; do not weaken runtime guards. Dynamic-index compute timing needs a separately validated harness that handles fault-helper references safely. No QEMU/physical hardware or general performance claim.

## N2.9 register-direct operands, register loop counters and a wide-literal pool (N2.0 → N2.9 on one host)

Refs [#118](https://github.com/Eun-si123/html-kernel-os/issues/118). This slice
changes instruction selection only, on the direct **Linux** emitter. It is the
first one measured on a host with a real C/C++/Rust toolchain, so the same table
carries `gcc -O2`, `g++ -O2` and `rustc opt-level=2` under identical conditions
(the earlier rows in this file could not: their host had no C compiler).

Three decisions in `compiler/native_x86.py`, all behind the existing Linux-only
gate, all with the same fallback when they do not apply:

* **Register-direct operand.** When the second operand of `+ - * & | ^` or of a
  comparison already lives in a register — a register scalar home (N2.5), a
  statically indexed element in a register (N2.7), or a pooled literal — the
  instruction names that register instead of copying it into `RCX`
  (`MOV RCX,R12; XOR RAX,RCX` → `XOR RAX,R12`). Division, remainder and shifts
  keep `RCX` because the encoding requires it.
* **Loop counters in registers.** A bounded `<repeat>`/`<while>` counter takes a
  callee-saved register nobody else holds and emits `CMP reg, count` /
  `INC reg` instead of `CMP [rbp-x], count` / `ADD [rbp-x], 1`. `ADD [mem], 1`
  is a load, an add and a store whose latency sits on a per-iteration dependency
  chain; a loop with no register left keeps its slot and its frame layout.
* **Wide-literal pool.** A literal that no sign-extended imm32 encodes and that
  the expanded program uses at least twice is loaded once in the prologue
  (`MOVABS`) and named as the operand, replacing a ten-byte `MOVABS RCX, imm64`
  plus a copy at every use.

Plus two peepholes: `(x & mask) == 0` / `!= 0` becomes one `TEST r64, imm32`
(the `AND` already set the flags), and `CMP r64, 0` becomes `TEST r64, r64`.

### Method

`benchmarks/compute/measure.py` wraps the unchanged repository runner. This host
quantises `CLOCK_PROCESS_CPUTIME_ID` (the runner's own 17-call edge check reads
exactly 0 ns), so the wrapper keeps every fixture, extraction check, oracle,
shuffle and per-trial output validation and relaxes only that clock rule;
`CLOCK_MONOTONIC_RAW` around the call loop is the recorded metric, and the
process-CPU sample is stored as observed. It adds median/Q1/Q3/IQR per backend
and the compiled size of the timed function.

```sh
# same CPU for every run; a new output path each time
taskset -c 3 python3 benchmarks/compute/measure.py \
  --calls 50000 --trials 21 --workload mix --out /tmp/n29-mix.json
for workload in branch array calls; do
  taskset -c 3 python3 benchmarks/compute/measure.py --calls 50000 --trials 21 \
    --workload "$workload" --htmlk-only --out "/tmp/n29-$workload.json"
done
```

Each of the four compiler revisions was built from its own git worktree and run
twice per workload in a pyramid order (N2.0 A, N2.4 A, N2.8 A, N2.9 A, N2.9 B,
N2.8 B, N2.4 B, N2.0 B), 21 trials per backend per run, 50,000 calls, 64
rounds/call, seed 20261212, CPU affinity 3. Host: AMD EPYC 9R14 (4 vCPU guest),
Linux 6.12.118-guest-1.2, Python 3.12.16, GCC/G++ 14.2.0, rustc 1.93.1; the
guest image ships no C toolchain, so the compilers are the Debian packages
extracted into a local root and driven through wrappers — the binaries, flags and
versions are recorded, and nothing else differs between the columns. Every trial
matched the independent Python oracle with empty stderr, and the 0, `u64::MAX`
and selected-seed edge checks passed for every backend. The image has no
frequency or exclusive-core control; a dependent-add chain measured 3.66 GHz on
the same CPU during the session, and the per-iteration cycle counts below use
that figure. Raw samples, per-round medians/IQR, compiler hashes, flags and host
state: [n29-20261213.json](n29-20261213.json).

### Results — median wall clock per 50,000-call run (ms)

| Workload | N2.0 | N2.4 | N2.8 | N2.9 | gcc -O2 | N2.8→N2.9 | N2.0→N2.9 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 11.465 / 11.462 | 11.370 / 11.431 | 11.457 / 11.614 | 11.380 / 11.495 | 11.37–11.54 | −0.9% | −0.2% |
| branch | 12.215 / 12.250 | 10.850 / 10.557 | 8.640 / 8.604 | 7.721 / 7.723 | 6.61–6.62 | **−10.4%** | **−36.9%** |
| array | 12.472 / 12.483 | 6.765 / 6.699 | 4.753 / 4.768 | 4.425 / 4.429 | 4.41–4.45 | **−7.0%** | **−64.5%** |
| calls | 9.657 / 9.682 | 5.237 / 5.273 | 3.610 / 3.609 | 3.608 / 3.597 | 3.50–3.53 | −0.2% | **−62.8%** |

`mix` uses the dedicated 31-trial re-run (N2.0 11.465 / 11.462, N2.8 11.457 /
11.614, N2.9 11.380 / 11.495) because the pyramid's `mix` rounds drifted with the
host load; the two-point ratio is quoted from those pairs. Per-run IQR: 0.03–0.21
ms (0.3–1.8%) for the four workloads in all but the two `mix` rounds taken while
the host load rose, where it reached 0.41 ms. Every quoted difference is larger
than the IQR of both runs it compares, except `mix` and `calls` — there the
change is inside the noise and is quoted as no measurable difference.

Compiled size of the timed function (bytes), same four revisions:

| Workload | N2.0 | N2.4 | N2.8 | N2.9 | gcc | g++ | rustc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 349 | 184 | 156 | 155 | 112 | 111 | 136 |
| branch | 264 | 144 | 132 | 128 | 61 | — | — |
| array | 484 | 191 | 170 | 158 | 67 | — | — |
| calls | 253 | 178 | 177 | 170 | 56 | — | — |

### Interpretation, and what this does not say

At 3.66 GHz the four N2.9 measurements are 13.0, 8.8, 5.1 and 4.1 cycles per
64-round iteration. `mix` is **exactly its own arithmetic chain**: `(v ^ (v>>30))`
costs `SHR`+`XOR`+`IMUL` = 5 cycles, twice, plus `SHR`+`XOR`+`ADD` = 3, and all
four backends sit on that 13-cycle floor within noise (gcc, g++ and rustc
included). That is why the historical 22.02 ms → 11.74 ms pair from the Ryzen
5 5625U host is **not** reproduced here: on this microarchitecture a spilled
loop-carried value is forwarded without extending the chain, so the same code
that was 1.87× GCC on the mobile part is at parity on this server part, and
`mix` cannot show a compiler-side improvement at all. The other three workloads
are the ones with headroom, and they are where N2.6–N2.9 moved.

`array` and `calls` are now at GCC/G++/Rust parity (1.00× and 1.03×) and `mix` is
at the chain floor for every backend. `branch` is still 1.17× GCC: its loop is
11 instructions against GCC's 5 because GCC keeps `v` in one register and
updates it in place (`shr %rax` / `lea 0x1(%rax,%rax,2),%rax`), while this emitter
still copies through `RAX` and back for each `<set>`. Closing that needs a
destination-directed lowering (this module has no register allocator over the
expression tree), and it is left out of N2.9 deliberately.

Not claimed: any language ranking, whole-program speed, kernel/Ring3 timing, or
that these numbers transfer to another CPU. The `gcc`/`g++`/`rustc` columns are
real binaries built from the repository's own fixtures with the recorded flags,
but they are not the host distribution's toolchain build. Frequency, sibling
contention and code placement are not controlled; the numbers are descriptive
same-host, same-driver comparisons.

## Compound-condition workload (2026-12-14)

[compound.html](compound.html) uses the same 64-round mixing structure,
but branches on three bit tests joined by AND/OR. The Linux direct backend
now emits comparison-controlled branches recursively through AND, OR and
NOT, without materializing intermediate boolean integers. The original
evaluation order and short-circuit fault behavior remain mandatory.
Ring3 and kernel emission do not use this pass.

Reproduce with the existing runner (new report path for each invocation):

```sh
taskset -c 2 python3 scripts/benchmark_compute.py --workload compound --htmlk-only --calls 50000 --trials 21 --out /tmp/compound-report.json
```

The baseline is main at `d25aeb5bc0cfdf4369aea44d032ff21702be243b`
with only the new benchmark fixture and oracle copied in. On the same
Ryzen 5 5625U, CPU 2, the run order was before A, after A, after B,
before B. Each run checked the independent Python oracle for every
timed invocation, including the shared checksum 17008950545282478796.
The [raw report](compound-20261214.json) records all samples and hashes.

| Run | Direct median CPU ms | GCC median CPU ms | Direct function bytes |
| --- | ---: | ---: | ---: |
| Before A | 20.112 | 10.514 | 229 |
| After A | 15.062 | 10.078 | 154 |
| After B | 15.161 | 10.186 | 154 |
| Before B | 19.278 | 10.075 | 229 |

The two matched reductions in CPU time are 25.1% and 21.4%;
function size decreases 32.8%. GCC remains faster. This is one
input-dependent compound-branch workload on a shared host, not a
whole-program, kernel, or general language performance claim.

## Cumulative native comparison across all four backends (2026-12-14)

The four additional workloads now have independent C++ and Rust fixtures.
The same driver and Python oracle validate every invocation; the references
use unsigned wrapping arithmetic, and the compiler may inline the helper
in the calls fixture. This measures the full workload, not isolated call
overhead. No public ABI or arbitrary source runner was added.

Baseline `d25aeb5bc0cfdf4369aea44d032ff21702be243b` (#231);
candidate `686aa603ed4463c3b4cac4e2c7eb570439c06653` (#236 head, not yet
merged at measurement time) includes compound conditions, countdown
repeat loops and indexed addressing. The array fixture here uses static
indices, so it does not isolate the indexed-addressing optimization.
The same updated harness and fixtures were copied into the baseline
worktree; compiler sources remained unchanged. All five workloads
passed on both revisions. Each run used 50,000 calls, 21 trials/backend,
64 rounds/call and seed 20261212, pinned to CPU 2 on Ryzen 5 5625U.
Order: before A, after A, after B, before B. GCC/G++ 15.2.0,
rustc 1.93.1; existing -O2/opt-level=2 flags. Shared host with
variable load, not frequency-controlled.

| Workload | Before direct | After direct | GCC | G++ | Rust | Direct bytes before/after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 12.609 | 12.357 | 12.362 | 12.343 | 12.358 | 155/143 |
| branch | 12.438 | 11.964 | 8.469 | 8.512 | 8.961 | 128/116 |
| array | 5.255 | 5.248 | 4.710 | 4.706 | 4.725 | 158/145 |
| calls | 5.440 | 4.612 | 4.125 | 4.135 | 4.118 | 170/158 |
| compound | 20.109 | 14.166 | 10.527 | 10.172 | 9.367 | 229/142 |

Times are milliseconds, arithmetic means of the two per-condition
median CPU times; reference columns are from the candidate runs.
The initial session used four backends for mix only and direct/GCC
for the other fixtures. Both sessions show ~29.6% lower CPU time
for compound, and lower times for calls (8.2% and 15.2%) and branch
(11.8% and 3.8%). Mix/array changes are inconsistent or small:
no reliable improvement claimed. All raw samples and hashes are in
[cumulative-20261214.json](cumulative-20261214.json). Do not compare
these directly with the historical EPYC guest results or generalize
them to other programs.

Disassembly of the exact candidate function bytes versus generated
C compiled by GCC -O2 identifies concrete remaining opportunities:
- Branch/compound: the native loop copies the scalar home R12 to RAX
  and back on both arms, and emits LEA plus ADD for 3*v+1. GCC updates
  its value register directly and combines multiplication and addition
  into one LEA with displacement.
- Calls: the helper is already inlined, but the native loop still
  pushes two arguments and pops them into R8/R9, and materializes a
  wide constant each iteration. GCC hoists the constant and has no
  argument spills in this loop.
- Array: the native static-element homes consume all five available
  callee-saved registers; the counter spills to the stack. GCC keeps
  the loop state and counter in registers.

These are observed instruction sequences, not hardware-counter proof
of causation. Prioritize narrowly verified destination-directed scalar
updates and inline-argument placement; neither optimization is part
of this comparison-only change.

## Whole-program corpus with independent C++ and Rust references (2026-12-14)

The whole-program runner (`scripts/benchmark_native.py`) now measures the
fourteen fixed programs in `examples/algorithms/` against **four** backends:
direct emission, generated C through GCC, and independent C++20 and Rust
implementations of the same computation in
[programs/](programs/README.md). Every backend must reproduce the independent
Python oracle's stdout byte for byte with empty stderr and exit status 0 on
every build, warm-up and timed launch, or the run aborts.

```sh
# All fourteen programs, four backends, ABBA-ordered timed runs.
taskset -c 2 python3 scripts/benchmark_native.py --builds 5 --runs 40 --out /tmp/programs.json
# Kernels, four backends, ABBA-ordered trials.
taskset -c 2 python3 scripts/benchmark_compute.py --workload branch --calls 50000 --trials 16 --out /tmp/branch.json
# Static instruction counts of the exported benchmark function.
python3 scripts/bench_disasm.py --out /tmp/disasm.json
```

- Successive timed runs (and successive kernel trials) alternate forward and
  reversed backend order, so an **even** run/trial count forms complete ABBA
  blocks; build order is shuffled with the seed. The report records the actual
  count and the ordering rule.
- Reports now carry `text_bytes` (the `.text` section size of each executable,
  measured with `objcopy`) next to the whole-file `artifact_bytes`, and the
  direct backend still records the exact emitted code length.
- Temporary artifacts are deleted after each program, so peak temporary usage is
  one program's binaries rather than the whole corpus (a Rust binary is ~4.5 MB).
- The whole-process numbers are launch-dominated: HTMLK bounds a program to
  20,000 runtime steps, so process startup is most of every corpus measurement.
  The kernel section above is the computation comparison; see
  [docs/PERFORMANCE.md](../../docs/PERFORMANCE.md#n5--whole-program-corpus-and-fixed-kernels-against-c-c-and-rust-2026-12-14)
  for the 2026-12-14 results and limits.

## Runtime-guarded array, non-inlined call and bytes-streaming kernels (2026-12-30)

Three more fixed workloads extend the same driver, oracle validation, ABBA
order and function-only extraction to measurement categories the earlier
kernels could not reach. They add no compiler change and claim no timing table
here: CI checks extraction and correctness only, and any local timing is a
descriptive shared-host observation, not a performance threshold.

```sh
for workload in dyn-array noninline stream; do
  taskset -c 2 python3 scripts/benchmark_compute.py --htmlk-only \
    --workload "$workload" --calls 50000 --trials 9 --out "/tmp/$workload.json"
done
```

- **`dyn-array`** fills a 64-entry `u64` array in a provably bounded loop, then
  runs 64 rounds of a data-dependent indexed load and store (`a[j]`) where `j`
  advances by `1..8` and wraps with `if j >= 64: j -= 64`. The compiler's
  interval proof does not cover that wrap, so both dynamic accesses keep the
  emitted runtime guard (`CMP/JAE` to the `fault_array_bounds` helper) while the
  fill accesses are proven and unguarded. The C++ and Rust references use the
  same unbounded-by-language index into a local array.
- **`noninline`** computes the exact arithmetic of `calls` (`step(v, v >> 17)
  = (v ^ (v >> 17)) * 3 + 0x9e3779b97f4a7c15`, 64 times) but `step` has a
  leading `<let>`, so it is not the single-return expression the emitter
  inlines. Each round is a real `call`/`ret` into a framed helper, which the
  `calls` fixture cannot measure because its `step` is inlined. The C++
  reference marks `step` `noinline` and the Rust reference `#[inline(never)]`;
  GCC on the generated C is still free to inline it, which is a legitimate
  compiler advantage rather than an equivalent instruction count.
- **`stream`** fills a 1024-byte `<bytes>` buffer in a provably bounded loop,
  then sums its bytes sequentially in eight passes. The buffer and pass count
  are sized so a 50,000-call default run stays comparable to the other kernels;
  the 64 KiB × 64-round whole-program case remains in the history above. The
  reference compilers' `-O2`/`opt-level=2` may vectorize these byte loops,
  which is again a real optimization advantage and is recorded as such, not
  hidden.

A recursive fixture is deliberately not included. A recursive HTMLK function's
prologue tests the process-wide depth counter in `R14`, which the emitted
entry code (`_start`) initialises to zero. The extracted function region is
linked into the shared C driver without that entry code, so a recursive
function is not a self-contained region and its guard would read whatever the
driver left in `R14`. The non-inlined call measures call/frame overhead without
that hidden entry dependency.

### Guarded extraction rule

`function_bytes(..., external_helpers=...)` is the only change to the
extraction contract. A rel32 branch or call from inside the extracted region
to an outside label is accepted only when that label is the compiler's own
`fault_array_bounds` helper (the sole name in `EXTERNAL_HELPERS`) and the
workload declares it. Its relative displacement is resolved to the helper's
real address in the emitted ELF, so the extracted bytes still equal the ELF
`.text` slice byte for byte. A declared helper must actually be referenced
from the region, and every other outside target (print, input, divide, data)
is still refused. The timing driver passes only in-range values — for
`dyn-array` the index is bounded by the fixture's own wrap logic — so the
trap path is never taken during a timed trial, and every trial's checksum is
still verified against the independent oracle.

The guard is real, not an ignorable fixup: a negative fixture whose index is
the raw argument (`a[x]` called with 64) traps on its original Linux ELF with
`HTMLK_ARRAY_BOUNDS` on stderr and exit status 66
(`test_guarded_kernel_traps_out_of_range_index`).
