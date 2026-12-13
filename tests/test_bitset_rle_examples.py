"""Independent execution oracles for bounded sieve and RLE examples."""
from itertools import groupby
from math import isqrt
from pathlib import Path
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

from compiler.htmlk import compile_html
from compiler.native_x86 import compile_source

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "algorithms"
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")


def source(name):
    return (EXAMPLES / name).read_text(encoding="utf-8")


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise AssertionError("input declaration changed: " + old)
    return text.replace(old, new)


def output(values):
    return "".join(f"{v}\n" for v in values).encode("ascii")


def sieve_cases():
    text = source("bitset-sieve.html")
    # Exhaust every allowed upper bound, including both bitset words.
    for limit in range(128):
        variant = replace_once(text, '<let name="limit" value="127"/>',
                               f'<let name="limit" value="{limit}"/>')
        primes = [n for n in range(2, limit + 1)
                  if all(n % d for d in range(2, isqrt(n) + 1))]
        yield limit, variant, output(primes + [len(primes), sum(primes)])


def rle_cases():
    rng = random.Random(20261214)
    inputs = [
        bytes([65, 65, 65, 66, 66, 0, 255, 255]), b"", b"\0", b"\xff",
        b"\0" * 32, b"\xff" * 32, bytes(range(32)), b"\0\xff" * 16,
        b"\0" * 31 + b"\xff", b"\xff" + b"\0" * 31,
        b"\x01\x01\x02\x01", bytes(range(31)),
    ]
    for length in (2, 7, 16, 31, 32, 32):
        inputs.append(bytes(rng.randrange(256) for _ in range(length)))
        inputs.append(bytes(rng.randrange(3) for _ in range(length)))
    text = source("rle-roundtrip.html")
    for data in inputs:
        # Logical empty input uses a dummy byte; its loop performs no reads.
        variant = replace_once(
            text, '<array name="input" type="u32" values="65, 65, 65, 66, 66, 0, 255, 255"/>',
            '<array name="input" type="u32" values="' + ", ".join(map(str, data or b"\0")) + '"/>')
        variant = replace_once(variant, '<let name="length" value="8"/>',
                               f'<let name="length" value="{len(data)}"/>')
        pairs = [(value, sum(1 for _ in run)) for value, run in groupby(data)]
        expected = [len(pairs), *(x for pair in pairs for x in pair), len(data), *data]
        yield data.hex(), variant, output(expected)


class SourceTests(unittest.TestCase):
    def test_sources_compile(self):
        for name in ("bitset-sieve.html", "rle-roundtrip.html"):
            with self.subTest(name=name):
                text = source(name)
                compile_html(text, target="linux")
                self.assertEqual(compile_source(text).elf[:4], b"\x7fELF")

    def test_oracles_known_answers(self):
        self.assertEqual(list(sieve_cases())[-1][2].splitlines()[-2:], [b"31", b"1720"])
        self.assertEqual(next(rle_cases())[2], output([4,65,3,66,2,0,1,255,2,8,65,65,65,66,66,0,255,255]))


@unittest.skipUnless(HOST, "generated ELF requires x86-64 Linux")
class ExecutionTests(unittest.TestCase):
    def assert_program(self, text, expected, backend):
        with tempfile.TemporaryDirectory(prefix="htmlk-bitset-rle-") as tmp:
            path = Path(tmp) / "program"
            if backend == "native":
                compile_source(text).write(path)
            else:
                c = path.with_suffix(".c")
                c.write_text(compile_html(text, target="linux"), encoding="utf-8")
                subprocess.run([GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                                "-fsanitize=undefined", "-fno-sanitize-recover=all",
                                str(c), "-o", str(path)], capture_output=True, timeout=60, check=True)
            result = subprocess.run([str(path)], stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=20, check=False)
            self.assertEqual((result.returncode, result.stderr), (0, b""))
            self.assertEqual(result.stdout, expected)

    def run_cases(self, cases, backend):
        for label, text, expected in cases():
            with self.subTest(backend=backend, input=label):
                self.assert_program(text, expected, backend)

    def test_sieve_native(self):
        self.run_cases(sieve_cases, "native")

    @unittest.skipUnless(GCC, "GCC unavailable")
    def test_sieve_c(self):
        self.run_cases(sieve_cases, "c")

    def test_rle_native(self):
        self.run_cases(rle_cases, "native")

    @unittest.skipUnless(GCC, "GCC unavailable")
    def test_rle_c(self):
        self.run_cases(rle_cases, "c")


if __name__ == "__main__":
    unittest.main()
