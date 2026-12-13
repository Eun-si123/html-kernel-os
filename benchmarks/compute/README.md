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
