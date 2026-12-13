# Direct indexed-array addressing on Linux

For a scalar array with a dynamically checked index that already resides
in a callee-saved scalar register, the Linux native backend compares that
register directly against the array length and uses it as the scaled
index. The register remains valid while computing the stored value,
including non-inlined calls. Other indices retain their existing
evaluation and guard. For a computed index, a nonfaulting leaf value
can be stored from its register home or RCX without spilling the index;
other values still use the original stack-preserving path.

All runtime bounds checks remain. Index evaluation and validation
precede evaluation of the value being stored, including competing
faults. Struct row scaling remains on its existing checked path.
Ring3 and kernel targets retain the prior lowering.

## Evidence (2026-12-14)

Baseline: `63aedddbdf2fbb5a34c34b54a663edbb3281e8a9`.
The [fixed fixture](indexed-array.html) performs 1,024 iterations of
dynamic array reads, writes, and unsigned mixing. Every execution must
match the independently computed Python oracle for all 17 output words.

| Metric | Before | After |
| --- | ---: | ---: |
| ELF text bytes | 513 | 500 |
| ELF file bytes | 875 | 859 |
| Run A median child CPU time (microseconds) | 403 | 284 |
| Run B median child CPU time (microseconds) | 229 | 207 |

The code shrinks by 13 bytes (2.5% of ELF text). The timing sample
includes process startup and output, and the host had substantial
background load. The baseline varied sharply between A and B, so
these timings are not reliable evidence of a steady-state speedup.
No speedup is claimed. The [raw report](indexed-array-20261214.json)
includes all 804 measured executions (plus 10 untimed warmups),
artifact/compiler hashes, and host metadata.

Reproduce from the candidate checkout with a trusted baseline checkout
and a new report path (choose an available CPU):

```sh
taskset -c 2 python3 benchmarks/optimization/measure-indexed.py --before /path/to/baseline --samples 201 --out /tmp/indexed-report.json
```

214 related tests passed, including six new focused tests for direct
indexed encoding, stack fallback, non-inlined calls, aliasing,
competing index/value faults, and all four integer types. Existing
Linux, kernel, Ring3, algorithm, and benchmark tests were also run.
This is not new boot or hardware validation.
