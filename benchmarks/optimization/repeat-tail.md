# Linux native unindexed repeat countdown

Positive fixed-count repeat loops without an exposed index now initialize
the hidden counter to the count and decrement it at the tail, branching
back only when nonzero. Register counters use DEC/JNZ; stack counters
use ADD with sign-extended immediate -1 and JNZ. This removes the head
comparison and unconditional back edge. The iteration limit, body
evaluation order, break and continue semantics are unchanged. Zero-count
loops, indexed loops, while loops, Ring3 and kernel targets retain the
existing lowering. No new instruction encodings are required.

## Measured evidence (2026-12-14)

Baseline main: `40cbfb2bbe426afba773fbacbbaf23cb7375dd0d`.
The existing function-only benchmark runner checks the Python oracle
for every timed call sequence. Both sessions pinned CPU 2 on the same
Ryzen 5 5625U; 50,000 calls per sample, 21 samples per backend per run,
64 rounds per call; order before A, after A, after B, before B for each
workload. The first session overlapped local regression tests, so the
table uses the confirmation session started after those tests completed.
Both sessions are preserved in the [raw report](repeat-tail-20261214.json)
with exact source hashes, timings and host configuration.

| Workload | Before A / B CPU ms | After A / B CPU ms | Matched CPU reduction A / B | Function bytes before / after |
| --- | ---: | ---: | ---: | ---: |
| mix | 11.472 / 11.439 | 11.147 / 11.393 | 2.83% / 0.40% | 155 / 143 |
| array | 5.230 / 5.173 | 5.096 / 5.084 | 2.56% / 1.72% | 158 / 145 |
| calls | 4.992 / 5.021 | 4.193 / 4.009 | 16.01% / 20.15% | 170 / 158 |
| branch | 11.242 / 11.265 | 10.434 / 10.252 | 7.19% / 8.99% | 128 / 116 |

The calls and branch fixtures improve in both sessions. Mix and array
changes are small and may be within measurement noise; no reliable
speedup is claimed for those workloads. The host is shared and CPU
frequency and sibling activity are not controlled. GCC remains faster
for the calls, array and branch confirmation fixtures. These are
function-loop measurements, not a whole-program or general language
speed claim.

Reproduce with the same fixture, compiler checkout and runner in
each condition; choose an allowed CPU and a new output path:

```sh
taskset -c 2 python3 scripts/benchmark_compute.py --workload calls --htmlk-only --calls 50000 --trials 21 --out /tmp/repeat-report.json
```

201 related tests passed locally. New regression checks cover counts
0, 1, 2, 63, 64, indexed for-loop boundaries, nested stack-counter
loops, continue and break. The existing native backend, Ring3, kernel,
operand optimization, algorithm and benchmark tests were included.
No new QEMU or hardware boot evidence is claimed.
