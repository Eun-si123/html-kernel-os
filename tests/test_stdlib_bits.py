"""u64 bit helpers in ``examples/stdlib/bits64.html`` executed on both backends.

The module is an ordinary HTMLK function fragment, not a second language. Its
exports are plain scalar ``u64``/``bool`` functions, so every target accepts
them without a Linux reference parameter:

  * ``is_pow2_u64`` -- bool: ``x != 0 and (x & (x - 1)) == 0`` (the ``_u64``
    name keeps it clear of ``numeric.html``'s ``is_pow2`` when both modules
    are imported together);
  * ``popcount_u64`` -- set bits in a word by Kernighan's loop;
  * ``ctz_u64`` / ``clz_u64`` -- trailing / leading zero count, 64 for 0;
  * ``rotl_u64`` / ``rotr_u64`` -- rotate by ``r % 64``; a multiple of 64 is
    the identity and no shift by 64 is ever performed;
  * ``next_pow2_u64`` -- least power of two at least x; ``0 -> 1`` and any
    value above 2^63 overflows to ``0``.

The family lives beside ``bits.html`` (the bitset-word helpers) instead of
inside it: a Ring3 program that imports ``bits.html`` and ``numeric.html``
already uses 3256 of its single 4 KiB code page's 4064 bytes, and the shipped
``prime-flags.html`` demo uses 4038, so adding exports to ``bits.html`` would
push those existing Ring3 programs over the page cap. ``bits64.html`` is
self-contained and imports nothing.

``examples/stdlib/bits64-app.html`` is the runnable driver: it reads ``x`` and
``r`` from stdin and prints deterministic result lines. Every case below is
checked against an independent Python oracle, and the direct x86-64 backend
(N2) is compared byte-for-byte (stdout, stderr, exit status) with output built
by host gcc from the generated C when gcc is available.
"""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, modules, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402

STDLIB = ROOT / "examples/stdlib"
MODULE = STDLIB / "bits64.html"
BITS = STDLIB / "bits.html"
NUMERIC = STDLIB / "numeric.html"
DEMO = STDLIB / "bits64-app.html"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
INPUT_EOF = b"HTMLK_INPUT_ERROR: EOF\n"
INPUT_INVALID = b"HTMLK_INPUT_ERROR: INVALID_TOKEN\n"
INPUT_RANGE = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
MASK64 = (1 << 64) - 1
BIT63 = 1 << 63
ALT_A = 0xAAAAAAAAAAAAAAAA
ALT_5 = 0x5555555555555555
NIBBLE = 0x0F0F0F0F0F0F0F0F
TOP_BOTTOM = 0x8000000000000001

EXPECTED_EXPORTS = [
    "is_pow2_u64",
    "popcount_u64",
    "ctz_u64",
    "clz_u64",
    "rotl_u64",
    "rotr_u64",
    "next_pow2_u64",
]

#: Representative call spelling for every export, kept next to the tests that
#: execute each one so a new export cannot quietly go untested.
COVERED_CALLS = [
    "is_pow2_u64(64)",
    "popcount_u64(255)",
    "ctz_u64(8)",
    "clz_u64(1)",
    "rotl_u64(1, 1)",
    "rotr_u64(2, 1)",
    "next_pow2_u64(42)",
]


def module_text() -> str:
    return MODULE.read_text(encoding="utf-8")


def exports(text: str) -> list[str]:
    """The function names a module fragment exports, in document order."""
    return re.findall(r'<function name="([A-Za-z_][A-Za-z_0-9]*)"', text)


def bool_lines(expr: str) -> str:
    """Print 1 when expr (a bool function call) is true, else 0."""
    return (f'    <if test="{expr}">\n'
            '      <print value="1"/>\n'
            '      <else>\n'
            '        <print value="0"/>\n'
            '      </else>\n'
            '    </if>')


# --- independent Python oracles derived from the library's stated contract ---

def oracle_is_pow2(x: int) -> bool:
    return x != 0 and (x & (x - 1)) == 0


def oracle_popcount(x: int) -> int:
    return bin(x & MASK64).count("1")


def oracle_ctz(x: int) -> int:
    if x == 0:
        return 64
    return (x & -x).bit_length() - 1


def oracle_clz(x: int) -> int:
    if x == 0:
        return 64
    return 64 - x.bit_length()


def oracle_rotl(x: int, r: int) -> int:
    k = r % 64
    if k == 0:
        return x & MASK64
    return ((x << k) | (x >> (64 - k))) & MASK64


def oracle_rotr(x: int, r: int) -> int:
    k = r % 64
    if k == 0:
        return x & MASK64
    return ((x >> k) | (x << (64 - k))) & MASK64


def oracle_next_pow2(x: int) -> int:
    if x == 0:
        return 1
    if x > BIT63:
        return 0
    return 1 << (x - 1).bit_length()


# --- execution helpers -------------------------------------------------------

def run_native(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def run_c(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def result_of(process: subprocess.CompletedProcess) -> tuple[int, bytes, bytes]:
    return process.returncode, process.stdout, process.stderr


def write_app(directory: Path, body: str, *extra_modules: Path) -> Path:
    """A program next to a copy of the modules it imports."""
    for module in (MODULE, *extra_modules):
        shutil.copyfile(module, directory / module.name)
    path = directory / "app.html"
    path.write_text(
        '<program>\n'
        f'  <import path="./{MODULE.name}"/>\n'
        + "".join(f'  <import path="./{extra.name}"/>\n'
                  for extra in extra_modules) +
        '  <main>\n'
        f'{body}\n'
        '    <halt/>\n'
        '  </main>\n'
        '</program>\n',
        encoding="utf-8")
    return path


def compose(path: Path) -> str:
    return modules.prepare(path.read_text(encoding="utf-8"), path=str(path)).text


def source_for(body: str) -> str:
    with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-bits-src-") as directory:
        return compose(write_app(Path(directory), body))


def demo_source() -> str:
    return compose(DEMO)


class PairMixin:
    """Run one source on N2 and, when gcc exists, on the generated-C oracle."""

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-bits-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            self.assertEqual(result_of(native), (code, stdout, stderr))
            if GCC:
                oracle = run_c(source, work, stdin)
                self.assertEqual(result_of(oracle), result_of(native))


class ModuleShapeTests(unittest.TestCase):
    """A module is a pure HTMLK function fragment and nothing more."""

    def test_the_module_is_a_pure_function_fragment_accepted_for_every_target(self):
        text = module_text()
        self.assertTrue(modules.scan(text).fragment)
        self.assertEqual(modules.scan(text).imports, ())
        for target in ("linux", "kernel", "user"):
            with self.subTest(target=target):
                checked = diagnostics.check(text, target=target,
                                            file=str(MODULE))
                self.assertTrue(checked["ok"], checked["diagnostics"])
                self.assertEqual(checked.get("kind"), "module")

    def test_exports_are_plain_typed_functions_each_with_a_case(self):
        names = exports(module_text())
        self.assertEqual(names, EXPECTED_EXPORTS)
        self.assertEqual(len(names), len(set(names)))
        covered = " ".join(COVERED_CALLS)
        for name in names:
            with self.subTest(function=name):
                self.assertRegex(name, r"^[a-z][a-z0-9_]*$")
                self.assertIn(name + "(", covered)

    def test_the_existing_bits_module_is_untouched_and_the_new_module_is_separate(self):
        # bits.html is at the Ring3 4 KiB code-page ceiling (only 26 bytes of
        # headroom in the shipped prime-flags.html demo), so the u64 helpers
        # live in their own module instead of being appended to bits.html.
        bits_exports = exports(BITS.read_text(encoding="utf-8"))
        self.assertIn("popcount", bits_exports)
        self.assertNotIn("popcount_u64", bits_exports)
        self.assertEqual(modules.scan(module_text()).imports, ())
        for name in EXPECTED_EXPORTS:
            with self.subTest(function=name):
                self.assertIn(name, exports(module_text()))
                self.assertNotIn(name, bits_exports)

    def test_generated_c_keeps_the_u64_and_bool_signatures(self):
        emitted = compile_html(demo_source(), target="linux")
        for signature in (
                "uint64_t htmlk_fn_is_pow2_u64(uint64_t htmlk_v_x) {",
                "uint64_t htmlk_fn_popcount_u64(uint64_t htmlk_v_x) {",
                "uint64_t htmlk_fn_ctz_u64(uint64_t htmlk_v_x) {",
                "uint64_t htmlk_fn_clz_u64(uint64_t htmlk_v_x) {",
                "uint64_t htmlk_fn_rotl_u64(uint64_t htmlk_v_x, "
                "uint64_t htmlk_v_r) {",
                "uint64_t htmlk_fn_rotr_u64(uint64_t htmlk_v_x, "
                "uint64_t htmlk_v_r) {",
                "uint64_t htmlk_fn_next_pow2_u64(uint64_t htmlk_v_x) {"):
            with self.subTest(signature=signature):
                self.assertIn(signature, emitted)


class CoexistenceTests(unittest.TestCase, PairMixin):
    """The _u64 names let bits64.html be imported beside bits.html and numeric.html."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_all_three_stdlib_modules_import_together_without_name_clashes(self):
        lines = [
            bool_lines("is_pow2_u64(64)"),
            bool_lines("is_pow2_u64(63)"),
            '    <print value="is_pow2(64)"/>',
            '    <print value="is_pow2(63)"/>',
            '    <print value="next_pow2_u64(100)"/>',
            '    <print value="next_pow2(100)"/>',
            '    <print value="popcount_u64(255)"/>',
            '    <print value="popcount(255)"/>',
            '    <print value="rotl_u64(1, 1)"/>',
            '    <print value="rotl(1, 1)"/>',
        ]
        expected = b"1\n0\n1\n0\n128\n128\n8\n8\n2\n2\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-bits-src-") as directory:
            path = write_app(Path(directory), "\n".join(lines), BITS, NUMERIC)
            source = compose(path)
        self.check_both(source, stdout=expected)


class IsPow2Tests(unittest.TestCase, PairMixin):
    VALUES = [
        0, 1, 2, 3, 4, 5, 7, 8, 9, 63, 64, 65, 100, 255, 256,
        BIT63 - 1, BIT63, BIT63 + 1, MASK64 - 1, MASK64,
        ALT_A, ALT_5, NIBBLE, TOP_BOTTOM, 88172645463325252,
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_is_pow2_is_true_for_exactly_one_set_bit(self):
        lines = []
        expected = []
        for value in self.VALUES:
            lines.append(bool_lines(f"is_pow2_u64({value})"))
            expected.append("1" if oracle_is_pow2(value) else "0")
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class PopcountTests(unittest.TestCase, PairMixin):
    VALUES = [
        0, 1, 2, 3, 5, 7, 8, 15, 16, 255, 256,
        BIT63 - 1, BIT63, BIT63 + 1, MASK64 - 1, MASK64,
        ALT_A, ALT_5, NIBBLE, TOP_BOTTOM,
        88172645463325252, 15569899664802002771,
    ] + [1 << bit for bit in (0, 1, 31, 32, 62, 63)]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_popcount_matches_the_oracle_on_empty_full_and_patterned_words(self):
        lines = [f'    <print value="popcount_u64({value})"/>'
                 for value in self.VALUES]
        expected = [str(oracle_popcount(value)) for value in self.VALUES]
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class CtzTests(unittest.TestCase, PairMixin):
    VALUES = [
        0, 1, 2, 3, 4, 6, 7, 8, 12, 16, 24, 32, 48, 64, 96, 128,
        BIT63 - 1, BIT63, BIT63 + 1, MASK64 - 1, MASK64,
        ALT_A, ALT_5, NIBBLE, TOP_BOTTOM,
    ] + [1 << bit for bit in range(64)]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_ctz_counts_trailing_zeros_and_returns_64_for_zero(self):
        lines = [f'    <print value="ctz_u64({value})"/>'
                 for value in self.VALUES]
        expected = [str(oracle_ctz(value)) for value in self.VALUES]
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class ClzTests(unittest.TestCase, PairMixin):
    VALUES = [
        0, 1, 2, 3, 4, 7, 8, 15, 16, 255, 256,
        BIT63 - 1, BIT63, BIT63 + 1, MASK64 - 1, MASK64,
        ALT_A, ALT_5, NIBBLE, TOP_BOTTOM,
    ] + [1 << bit for bit in range(64)]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_clz_counts_leading_zeros_and_returns_64_for_zero(self):
        lines = [f'    <print value="clz_u64({value})"/>'
                 for value in self.VALUES]
        expected = [str(oracle_clz(value)) for value in self.VALUES]
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class RotateTests(unittest.TestCase, PairMixin):
    VALUES = [
        0, 1, 2, BIT63, MASK64, 0x0123456789ABCDEF,
        ALT_A, ALT_5, TOP_BOTTOM, 88172645463325252,
    ]
    ROTATIONS = [
        0, 1, 2, 7, 31, 32, 33, 62, 63, 64, 65,
        127, 128, 129, BIT63, BIT63 + 1, MASK64,
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_rotations_reduce_r_modulo_64_and_identity_on_multiples_of_64(self):
        lines = []
        expected = []
        for value in self.VALUES:
            for r in self.ROTATIONS:
                lines.append(f'    <print value="rotl_u64({value}, {r})"/>')
                expected.append(str(oracle_rotl(value, r)))
                lines.append(f'    <print value="rotr_u64({value}, {r})"/>')
                expected.append(str(oracle_rotr(value, r)))
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_rotate_left_then_right_by_the_same_r_is_the_identity(self):
        word = 0x0123456789ABCDEF
        lines = []
        expected = []
        for r in self.ROTATIONS:
            lines.append(
                f'    <print value="rotr_u64(rotl_u64({word}, {r}), {r})"/>')
            expected.append(str(word))
            lines.append(
                f'    <print value="rotl_u64(rotr_u64({word}, {r}), {r})"/>')
            expected.append(str(word))
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class NextPow2Tests(unittest.TestCase, PairMixin):
    VALUES = [
        0, 1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 100, 1023, 1024, 1025,
        BIT63 // 2 - 1, BIT63 // 2, BIT63 // 2 + 1,
        BIT63 - 1, BIT63, BIT63 + 1, BIT63 + 2,
        MASK64 - 1, MASK64, 3 << 62,
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_next_pow2_handles_zero_exact_powers_and_overflow_above_2_63(self):
        lines = [f'    <print value="next_pow2_u64({value})"/>'
                 for value in self.VALUES]
        expected = [str(oracle_next_pow2(value)) for value in self.VALUES]
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class DemoAppTests(unittest.TestCase, PairMixin):
    """examples/stdlib/bits64-app.html is deterministic for a given stdin."""

    @staticmethod
    def expected_output(x: int, r: int) -> bytes:
        lines = [
            b"pow2: " + (b"true" if oracle_is_pow2(x) else b"false"),
            f"popcount: {oracle_popcount(x)}".encode(),
            f"ctz: {oracle_ctz(x)}".encode(),
            f"clz: {oracle_clz(x)}".encode(),
            f"rotl: {oracle_rotl(x, r)}".encode(),
            f"rotr: {oracle_rotr(x, r)}".encode(),
            f"next_pow2: {oracle_next_pow2(x)}".encode(),
        ]
        return b"\n".join(lines) + b"\n"

    CASES = [
        (b"0 0\n", 0, 0),
        (b"1 0\n", 1, 0),
        (b"42 5\n", 42, 5),
        (b"64 64\n", 64, 64),
        (b"63 63\n", 63, 63),
        (b"9223372036854775808 63\n", BIT63, 63),
        (b"18446744073709551615 18446744073709551615\n", MASK64, MASK64),
        (b"12297829382473034410 65\n", ALT_A, 65),
        (b"6148914691236517205 1\n", ALT_5, 1),
        (b"18446744073709551614 127\n", MASK64 - 1, 127),
        (b"  42\n5\n", 42, 5),
        (b"42 5 extra\n", 42, 5),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_reads_x_and_r_and_prints_the_oracle_result(self):
        source = demo_source()
        for data, x, r in self.CASES:
            with self.subTest(stdin=data[:40]):
                self.check_both(source, stdin=data,
                                stdout=self.expected_output(x, r))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_reports_input_errors_identically_on_both_backends(self):
        source = demo_source()
        for data, stderr in (
                (b"", INPUT_EOF),
                (b"42\n", INPUT_EOF),
                (b"abc 1\n", INPUT_INVALID),
                (b"42 abc\n", INPUT_INVALID),
                (b"-1 0\n", INPUT_RANGE),
                (b"18446744073709551616 0\n", INPUT_RANGE)):
            with self.subTest(stdin=data):
                self.check_both(source, stdin=data, code=67, stdout=b"",
                                stderr=stderr)


if __name__ == "__main__":
    unittest.main()
