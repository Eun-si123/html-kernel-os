# Reproducible HTMLK algorithm examples

These small deterministic Linux/x86-64 examples exercise the existing HTMLK language and its direct machine-code backend. They are not a new language feature, bootable kernels, or a random-number security certification.

| Example | What it demonstrates | Reference result |
| --- | --- | --- |
| [fibonacci.html](fibonacci.html) | Typed functions, arrays, bounded while loops | First ten Fibonacci numbers; even sum 44 |
| [rule30.html](rule30.html) | Rule 30 cellular automaton, LCG initialization, wraparound and bit operations | Eight rows; final digest 10238094510509154132 |
| [xoshiro256.html](xoshiro256.html) | SplitMix64 initialization, xoshiro256** state transitions, bit counts, histogram and multiword integer accumulation | 256 draws from seed 20261212; first value 17009303424486023864 |
| [monte-carlo-pi.html](monte-carlo-pi.html) | A focused use of the same PRNG, integer coordinates and circle-membership tests | 105 of 128 points inside; scaled estimate 32812 (3.2812) |

## Build and run

From the repository root on x86-64 Linux, using Python 3:

```sh
python3 scripts/htmlk_check.py examples/algorithms/xoshiro256.html --target linux
python3 compiler/native_x86.py examples/algorithms/xoshiro256.html --out /tmp/htmlk-xoshiro
/tmp/htmlk-xoshiro
```

The direct backend emits an ELF executable without invoking a C compiler, assembler or linker. For the other backend, use the existing CLI (GCC required):

```sh
python3 scripts/htmlk.py run examples/algorithms/xoshiro256.html
```

Each print emits a newline; Rule 30 therefore prints individual cells on separate lines. The reported integer mean is the floor of the full 128-bit sum divided by 256. The fixed-point pi output is truncated to four decimal places. Both PRNG examples use fixed seeds and are deterministic; they are **not** cryptographically secure, and these small statistics do not establish random-number quality. No timing-based or hardware entropy source is involved.

## Reproduce the checks

```sh
python3 -m unittest discover -s tests -p test_algorithm_examples.py -v
```

[The test module](../../tests/test_algorithm_examples.py) independently computes the Fibonacci sequence, Rule 30 rows and digest, SplitMix64 and xoshiro256** reference transitions, summary statistics and Monte Carlo counts in Python. It requires exact stdout, empty stderr and successful exit from both actual Linux ELF execution paths (the GCC path is skipped if GCC is unavailable). On other host architectures the Linux execution tests are explicitly skipped; source checks still run. Instrumented copies print every one of 256 draws for each of three seeds (20261212, zero and the largest u64), and a changed Rule 30 seed must change the expected result. The existing CI discovers the tests without a new workflow. This is Linux userspace evidence only; QEMU boot, Ring 3 packaging and physical hardware are not tested here.

## Example provenance and corrections

The Fibonacci example comes from an owner-provided Pickle Agent example. The owner also supplied two Gemini Hydrogen examples generated using an HTMLK syntax description: a low-reasoning Rule 30 example and a high-reasoning xoshiro256** example. These were different tasks, not a controlled comparison of models or reasoning settings. No model API or reasoning-setting verification was performed. Original Gemini source, as supplied, is retained under [test fixtures](../../tests/fixtures/agent-algorithms/), with SHA-256 checked by the tests.

- Rule 30 originally mixed u64 and u32 shift operands; its original is expected to fail the current type checker. Before canonical layout formatting, the sole semantic repair adds explicit u64 conversions to those two operands on one line.
- The original xoshiro example compiled and ran but contained two incorrect decimal SplitMix64 constants. The corrected example uses 13787848793156543929 (0xbf58476d1ce4e5b9) and 10723151780598845931 (0x94d049bb133111eb). The test reproduces the original output with its actual constants and distinguishes it from the corrected reference output. The xoshiro state transition itself required no change. All shipped examples use the verified canonical formatter; original fixture bytes remain unchanged. The tests compare the canonicalized minimal repairs and generated C, in addition to the independent execution oracles. The focused pi example is derived from the corrected source and removes unrelated reporting.
- The model-supplied predicted numeric outputs were not accepted as oracles. The independent reference computes the expected values, and tests compare actual executed output. This records a pair of qualitative examples, not evidence that HTMLK outperforms other languages or that any particular model is generally better.

Reference algorithms: [SplitMix64](https://prng.di.unimi.it/splitmix64.c) and [xoshiro256**](https://prng.di.unimi.it/xoshiro256starstar.c). The HTMLK source and Python tests independently implement their arithmetic and state transitions.
