# Independent C++20 and Rust equivalents of the fixed HTMLK programs

One `.cpp` and one `.rs` file per program in `examples/algorithms/`, used by
`scripts/benchmark_native.py` as the `g++ -O2` and `rustc -C opt-level=2`
backends. They implement the **same fixed computation** — same inputs, same
integer widths, same wrapping semantics, same output order — and nothing else:
no file or console input, no timing code, no argument parsing.

| Reference | Mirrors |
| --- | --- |
| `fibonacci.cpp` / `.rs` | `examples/algorithms/fibonacci.html` |
| `rule30.cpp` / `.rs` | `examples/algorithms/rule30.html` |
| `xoshiro256.cpp` / `.rs` | `examples/algorithms/xoshiro256.html` |
| `crc32.cpp` / `.rs` | `examples/algorithms/crc32.html` |
| `sort-search.cpp` / `.rs` | `examples/algorithms/sort-search.html` |
| `bitset-sieve.cpp` / `.rs` | `examples/algorithms/bitset-sieve.html` |
| `rle-roundtrip.cpp` / `.rs` | `examples/algorithms/rle-roundtrip.html` |
| `tiny-cpu.cpp` / `.rs` | `examples/algorithms/tiny-cpu.html` |
| `graph-bfs.cpp` / `.rs` | `examples/algorithms/graph-bfs.html` |
| `min-heap.cpp` / `.rs` | `examples/algorithms/min-heap.html` |
| `hash-table.cpp` / `.rs` | `examples/algorithms/hash-table.html` |
| `ring-buffer.cpp` / `.rs` | `examples/algorithms/ring-buffer.html` |
| `memory-pool.cpp` / `.rs` | `examples/algorithms/memory-pool.html` |

`monte-carlo-pi` reuses the existing
[monte_carlo.cpp](../../monte_carlo.cpp) and [monte_carlo.rs](../../monte_carlo.rs).

## Rules these files follow

- **Honest equivalence, not tuning.** Each file transcribes the HTMLK source's
  operations in order, with `uint64_t`/`u64` wraparound where HTMLK's default
  integer is `u64` and `uint32_t`/`u32` where the source declares `u32`. No
  lookup tables, precomputed results or algorithm substitutions that the HTMLK
  program does not perform.
- **No shared code.** The C++ and Rust files do not include or generate each
  other, the HTMLK source, or its generated C.
- **Correctness gate first.** The runner compares each backend's stdout against
  the Python oracle in `tests/` before any timing, on every launch.
- **Bounds are the program's own.** Where the HTMLK source bounds a loop with
  `max=`/`times=`, the reference may use the natural loop form because the bound
  is not reached for the fixed input; the output must still match exactly.

Build and check by hand:

```sh
g++ -std=c++20 -O2 -Wall -Wextra -Werror benchmarks/compute/programs/hash-table.cpp -o /tmp/hash-cpp && /tmp/hash-cpp
rustc --edition=2021 -C opt-level=2 -D warnings benchmarks/compute/programs/hash-table.rs -o /tmp/hash-rs && /tmp/hash-rs
python3 compiler/native_x86.py examples/algorithms/hash-table.html --out /tmp/hash-htmlk && /tmp/hash-htmlk
```
