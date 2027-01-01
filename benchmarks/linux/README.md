# Whole-program Linux benchmark fixtures (experimental)

Refs [#118](https://github.com/Eun-si123/html-kernel-os/issues/118) (N5 performance benchmark).
This is a small, committed, zero-external-dependency harness for fixed whole-program
Linux workloads. It is distinct from the fixed-kernel suite in
[benchmarks/compute](../compute/README.md) and from the 14-program C/C++/Rust corpus in
[scripts/benchmark_native.py](../../scripts/benchmark_native.py): every number here is a
**whole process** — child startup, stdin reads and output serialisation are inside the
timed interval.

## Reproduce

On a trusted x86-64 Linux host with Python 3.12+:

```sh
python3 -m unittest tests.test_benchmark_linux -v
# Choose a CPU in your own permitted affinity mask; the report path must be new.
taskset -c 2 python3 scripts/benchmark_linux.py --out /tmp/htmlk-linux.json
taskset -c 2 python3 scripts/benchmark_linux.py --htmlk-only --out /tmp/htmlk-linux-direct.json
taskset -c 2 python3 scripts/benchmark_linux.py --aa --trials 21 --out /tmp/htmlk-linux-aa.json
```

- `--htmlk-only` runs only the direct Linux ELF from `compiler/native_x86.py`.
- Without it, GCC, G++ and rustc reference columns are built when those tools exist on
  `PATH`. A missing tool or missing reference source is recorded as `unavailable` with a
  reason and never aborts the run; a present tool whose build fails is a hard error.
- `--order shuffle --seed N` selects seeded-shuffle trial ordering instead of ABBA.
  `--workloads a,b`, `--wordcount-bytes N`, `--sieve-n N`, `--tiny-cpu-limit N`,
  `--timeout S`, `--warmups N`, `--trials N` tune the run within fixed bounds.
- `--out` must be a **new** path (existing files, symlinks and missing parent
  directories are refused before any work; the report is written with exclusive create).

## Fixtures

| Fixture | Workload | Input (generated at run time) | Expected stdout | stdout sha256 |
| --- | --- | --- | --- | --- |
| [bytes-upper-loop.html](bytes-upper-loop.html) | 64 KiB bytes buffer × 64 rounds of `97 + i % 26` fill then `-32` | none | 6 B `65\n80\n` | `72cba03e8ecd3e86766b4414a0feb517a0a9032f5e88f832cac96a8499dc7d8e` |
| [fizzbuzz.html](fizzbuzz.html) | FizzBuzz over 1,000,000 lines | none | 6,274,073 B | `95195a65da8ddd2b9147e90a13efc6bade06c20a7c64a41b247d23a487e14d06` |
| [wordcount.html](wordcount.html) | `<read mode="word">` word and byte count over stdin | generated text (default 22 MiB) | 17 B `4352580\n18716093\n` | `ea05fa9a3f08379751130bc4c1f1e19824f230a89216dde1664ec9db3f81100e` |
| [sieve.html](sieve.html) | Eratosthenes sieve (bitset in a 1,562,501-word `u64` array) over 2..n for the stdin limit n; prints prime count and prime sum | generated decimal n + newline (default 100,000,000) | 24 B `5761455\n279209790387276\n` | `c3fc390500d8870b53ecf36983cfddd4fb93a11a32862bd3f33c9c5df72f8867` |
| [tiny-cpu.html](tiny-cpu.html) | Bounded virtual CPU interpreter (the eight-opcode ISA of `examples/algorithms/tiny-cpu.html`) running a fixed ten-word guest program that sums 1..limit; prints guest status, step count, program counter, four registers and sixteen memory cells | generated `fuel limit` + newline (default `20000016 5000000`) | 92 B (23 lines, `0\n20000006\n10\n5000001\n12500002500000\n…`) | `9e7de317e61ce33721d552dde35cd5a4dd0ead64500a571b292e3ce5ef8cf2d7` |

The three HTML fixtures `bytes-upper-loop`, `fizzbuzz` and `wordcount` are byte-identical
to the audit fixtures whose hashes are cited in the 2026-12-20 and 2026-12-21 sections of
[docs/PERFORMANCE.md](../../docs/PERFORMANCE.md): `5a625519…`, `902d18b4…`, `f5d376a3…`.
`sieve` is an algorithm-centred (compute-heavy) whole-process workload added 2026-12-31:
its stdin is a single runtime value so a reference compiler cannot fold the fixed answer,
its output is 24 bytes so output serialisation does not dominate, and its default
`n = 100,000,000` runs for a measurable time (roughly 1.1 s on the direct backend and
0.7 s for the G++ `-O2` reference on one shared host — a descriptive single observation,
not a recorded ledger entry).

**Wordcount input formula (no large input files are committed).** `wordcount_text(size)`
cycles the 20 Greek words `alpha beta gamma delta epsilon zeta eta theta iota kappa
lambda mu nu xi omicron pi rho sigma tau upsilon`, separates words with one space and
writes a newline after every 12th word, then truncates to exactly `size` bytes. The
default `size` is 22 MiB (`23068672` bytes), sha256
`4a26a79b1b74577f4333a9209fb14b81d089e969edea8f16fccca4f8090dd466` — the same generator
and hash as the recorded 22 MiB audit text. `--wordcount-bytes` changes the size within
`[1024, 67108864]`.

**Sieve input (no input file is committed).** `sieve_input(n)` is the ASCII decimal `n`
followed by one newline, so the default input is 10 bytes `100000000\n` (sha256
`58b91a9ac77798a99aa0b71e99ce203c72f7dfd33d54e5fb2e6fdeec5379c95b`). `--sieve-n` changes
`n` within `[2, 100000000]`; the fixture's `u64` bitset array is sized for the maximum
(the index `n / 64` must stay below 1,562,501). The independent Python oracle runs the
same sieve in a `bytearray` and prints the prime count and the sum of the primes.

**Tiny-cpu input (no input file is committed).** `tiny_cpu_input(limit)` writes the
interpreter step budget `4 * limit + 16`, one space, the guest loop count `limit`, and a
newline, so the default `limit = 5,000,000` is the 17-byte stdin `20000016 5000000\n`
(sha256 `689ec6e9b6f5952ec95cec6abbacbb4c02aeb269a12199c0bd08e0ee041db7d3`).
`--tiny-cpu-limit` changes `limit` within `[1, 10000000]`. The guest program is the
fixture's compile-time array (`LDI r1,0; LDI r0,1; LDI r3,1; LOAD r2,15; ADD r1,r0;
SUB r2,r3; ADD r0,r3; JNZ r2,4; STORE r1,0; HALT`): it reads `limit` from guest memory
cell 15, adds `1..limit` into cell 0 and halts after `4 * limit + 6` fetched instructions
(status 0). Both `fuel` and `limit` are runtime values, so no reference compiler can fold
the answer. The independent Python oracle is a step-by-step interpreter of the same
eight-opcode ISA under the same fuel bound and prints the same 23 integers. This fixture
has no independent C++/Rust reference sources: the `gcc` row is generated C from the
HTMLK source, while `g++` and `rustc` rows report `unavailable` ("no independent
reference source") on hosts that have those tools.

The optional [C++20](bytes-upper-loop.cpp) and [Rust](bytes-upper-loop.rs) reference
sources (`.cpp` / `.rs` beside each fixture) are independent implementations of the same
computation, not translations of the generated C.

## Oracle and correctness gate

Each workload has an independent Python oracle in
[scripts/benchmark_linux.py](../../scripts/benchmark_linux.py). Before any timing, the
harness builds every selected backend binary, runs it once with the generated stdin, and
requires exit status 0, stdout byte-for-byte equal to the oracle, and empty stderr. Any
mismatch aborts the entire run **before a JSON report is written** (fail closed). During
timed trials stdout/stderr are redirected to `/dev/null` and stdin is read from a fresh
file descriptor on the page-cached input file, so parent-side pipe reads do not enter the
measured interval; correctness is guaranteed by the pre-timing validation of the same
unchanged binaries.

## Method

- One build per backend per workload. `build_ns` is the whole build and `compile_ns` is the
  HTMLK compile stage alone: for `direct` it is `compiler.native_x86.compile_source(text)`
  (the ELF write is inside `build_ns` only), for `gcc` it is the generated-C step
  `compiler.htmlk.compile_html(text, target="linux")` (part of that backend's build), and
  `g++`/`rustc` rows record `null` because their committed independent sources have no
  HTMLK compile stage. `artifact_bytes` and `.text` size are recorded. For reference ELFs
  `.text` is parsed from the ELF64 section table in pure Python (no binutils dependency);
  the direct image has no section table, so it records its exact emitted code length
  (`text_bytes` = `emitted_text_bytes`).
- Peak memory: `peak_rss` is the child's peak resident set in KiB, recorded as the highest
  `VmHWM` read from `/proc/<pid>/status` while the process runs. It is measured in
  **untimed probe runs** — `RSS_PROBES` (3) fresh processes per backend per workload, after
  every timed trial so sampling cannot perturb wall or child CPU — and reported as median,
  min, max and all samples. `VmHWM` is the child's own high-water mark; the fixtures do not
  fork, so it is that one process. `wait4`'s `ru_maxrss` is deliberately not used, for two
  measured reasons: Linux carries a forked child's high-water RSS from its parent, so a
  2,392-byte static ELF spawned from this harness reports the harness's own resident set
  (~60 MB), and the kernel's batched per-CPU RSS counters make `ru_maxrss` read 0 for a
  process with only a few dozen page faults (measured: 0 KiB for four of the five fixtures,
  12,160 KiB for `sieve`). A sample counts only once `/proc/<pid>/status` shows the target
  program's own name: before the child has `exec`'d it still shows the harness's shared
  mm, whose `VmHWM` is the harness's resident set (measured: 247 such samples, up to the
  harness's ~20 MB, when the harness and child share one CPU). A program that ends before
  the first sample is re-run (up to `RSS_PROBE_ATTEMPTS` = 3); if no sample lands at all —
  a sub-millisecond program pinned to the harness's CPU, which the polling parent starves
  until it is a zombie — `peak_rss` is `null` and `peak_rss_unavailable` says why. A value
  sampled only up to the last read before exit is a lower bound on the true peak.
- `warmups` full rounds (default 3), then `trials` independent timed samples per backend
  (default 21, allowed 3–51).
- Ordering: default `abba` runs even trials in forward backend order and odd trials in
  reverse order (an even trial count gives complete ABBA blocks); `shuffle` shuffles the
  backend order per trial with `--seed`. The exact per-trial schedule is stored in JSON.
- Timing: `os.posix_spawn` with stdin/stdout/stderr redirected; wall time is measured
  from spawn return to the `wait4` reap, child CPU is `ru_utime + ru_stime` from `wait4`.
  A per-process timeout kills the child with `SIGKILL` (default 30 s, allowed 1–120 s);
  compilation has a fixed 120 s timeout.
- A/A noise floor: `--aa` adds an extra arm where `direct_a` and `direct_b` execute the
  same direct binary under the same ordering rule. Its median ratio is that session's
  measurement noise floor, not a comparison.
- Statistics: median, min, max and all raw samples per backend; ratios are direct median
  divided by the reference median.

## Backends, flags and linkage

| Backend | Build | Flags | Linkage |
| --- | --- | --- | --- |
| `direct` | `compiler.native_x86.compile_source(text)` written as an ELF | — | static ELF emitted by HTMLK |
| `gcc` | generated C from `compiler.htmlk.compile_html(text, target="linux")` | `-std=c11 -O2 -static -Wall -Wextra` | static ELF (`-static`) |
| `g++` | independent `benchmarks/linux/<name>.cpp` | `-std=c++20 -O2 -Wall -Wextra -Werror` | default target linkage (dynamic glibc/libstdc++) |
| `rustc` | independent `benchmarks/linux/<name>.rs` | `--edition=2021 -C opt-level=2 -D warnings` | rustc default linkage (dynamic glibc on `x86_64-unknown-linux-gnu`) |

Only `gcc` is a static-vs-static whole-program pairing with `direct`; `g++` and `rustc`
rows include dynamic-loader and language-runtime startup, so read them with that linkage
in mind. Reference compilers may also evaluate fixed-input workloads at compile time
(observed: rustc `opt-level=2` reduced `bytes-upper-loop` to a sub-millisecond binary);
such a row measures the optimized fixed program, not the algorithm's runtime.
`--htmlk-only` omits reference backends entirely.

## JSON report (schema 2)

Recorded fields:

- `head`, `harness_sha256`, `htmlk_only`, `aa_enabled`, `seed`, `trials`, `warmups`,
  `order`, `wordcount_bytes`, `sieve_n`, `timeout_s`, `compile_timeout_s`, `flags`
- `host`: CPU model, microcode, CPU count, kernel, machine, Python version, affinity
  mask, cpufreq governor/min/max when available, `load_before` / `load_after`
- `backends`: per-backend availability status, path, version, linkage, or unavailable
  reason
- `source_sha256`: chosen fixtures, C++/Rust reference sources and every `compiler/*.py`
- `cases`: source hash, args, input bytes/sha256, expected stdout bytes/sha256,
  `order_schedule`, per-backend `build_ns`, `compile_ns` (HTMLK compile stage only, `null`
  where the backend has none), artifact and `.text` bytes, `run` and `child_cpu` statistics
  (nanoseconds), `peak_rss` statistics (KiB, from the untimed `VmHWM` probes, or `null`
  with `peak_rss_unavailable` when no sample landed), `ratios`, and the optional `aa`
  block

Schema 2 (2027-01-01) added `compile_ns` and `peak_rss`; every schema-1 field keeps its
name and meaning.

## Confounders (exact list)

- **Startup is inside every number**: exec, page faults, static vs dynamic loader,
  libc / Rust runtime initialisation. Small workloads are launch-dominated.
- **Shared host**: other tenants, load, SMT siblings, frequency scaling/turbo, thermal
  state; no exclusive CPU or frequency control. `taskset -c N` only pins affinity; the
  JSON records CPU/microcode/kernel/load/affinity so readers can judge comparability.
- **ASLR, code layout/alignment and path lengths** vary by host and build.
- **Page cache**: inputs are generated to a temp file before timing and read per run;
  warmups warm the cache, but eviction or a cold cache changes results. Wordcount
  measures reading from page cache, not disk.
- **stdout/stderr go to `/dev/null`** during timing: the child still formats and writes
  all bytes, but `/dev/null` discards them; capturing to a pipe/file would add
  parent-side copy cost. Output correctness is validated separately beforehand.
- **Build time is not run time**; each backend is built once, not across repeated builds.
- **Compiler versions, flags and compile-time evaluation** differ by tool and host
  (see Backends, flags and linkage). GCC `-O2` static includes libc startup and may
  inline or vectorize the generated C; that is legitimate reference behaviour.
- **Fixed inputs**: there is no runtime seed in these fixtures, so a compiler that proves
  the whole output may fold it away.
- **Clock and syscall noise**: differences below the recorded A/A noise floor or sample
  spread are not effects.
- **Peak RSS is a resident-set high-water mark sampled from `/proc`**, not allocated bytes:
  it depends on page-cache state, ASLR/layout and kernel accounting, and a program that
  ends before the last sample can only be reported as a lower bound.

## Why CI does not enforce timing thresholds

GitHub-hosted runners are shared, heterogeneous and noisy, so a timing threshold would
flake or reward a lucky host rather than compiler quality. CI runs only the unit tests in
[tests/test_benchmark_linux.py](../../tests/test_benchmark_linux.py): oracle
values/hashes, input-generator bounds, argument bounds, ABBA/shuffle schedules,
output-path guard, timeout enforcement, presence/unit/positivity of the `peak_rss` and
`compile_ns` fields, and — when a compiler exists on `PATH` — correctness of reference
builds or an honest `unavailable` status. No test asserts a time. Performance tables belong in dated sections of docs/PERFORMANCE.md, measured
manually on a pinned host with recorded metadata and an A/A noise floor. They are
same-host, same-session descriptive observations — not a language ranking, steady-state
CPU throughput, kernel/QEMU/browser timing, or transferable to another host.

## Limits

- Fixed repository-owned fixtures only; not an arbitrary source runner, no user code, no
  public callable ABI.
- One machine and affinity mask, whole-process wall and child CPU only: no hardware
  counters, memory-traffic or branch-miss measurements.
- Peak RSS is sampled in untimed probe runs (3 per backend) rather than recorded per timed
  trial; it is a resident-set high-water mark, not allocated bytes, and a value that stops
  being sampled before exit is a lower bound. A program shorter than one `/proc` read is
  re-run, not interpolated.
- Linkage differs between `direct`/`gcc` and `g++`/`rustc` (see above); the C++/Rust
  references are independent same-computation programs, not translations.
- The wordcount oracle uses Python `bytes.split()` on the generated ASCII text (letters,
  spaces, newlines); the fixture's `<read mode="word">` semantics agree on this input.
