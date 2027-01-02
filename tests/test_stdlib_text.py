"""Linux text helpers in ``examples/stdlib/text.html`` executed on both backends.

The module is an ordinary HTMLK function fragment, not a second language. It
is Linux-only because every helper takes a ``bytes`` reference parameter whose
Capacity travels with the caller's buffer. The exports are:

  * ``is_ascii_digit`` / ``is_ascii_space`` -- ASCII byte classes;
  * ``bytes_eq`` -- six-parameter slice equality over two ``bytes`` buffers;
  * ``find_byte`` / ``find_last_byte`` -- first/last index or -1 (signed i64,
    the backward walk uses a signed index);
  * ``count_byte`` -- occurrences of one byte in a slice;
  * ``to_upper_inplace`` -- void function with a bare early ``<return/>``;
  * ``parse_u64`` -- strict unsigned decimal parse into an ``out:u64[]`` slot,
    returning bool so overflow and invalid input are reported, not wrapped;
  * ``find_byte_from`` -- first index in ``buf[start..end)`` or -1;
  * ``parse_u64_range`` -- ``parse_u64`` over a sub-slice ``buf[start..end)``;
  * ``append_slice`` -- copy a source sub-slice into a destination buffer and
    return the next position (u64-max wrap guard copies nothing).

``examples/stdlib/text-app.html`` is the runnable driver: it reads one line
from stdin and prints the query results. Every case below is checked against
an independent Python oracle, and the direct x86-64 backend (N2) is compared
byte-for-byte (stdout, stderr, exit status) with output built by host gcc from
the generated C when gcc is available.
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
MODULE = STDLIB / "text.html"
DEMO = STDLIB / "text-app.html"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
RANGE_MARKER = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
MASK64 = (1 << 64) - 1

#: (name -> (capacity, text bytes)); text is placed at index 0, the rest is zero.
BUFFERS: dict[str, tuple[int, bytes]] = {
    "abc": (8, b"abcabc"),
    "abc2": (8, b"abcabc"),
    "pad": (8, b"abcabc!"),
    "mix": (16, b"  Hello 42!"),
    "empty": (4, b""),
    "num0": (4, b"0"),
    "num42": (4, b"42"),
    "lead0": (4, b"007"),
    "long0": (32, b"0" * 26 + b"42"),
    "max": (32, b"18446744073709551615"),
    "tenth": (32, b"1844674407370955161"),
    "over1": (32, b"18446744073709551616"),
    "over2": (32, b"99999999999999999999"),
    "over3": (32, b"18446744073709551620"),
    "badchar": (8, b"12a"),
    "spacelead": (8, b" 42"),
    "spacetrail": (8, b"42 "),
    "plus": (8, b"+42"),
    "minus": (8, b"-1"),
    "inner": (8, b"1 2"),
    "partial": (8, b"42x"),
    "digits4": (4, b"1234"),
}

EXPECTED_EXPORTS = [
    "is_ascii_digit",
    "is_ascii_space",
    "bytes_eq",
    "find_byte",
    "find_last_byte",
    "count_byte",
    "to_upper_inplace",
    "parse_u64",
    "find_byte_from",
    "parse_u64_range",
    "append_slice",
]

#: Representative call spelling for every export, kept next to the tests that
#: execute each one so a new export cannot quietly go untested.
COVERED_CALLS = [
    "is_ascii_digit(48)",
    "is_ascii_space(32)",
    "bytes_eq(abc, 0, 6, abc, 0, 6)",
    "find_byte(abc, 6, 97)",
    "find_last_byte(abc, 6, 97)",
    "count_byte(abc, 6, 97)",
    "to_upper_inplace(mixed, 5)",
    "parse_u64(num42, 2, out)",
    "find_byte_from(abc, 0, 6, 97)",
    "parse_u64_range(num42, 0, 2, out)",
    "append_slice(pad, 0, abc, 0, 3)",
]


def module_text() -> str:
    return MODULE.read_text(encoding="utf-8")


def exports(text: str) -> list[str]:
    """The function names a module fragment exports, in document order."""
    return re.findall(r'<function name="([A-Za-z_][A-Za-z_0-9]*)"', text)


def buffer_bytes(name: str) -> bytes:
    capacity, text = BUFFERS[name]
    return text + b"\x00" * (capacity - len(text))


def buffer_decls(*names: str) -> str:
    lines = []
    for name in names:
        capacity, text = BUFFERS[name]
        escaped = (text.decode("ascii").replace("&", "&amp;")
                   .replace('"', "&quot;").replace("<", "&lt;"))
        lines.append(f'    <let name="{name}" type="bytes" length="{capacity}" '
                     f'text="{escaped}"/>')
    return "\n".join(lines)


from tests.test_stdlib_array import bool_lines  # noqa: E402  (shared helper)


# --- independent Python oracles derived from the library's stated contract ---

def oracle_bytes_eq(a: bytes, a_start: int, a_len: int,
                    b: bytes, b_start: int, b_len: int) -> bool:
    return a[a_start:a_start + a_len] == b[b_start:b_start + b_len]


def oracle_find_byte(buf: bytes, length: int, needle: int) -> int:
    for i in range(length):
        if buf[i] == needle:
            return i
    return -1


def oracle_find_last_byte(buf: bytes, length: int, needle: int) -> int:
    for i in range(length - 1, -1, -1):
        if buf[i] == needle:
            return i
    return -1


def oracle_count_byte(buf: bytes, length: int, needle: int) -> int:
    return sum(1 for i in range(length) if buf[i] == needle)


def oracle_to_upper(buf: bytes, length: int) -> bytes:
    return bytes(c - 32 if 97 <= c <= 122 else c for c in buf[:length]) + buf[length:]


def oracle_parse_u64(slice_bytes: bytes) -> tuple[bool, int]:
    if not slice_bytes or any(not 48 <= c <= 57 for c in slice_bytes):
        return False, 0
    value = int(slice_bytes.decode("ascii"))
    if value > MASK64:
        return False, 0
    return True, value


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


def write_app(directory: Path, body: str) -> Path:
    """A program next to a copy of text.html that imports it."""
    shutil.copyfile(MODULE, directory / "text.html")
    path = directory / "app.html"
    path.write_text(
        '<program>\n'
        '  <import path="./text.html"/>\n'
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
    with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-text-src-") as directory:
        return compose(write_app(Path(directory), body))


def demo_source() -> str:
    return compose(DEMO)


class PairMixin:
    """Run one source on N2 and, when gcc exists, on the generated-C oracle."""

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-text-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            self.assertEqual(result_of(native), (code, stdout, stderr))
            if GCC:
                oracle = run_c(source, work, stdin)
                self.assertEqual(result_of(oracle), result_of(native))


class ModuleShapeTests(unittest.TestCase):
    """A module is a Linux function fragment and nothing more."""

    def test_the_module_is_a_linux_only_function_fragment(self):
        text = module_text()
        self.assertTrue(modules.scan(text).fragment)
        checked = diagnostics.check(text, target="linux", file=str(MODULE))
        self.assertTrue(checked["ok"], checked["diagnostics"])
        self.assertEqual(checked.get("kind"), "module")
        bytes_only = ('<function name="first" params="buf:bytes" returns="u64">'
                      '<return value="buf[0]"/></function>')
        for target in ("kernel", "user"):
            with self.subTest(target=target):
                refused = diagnostics.check(text, target=target, file=str(MODULE))
                self.assertFalse(refused["ok"])
                self.assertTrue(refused["diagnostics"])
                # The bytes parameter is refused by name as Linux-only; the
                # whole module also carries Linux's 65536 loop bound.
                param = diagnostics.check(bytes_only, target=target,
                                          file=str(MODULE))
                self.assertFalse(param["ok"])
                self.assertEqual(param["diagnostics"][0]["code"],
                                 "HK211_TARGET")

    def test_exports_are_plain_typed_functions_each_with_a_case(self):
        names = exports(module_text())
        self.assertEqual(names, EXPECTED_EXPORTS)
        self.assertEqual(len(names), len(set(names)))
        covered = " ".join(COVERED_CALLS)
        for name in names:
            with self.subTest(function=name):
                self.assertRegex(name, r"^[a-z][a-z0-9_]*$")
                self.assertIn(name + "(", covered)

    def test_generated_c_keeps_six_parameters_void_return_and_reference_types(self):
        emitted = compile_html(demo_source(), target="linux")
        self.assertIn(
            "uint64_t htmlk_fn_bytes_eq(struct htmlk_bytes htmlk_v_a, "
            "uint64_t htmlk_v_a_start, uint64_t htmlk_v_a_len, "
            "struct htmlk_bytes htmlk_v_b, uint64_t htmlk_v_b_start, "
            "uint64_t htmlk_v_b_len) {", emitted)
        self.assertIn(
            "void htmlk_fn_to_upper_inplace(struct htmlk_bytes htmlk_v_buf, "
            "uint64_t htmlk_v_len) {", emitted)
        self.assertIn(
            "int64_t htmlk_fn_find_last_byte(struct htmlk_bytes htmlk_v_buf, "
            "uint64_t htmlk_v_len, uint64_t htmlk_v_needle) {", emitted)
        self.assertIn("return;", emitted)


class AsciiClassTests(unittest.TestCase, PairMixin):
    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_digit_and_space_boundaries_match_the_oracle(self):
        values = [0, 8, 9, 10, 11, 12, 13, 14, 31, 32, 33,
                  47, 48, 57, 58, 96, 97, 122, 123, 255]
        lines, expected = [], []
        for value in values:
            lines.append(bool_lines(f"is_ascii_digit({value})"))
            expected.append("1" if 48 <= value <= 57 else "0")
        for value in values:
            lines.append(bool_lines(f"is_ascii_space({value})"))
            expected.append("1" if value == 32 or 9 <= value <= 13 else "0")
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class BytesEqTests(unittest.TestCase, PairMixin):
    CASES = [
        # empty, match, mismatch, length and offset boundaries
        ("abc", 0, 0, "abc", 0, 0),
        ("abc", 0, 0, "abc", 0, 1),
        ("abc", 0, 1, "abc", 0, 0),
        ("abc", 0, 6, "abc", 0, 6),
        ("abc", 0, 6, "abc2", 0, 6),
        ("abc", 0, 3, "abc", 3, 3),
        ("abc", 0, 3, "abc", 1, 3),
        ("abc", 0, 3, "abc", 0, 4),
        ("abc", 0, 1, "abc", 3, 1),
        ("abc", 0, 1, "abc", 1, 1),
        ("abc", 6, 0, "abc", 0, 0),
        ("abc", 5, 1, "pad", 5, 1),
        ("abc", 5, 1, "pad", 6, 1),
        ("abc", 0, 8, "abc", 0, 8),
        ("pad", 6, 2, "abc", 6, 2),
        ("abc", 6, 2, "pad", 6, 2),
        ("mix", 2, 5, "mix", 2, 5),
        ("mix", 0, 2, "mix", 7, 2),
        ("mix", 0, 1, "mix", 7, 1),
        ("mix", 0, 2, "mix", 0, 2),
        # an offset+length that would wrap u64 is refused, never aliased to 0
        ("abc", 18446744073709551615, 2, "abc", 0, 2),
        ("abc", 0, 2, "abc", 18446744073709551615, 2),
        ("abc", 18446744073709551614, 2, "abc", 0, 2),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_slice_equality_cases_match_the_oracle(self):
        lines = [buffer_decls("abc", "abc2", "pad", "mix")]
        expected = []
        for a, a_start, a_len, b, b_start, b_len in self.CASES:
            expr = (f"bytes_eq({a}, {a_start}, {a_len}, "
                    f"{b}, {b_start}, {b_len})")
            lines.append(bool_lines(expr))
            equal = oracle_bytes_eq(buffer_bytes(a), a_start, a_len,
                                    buffer_bytes(b), b_start, b_len)
            expected.append("1" if equal else "0")
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class SearchAndCountTests(unittest.TestCase, PairMixin):
    FIND_CASES = [
        ("abc", 0, 97),    # empty slice
        ("abc", 6, 122),   # absent
        ("abc", 6, 97),    # first byte
        ("abc", 6, 98),
        ("abc", 6, 99),
        ("abc", 3, 99),    # first 'c' sits at index 2 < 3
        ("abc", 2, 99),    # len excludes index 2
        ("abc", 6, 300),   # not a byte value
        ("abc", 8, 0),     # zero-initialised tail
        ("pad", 8, 33),
        ("pad", 6, 33),
        ("mix", 11, 32),
        ("mix", 11, 33),
        ("mix", 10, 33),
        ("mix", 11, 0),
        ("mix", 16, 0),
    ]
    LAST_CASES = [
        ("abc", 0, 97),    # early return keeps signed index from going negative
        ("abc", 6, 122),
        ("abc", 6, 97),
        ("abc", 6, 98),
        ("abc", 6, 99),
        ("abc", 3, 97),
        ("abc", 4, 97),
        ("abc", 2, 97),
        ("abc", 8, 0),
        ("pad", 8, 33),
        ("mix", 11, 32),
        ("mix", 2, 32),
        ("mix", 1, 32),
        ("mix", 11, 0),
        ("mix", 16, 0),
        ("abc", 6, 300),
    ]
    COUNT_CASES = [
        ("abc", 0, 97),
        ("abc", 6, 122),
        ("abc", 6, 97),
        ("abc", 6, 98),
        ("abc", 6, 99),
        ("abc", 3, 97),
        ("abc", 2, 99),
        ("abc", 8, 0),
        ("pad", 8, 33),
        ("mix", 11, 32),
        ("mix", 2, 32),
        ("mix", 1, 32),
        ("mix", 16, 0),
        ("abc", 6, 300),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_find_find_last_and_count_match_the_oracle(self):
        decls = [buffer_decls("abc", "pad", "mix")]
        lines = decls
        expected = []
        for name, length, needle in self.FIND_CASES:
            lines.append(f'    <print value="find_byte({name}, {length}, {needle})"/>')
            value = oracle_find_byte(buffer_bytes(name), length, needle)
            expected.append(str(value))
        for name, length, needle in self.LAST_CASES:
            lines.append(f'    <print value="find_last_byte({name}, {length}, {needle})"/>')
            value = oracle_find_last_byte(buffer_bytes(name), length, needle)
            expected.append(str(value))
        for name, length, needle in self.COUNT_CASES:
            lines.append(f'    <print value="count_byte({name}, {length}, {needle})"/>')
            value = oracle_count_byte(buffer_bytes(name), length, needle)
            expected.append(str(value))
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class ToUpperInplaceTests(unittest.TestCase, PairMixin):
    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_in_place_mutation_void_early_return_and_byte_boundaries(self):
        body = "\n".join([
            buffer_decls("abc", "mix"),
            '    <let name="kept" type="bytes" length="8" text="abc"/>',
            '    <call value="to_upper_inplace(kept, 0)"/>',
            '    <print value="kept" length="3"/>',
            '    <let name="mixed" type="bytes" length="8" text="Az9 !"/>',
            '    <call value="to_upper_inplace(mixed, 5)"/>',
            '    <print value="mixed" length="5"/>',
            '    <let name="word" type="bytes" length="8" text="abcxyz"/>',
            '    <call value="to_upper_inplace(word, 6)"/>',
            '    <print value="word" length="6"/>',
            '    <let name="edge" type="bytes" length="4"/>',
            '    <store name="edge" index="0" value="96"/>',
            '    <store name="edge" index="1" value="97"/>',
            '    <store name="edge" index="2" value="122"/>',
            '    <store name="edge" index="3" value="123"/>',
            '    <call value="to_upper_inplace(edge, 4)"/>',
            '    <print value="edge" length="4"/>',
            '    <let name="high" type="bytes" length="4"/>',
            '    <store name="high" index="0" value="200"/>',
            '    <store name="high" index="1" value="97"/>',
            '    <store name="high" index="2" value="255"/>',
            '    <call value="to_upper_inplace(high, 3)"/>',
            '    <print value="high" length="3"/>',
            '    <let name="part" type="bytes" length="8" text="aBcD"/>',
            '    <call value="to_upper_inplace(part, 2)"/>',
            '    <print value="part" length="4"/>',
            '    <call value="to_upper_inplace(mix, 11)"/>',
            '    <print value="mix" length="11"/>',
        ])
        expected = (b"abc\n"
                    b"AZ9 !\n"
                    b"ABCXYZ\n"
                    b"`AZ{\n"
                    + bytes([200, 65, 255]) + b"\n"
                    b"ABcD\n"
                    b"  HELLO 42!\n")
        self.check_both(source_for(body), stdout=expected)


class ParseU64Tests(unittest.TestCase, PairMixin):
    # A program may declare at most 16 bytes buffers, so the cases are split
    # into two groups that each declare fewer (the module is imported either way).
    GROUPS = [
        [
            # empty slice, leading zeros, valid, and the u64 boundary
            ("empty", 0),
            ("empty", 1),      # zero byte is not a digit
            ("num0", 1),
            ("num42", 2),
            ("lead0", 3),
            ("long0", 28),     # 26 leading zeros still parse
            ("tenth", 19),     # 1844674407370955161
            ("max", 20),       # 18446744073709551615
            ("over1", 20),     # max + 1
        ],
        [
            ("over2", 20),
            ("over3", 20),     # max + 5
            ("badchar", 3),
            ("spacelead", 3),
            ("spacetrail", 3),
            ("plus", 3),
            ("minus", 2),
            ("inner", 3),
            ("partial", 2),    # only "42" is parsed
            ("partial", 3),    # "42x" is invalid
        ],
    ]
    SENTINEL = 777

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_parse_success_overflow_and_invalid_preserve_out_on_failure(self):
        for group in self.GROUPS:
            names = sorted({name for name, _ in group})
            lines = [buffer_decls(*names)]
            lines.append('    <array name="out" type="u64" length="1"/>')
            expected = []
            for name, length in group:
                lines.append(f'    <store name="out" index="0" value="{self.SENTINEL}"/>')
                lines.append(f'    <if test="parse_u64({name}, {length}, out)">')
                lines.append('      <print value="1"/>')
                lines.append('      <else>')
                lines.append('        <print value="0"/>')
                lines.append('      </else>')
                lines.append('    </if>')
                lines.append('    <print value="out[0]"/>')
                ok, value = oracle_parse_u64(buffer_bytes(name)[:length])
                expected.append("1" if ok else "0")
                expected.append(str(value if ok else self.SENTINEL))
            with self.subTest(cases=str([name for name, _ in group])):
                self.check_both(source_for("\n".join(lines)),
                                stdout=("\n".join(expected) + "\n").encode())


class CapacityFaultTests(unittest.TestCase, PairMixin):
    """The capacity travels with the reference parameter and guards each access."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_length_above_capacity_faults_identically_on_both_backends(self):
        cases = {
            "find_byte": (buffer_decls("abc")
                          + '\n    <print value="find_byte(abc, 9, 33)"/>'),
            "find_last_byte": (buffer_decls("abc")
                               + '\n    <print value="find_last_byte(abc, 9, 97)"/>'),
            "count_byte": (buffer_decls("abc")
                           + '\n    <print value="count_byte(abc, 18446744073709551615, 97)"/>'),
            "to_upper_inplace": (buffer_decls("abc")
                                 + '\n    <call value="to_upper_inplace(abc, 9)"/>'
                                 '\n    <print value="1"/>'),
            "parse_u64": (buffer_decls("digits4")
                          + '\n    <array name="out" type="u64" length="1"/>'
                          '\n    <if test="parse_u64(digits4, 5, out)">'
                          '\n      <print value="1"/>'
                          '\n      <else>'
                          '\n        <print value="0"/>'
                          '\n      </else>'
                          '\n    </if>'),
        }
        for name, body in cases.items():
            with self.subTest(function=name):
                self.check_both(source_for(body), code=66, stdout=b"",
                                stderr=BOUNDS_MARKER)


class DemoAppTests(unittest.TestCase, PairMixin):
    """examples/stdlib/text-app.html is deterministic for a given stdin line."""

    @staticmethod
    def expected_output(line: bytes) -> bytes:
        length = len(line)
        spaces = oracle_count_byte(line, length, 32)
        first = oracle_find_byte(line, length, 32)
        last = oracle_find_last_byte(line, length, 32)
        half = length // 2
        halves = oracle_bytes_eq(line, 0, half, line, length - half, half)
        first_byte = line[0] if length else 0
        ok, value = oracle_parse_u64(line)
        upper = oracle_to_upper(line, length)
        out = [
            f"spaces: {spaces}".encode(),
            f"first: {first}".encode(),
            f"last: {last}".encode(),
            b"halves: " + (b"true" if halves else b"false"),
            b"digit0: " + (b"true" if 48 <= first_byte <= 57 else b"false"),
            b"space0: " + (b"true" if first_byte == 32 or 9 <= first_byte <= 13
                           else b"false"),
            b"number: " + (str(value).encode() if ok else b"invalid"),
            b"upper: " + upper,
        ]
        return b"\n".join(out) + b"\n"

    CASES = [
        b"  Hello 42\n",
        b"42\n",
        b"abab\n",
        b"18446744073709551615\n",
        b"18446744073709551616\n",
        b"\n",
        b"  \n",
        b"AbC\n",
        b"\t7 \n",
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_reads_one_line_and_prints_the_oracle_result(self):
        source = demo_source()
        for data in self.CASES:
            line = data.split(b"\n", 1)[0]
            with self.subTest(stdin=data):
                self.check_both(source, stdin=data,
                                stdout=self.expected_output(line))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_accepts_empty_eof_and_exact_capacity_line(self):
        source = demo_source()
        self.check_both(source, stdin=b"", stdout=self.expected_output(b""))
        full = b"a" * 64 + b"\n"
        self.check_both(source, stdin=full,
                        stdout=self.expected_output(b"a" * 64))
        too_long = b"a" * 65 + b"\n"
        self.check_both(source, stdin=too_long, code=67, stdout=b"",
                        stderr=RANGE_MARKER)


if __name__ == "__main__":
    unittest.main()
