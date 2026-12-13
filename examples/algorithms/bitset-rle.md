# Bounded sieve and run-length encoding

These examples use existing HTMLK syntax and compile to real Linux x86-64
executables. They take compile-time input literals, not external files.

## Bitset sieve

[bitset-sieve.html](bitset-sieve.html) implements the Sieve of Eratosthenes
for an inclusive upper bound between 0 and 127. Two u64 array elements
(16 bytes of flag storage, not total program memory) represent composite
flags. Zero and one are marked initially. Multiples are marked starting
at p*p for primes up to 11. The output is the ordered primes, then their
count and sum. The default upper bound yields 31 primes with sum 1720.

## RLE round trip

[rle-roundtrip.html](rle-roundtrip.html) encodes up to 32 bytes as
(value, count) pairs, then reconstructs the original sequence into a
separate bounded array. Output is the run count, alternating values and
counts, decoded length, and each decoded byte. Input elements must be
0..255 and the logical length must match the input declaration. For
empty input, a dummy element backs a logical length of zero. The
decoder consumes only pairs produced by this encoder, not untrusted
compressed streams. The representation uses u32/u64 arrays, not a
serialized byte format; it does not claim file compression or memory
savings. RLE can expand incompressible data.

## Reproduce

From the repository root:

```sh
python3 scripts/htmlk.py run examples/algorithms/bitset-sieve.html --native
python3 scripts/htmlk.py run examples/algorithms/rle-roundtrip.html --native
python3 -m unittest tests.test_bitset_rle_examples -v
```

The independent tests exhaust all 128 sieve upper bounds using trial
division and 24 RLE input cases using Python itertools.groupby. Both
actual Linux execution paths must match exact stdout, have empty stderr,
and exit successfully. The generated-C route additionally uses GCC
undefined-behavior sanitization. There are 304 input/backend executions
when both toolchains are available. This is Linux userspace validation,
not a QEMU, Ring3, physical-hardware, performance, or security result.
