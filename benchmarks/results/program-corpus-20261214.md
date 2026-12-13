# Whole-program cumulative native optimization audit (2026-12-14)

Nine existing algorithm examples, using identical trusted source inputs
and independent Python reference output. Both revisions validate stdout,
stderr and exit status on every build, warmup and timed run.
GCC uses generated C at -O2; independent C++/Rust references cover
Monte Carlo pi only. No arbitrary user/model code is executed.

Baseline: `d25aeb5bc0cfdf4369aea44d032ff21702be243b` (#231).
Candidate: `c9a21c06d35c4e501555f74a6795a02bc87db093` (#244 head;
includes pending #243/#244 changes). The baseline receives only the
same benchmark runner, source fixtures and oracle test modules, not
compiler changes. Both sessions use Ryzen 5 5625U, CPU 2, seed 118,
five builds and 31 timed launches per program/backend/run, order
before A, after A, after B, before B. Pilot and confirmation differ
only in moving the Linux-only resource import behind the host guard.
Shared host; frequency and sibling activity are uncontrolled.

## Confirmation results

Arithmetic means of the two per-condition medians. Native text excludes
ELF headers/data. Launch includes process startup, stdout capture and
validation. Child CPU time is recorded separately using RUSAGE_CHILDREN.
Build includes executable output; GCC also incurs translation and
external toolchain startup/link. Neither launch nor child CPU is
isolated computational throughput.

| Program | Native text bytes before/after | Native build ms before/after | Native launch ms before/after | GCC build ms | GCC launch ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| fibonacci | 703/676 | 1.851/2.062 | 1.380/1.392 | 53.536 | 1.613 |
| rule30 | 2131/1977 | 4.939/6.170 | 1.570/1.566 | 75.585 | 1.627 |
| xoshiro256 | 2730/2615 | 6.964/8.483 | 1.403/1.408 | 89.438 | 1.629 |
| monte-carlo-pi | 1510/1426 | 5.153/5.893 | 1.351/1.361 | 66.449 | 1.645 |
| crc32 | 619/607 | 1.952/2.389 | 1.305/1.307 | 57.196 | 1.615 |
| sort-search | 1229/1142 | 3.156/3.644 | 1.383/1.388 | 58.799 | 1.608 |
| bitset-sieve | 922/819 | 2.350/2.539 | 1.397/1.404 | 54.328 | 1.629 |
| rle-roundtrip | 1285/1158 | 2.930/3.408 | 1.416/1.472 | 61.710 | 1.731 |
| tiny-cpu | 2092/1875 | 4.617/5.033 | 1.409/1.397 | 67.278 | 1.631 |

All nine shrink in emitted code: aggregate text 13,221 to 12,295
bytes (7.0% smaller). Build medians increase for all nine (8.1% to
24.9% in confirmation), an observed trade-off from cumulative compiler
changes, not attribution to a single pass. Direct build medians remain
2.1–8.5 ms versus GCC 53.5–89.4 ms, a pipeline comparison rather than
optimizer throughput parity. Launch differences are generally small;
no general runtime speedup is established.

## RLE follow-up

Both original sessions showed higher child CPU for RLE (4.6% and
17.5%). A focused follow-up uses the fixed default RLE program, five
builds and 200 timed launches per backend/run, same ABBA order,
without other tests running concurrently.

| Run | Native child CPU ms | Native launch ms |
| --- | ---: | ---: |
| Before A | 0.1450 | 1.3929 |
| After A | 0.1440 | 1.3934 |
| After B | 0.1420 | 1.3861 |
| Before B | 0.1500 | 1.4017 |

The larger follow-up does not reproduce the apparent regression.
This does not rule out a compute-only regression; short fixture
measurements include process startup and output. All earlier
unfavorable samples are retained.

## Reproduction

```sh
taskset -c 2 python3 scripts/benchmark_native.py --builds 5 --runs 31 --out /tmp/htmlk-corpus.json
```

Focused follow-up, in each checkout:

```sh
taskset -c 2 python3 - <<'PYCODE'
import json
from scripts import benchmark_native as bench
expected = bench.cases()['rle-roundtrip']
bench.cases = lambda: {'rle-roundtrip': expected}
print(json.dumps(bench.run(5, 200, 118, False)))
PYCODE
```

[Raw report](program-corpus-20261214.json) retains both full sessions
and focused follow-up, totaling 6,560 timed launches, all checked
against independent expected output. Compiler, harness, source and
oracle hashes, compiler versions and complete sample arrays included.
Candidate passes 23 focused unittest methods covering the existing
algorithm reference suites and benchmark runner, including variable
inputs and edge cases. Documentation, feature contracts and agent
standards checks passed. No compiler, language limits, kernel or
Ring3 changes; no new hardware or QEMU boot evidence.
