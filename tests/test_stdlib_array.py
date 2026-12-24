"""Linux array helpers in ``examples/stdlib/array.html`` executed on both backends.

The module is an ordinary HTMLK function fragment, not a second language. It
is Linux-only because every helper takes a numeric array reference parameter
(``a:u64[]`` or ``a:i64[]``) whose capacity travels with the caller's array.
The exports are:

  * ``sum_u64`` -- sum of a ``u64`` slice, wrapping modulo 2^64;
  * ``min_i64`` / ``max_i64`` -- smallest/largest element of an ``i64``
    slice, returning 0 for an empty or negative length;
  * ``is_sorted_u64`` -- non-decreasing precondition check;
  * ``reverse_u64_inplace`` -- void in-place reversal with a bare early
    ``<return/>`` for empty and one-element slices;
  * ``binary_search_u64`` -- lowest matching index or -1, overflow-free
    midpoint ``lo + (hi - lo) / 2``, duplicates resolve to the first index;
  * ``lower_bound_u64`` -- first index with ``a[i] >= target`` or ``len``;
  * ``sort_u64_inplace`` -- void in-place insertion sort into non-decreasing
    order with a bare early ``<return/>`` for empty and one-element slices.

Loops are bounded at 65537 so a length above the caller's capacity reaches the
runtime bounds check (exit 66, ``HTMLK_ARRAY_BOUNDS``) instead of ending
silently at the loop bound.

``examples/stdlib/array-app.html`` is the runnable driver: it reads a count,
that many u64 values and a target from stdin and prints the deterministic
results. Every case below is checked against an independent Python oracle, and
the direct x86-64 backend (N2) is compared byte-for-byte (stdout, stderr, exit
status) with output built by host gcc from the generated C when gcc is
available.
"""
from __future__ import annotations

import bisect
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
MODULE = STDLIB / "array.html"
DEMO = STDLIB / "array-app.html"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
INPUT_EOF = b"HTMLK_INPUT_ERROR: EOF\n"
INPUT_INVALID = b"HTMLK_INPUT_ERROR: INVALID_TOKEN\n"
INPUT_RANGE = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
MASK64 = (1 << 64) - 1
I64_MIN = -(1 << 63)
I64_MAX = (1 << 63) - 1

EXPECTED_EXPORTS = [
    "sum_u64",
    "min_i64",
    "max_i64",
    "is_sorted_u64",
    "reverse_u64_inplace",
    "binary_search_u64",
    "lower_bound_u64",
    "sort_u64_inplace",
]

#: Representative call spelling for every export, kept next to the tests that
#: execute each one so a new export cannot quietly go untested.
COVERED_CALLS = [
    "sum_u64(values, 8)",
    "min_i64(signed, 8)",
    "max_i64(signed, 8)",
    "is_sorted_u64(values, 8)",
    "reverse_u64_inplace(values, 8)",
    "binary_search_u64(values, 8, 9)",
    "lower_bound_u64(values, 8, 9)",
    "sort_u64_inplace(values, 8)",
]


def module_text() -> str:
    return MODULE.read_text(encoding="utf-8")


def exports(text: str) -> list[str]:
    """The function names a module fragment exports, in document order."""
    return re.findall(r'<function name="([A-Za-z_][A-Za-z_0-9]*)"', text)


def array_decl(name: str, elem_type: str, values: list[int]) -> str:
    """A ``<main>`` array initialised to exactly ``len(values)`` elements."""
    joined = ", ".join(str(value) for value in values)
    return f'    <array name="{name}" type="{elem_type}" values="{joined}"/>'


def padded_decl(name: str, elem_type: str, capacity: int,
                values: list[int]) -> str:
    """A zero-initialised array of ``capacity`` with the leading ``values``."""
    lines = [f'    <array name="{name}" type="{elem_type}" length="{capacity}"/>']
    lines += [f'    <store name="{name}" index="{index}" value="{value}"/>'
              for index, value in enumerate(values)]
    return "\n".join(lines)


def bool_lines(expr: str) -> str:
    """Print 1 when expr (a bool function call) is true, else 0."""
    return (f'    <if test="{expr}">\n'
            '      <print value="1"/>\n'
            '      <else>\n'
            '        <print value="0"/>\n'
            '      </else>\n'
            '    </if>')


# --- independent Python oracles derived from the library's stated contract ---

def oracle_sum(values: list[int], length: int) -> int:
    return sum(values[:length]) & MASK64


def oracle_min(values: list[int], length: int) -> int:
    if length <= 0:
        return 0
    return min(values[:length])


def oracle_max(values: list[int], length: int) -> int:
    if length <= 0:
        return 0
    return max(values[:length])


def oracle_is_sorted(values: list[int], length: int) -> bool:
    return all(values[i - 1] <= values[i] for i in range(1, length))


def oracle_binary_search(values: list[int], length: int, target: int) -> int:
    for index in range(length):
        if values[index] == target:
            return index
    return -1


def oracle_lower_bound(values: list[int], length: int, target: int) -> int:
    return bisect.bisect_left(values[:length], target)


def oracle_sort(values: list[int], length: int) -> list[int]:
    """The sorted prefix a[0..len); the tail past len stays untouched."""
    return sorted(values[:length]) + values[length:]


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
    """A program next to a copy of array.html that imports it."""
    shutil.copyfile(MODULE, directory / "array.html")
    path = directory / "app.html"
    path.write_text(
        '<program>\n'
        '  <import path="./array.html"/>\n'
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
    with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-array-src-") as directory:
        return compose(write_app(Path(directory), body))


def demo_source() -> str:
    return compose(DEMO)


class PairMixin:
    """Run one source on N2 and, when gcc exists, on the generated-C oracle."""

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-array-") as directory:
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
        array_only = ('<function name="first" params="a:u64[]" returns="u64">'
                      '<return value="a[0]"/></function>')
        self.assertTrue(diagnostics.check(array_only, target="linux",
                                          file=str(MODULE))["ok"])
        for target in ("kernel", "user"):
            with self.subTest(target=target):
                refused = diagnostics.check(text, target=target, file=str(MODULE))
                self.assertFalse(refused["ok"])
                self.assertTrue(refused["diagnostics"])
                # The array reference parameter is refused by name as Linux-only.
                param = diagnostics.check(array_only, target=target,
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

    def test_generated_c_keeps_reference_parameters_void_return_and_signed_types(self):
        emitted = compile_html(demo_source(), target="linux")
        self.assertIn(
            "uint64_t htmlk_fn_sum_u64(struct htmlk_aref_u64 htmlk_v_a, "
            "uint64_t htmlk_v_len) {", emitted)
        self.assertIn(
            "int64_t htmlk_fn_min_i64(struct htmlk_aref_i64 htmlk_v_a, "
            "int64_t htmlk_v_len) {", emitted)
        self.assertIn(
            "uint64_t htmlk_fn_is_sorted_u64(struct htmlk_aref_u64 htmlk_v_a, "
            "uint64_t htmlk_v_len) {", emitted)
        self.assertIn(
            "void htmlk_fn_reverse_u64_inplace(struct htmlk_aref_u64 htmlk_v_a, "
            "uint64_t htmlk_v_len) {", emitted)
        self.assertIn(
            "int64_t htmlk_fn_binary_search_u64(struct htmlk_aref_u64 htmlk_v_a, "
            "uint64_t htmlk_v_len, uint64_t htmlk_v_target) {", emitted)
        self.assertIn(
            "uint64_t htmlk_fn_lower_bound_u64(struct htmlk_aref_u64 htmlk_v_a, "
            "uint64_t htmlk_v_len, uint64_t htmlk_v_target) {", emitted)
        self.assertIn(
            "void htmlk_fn_sort_u64_inplace(struct htmlk_aref_u64 htmlk_v_a, "
            "uint64_t htmlk_v_len) {", emitted)
        self.assertIn("return;", emitted)


class SumTests(unittest.TestCase, PairMixin):
    ARRAYS = {
        "grow": [1, 2, 3, 4, 5, 6, 7, 8],
        "wrap": [MASK64, 2, MASK64, 9, 0, 1, 2, 3],
        "one": [MASK64],
        "zero": [0, 0, 0],
    }
    CASES = [
        ("grow", 0), ("grow", 1), ("grow", 3), ("grow", 8),
        ("wrap", 0), ("wrap", 1), ("wrap", 2), ("wrap", 3), ("wrap", 8),
        ("one", 1), ("zero", 2),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_sum_empty_prefix_and_wrapping_match_the_oracle(self):
        lines = [array_decl(name, "u64", values)
                 for name, values in self.ARRAYS.items()]
        expected = []
        for name, length in self.CASES:
            lines.append(f'    <print value="sum_u64({name}, {length})"/>')
            expected.append(str(oracle_sum(self.ARRAYS[name], length)))
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class MinMaxTests(unittest.TestCase, PairMixin):
    ARRAYS = {
        "mix": [-3, 7, -9, 4, -9, 0, 2, 5],
        "extreme": [I64_MIN, I64_MAX, -1, 0],
        "single": [-42],
        "pos": [5, 4, 3, 2, 1],
    }
    CASES = [
        ("mix", 0), ("mix", -1), ("mix", -5), ("mix", 1), ("mix", 2),
        ("mix", 3), ("mix", 5), ("mix", 8),
        ("extreme", 0), ("extreme", 1), ("extreme", 2), ("extreme", 3),
        ("extreme", 4),
        ("single", 0), ("single", 1),
        ("pos", 3), ("pos", 5),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_min_and_max_cover_empty_negative_signed_extremes_and_prefixes(self):
        lines = [array_decl(name, "i64", values)
                 for name, values in self.ARRAYS.items()]
        expected = []
        for name, length in self.CASES:
            lines.append(f'    <print value="min_i64({name}, {length})"/>')
            lines.append(f'    <print value="max_i64({name}, {length})"/>')
            expected.append(str(oracle_min(self.ARRAYS[name], length)))
            expected.append(str(oracle_max(self.ARRAYS[name], length)))
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class IsSortedTests(unittest.TestCase, PairMixin):
    ARRAYS = {
        "up": [1, 2, 3, 4, 5, 6, 7, 8],
        "dups": [1, 2, 2, 2, 5, 5, 9, 9],
        "drop_first": [3, 1, 2, 4, 5, 6, 7, 8],
        "drop_last": [1, 2, 3, 4, 5, 6, 8, 7],
    }
    CASES = [
        ("up", 0), ("up", 1), ("up", 2), ("up", 8),
        ("dups", 0), ("dups", 1), ("dups", 3), ("dups", 8),
        ("drop_first", 0), ("drop_first", 1), ("drop_first", 2),
        ("drop_first", 8),
        ("drop_last", 0), ("drop_last", 1), ("drop_last", 7), ("drop_last", 8),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_sorted_duplicates_and_inversions_match_the_oracle(self):
        lines = [array_decl(name, "u64", values)
                 for name, values in self.ARRAYS.items()]
        expected = []
        for name, length in self.CASES:
            lines.append(bool_lines(f"is_sorted_u64({name}, {length})"))
            expected.append(
                "1" if oracle_is_sorted(self.ARRAYS[name], length) else "0")
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class ReverseInplaceTests(unittest.TestCase, PairMixin):
    @staticmethod
    def block(name: str, capacity: int, ops: list[int],
              initial: list[int]) -> tuple[list[str], list[str]]:
        lines = []
        expected = []
        state = list(initial) + [0] * (capacity - len(initial))
        for length in ops:
            lines.append(f'    <call value="reverse_u64_inplace({name}, {length})"/>')
            lines.extend(f'    <print value="{name}[{index}]"/>'
                         for index in range(capacity))
            state[:length] = list(reversed(state[:length]))
            expected.extend(str(value) for value in state)
        return lines, expected

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_empty_single_even_odd_partial_reversals_and_untouched_tail(self):
        lines = [
            padded_decl("pad", "u64", 8, [1, 2, 3, 4]),
            array_decl("vals", "u64", [1, 2, 3, 4, 5]),
            array_decl("even", "u64", [10, 20, 30, 40]),
        ]
        expected: list[str] = []
        for name, capacity, ops, initial in (
                ("pad", 8, [0, 1, 4, 8, 3], [1, 2, 3, 4]),
                ("vals", 5, [0, 1, 2, 2, 5, 4, 3], [1, 2, 3, 4, 5]),
                ("even", 4, [0, 1, 2, 4, 4, 3], [10, 20, 30, 40])):
            block_lines, block_expected = self.block(name, capacity, ops, initial)
            lines.extend(block_lines)
            expected.extend(block_expected)
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class BinarySearchTests(unittest.TestCase, PairMixin):
    ARRAYS = {
        "sorted8": [1, 3, 5, 7, 9, 11, 13, 15],
        "dups": [1, 3, 3, 3, 3, 7, 7, 9],
        "extreme": [0, 1, MASK64 - 1, MASK64],
        "single": [MASK64],
        "odd": [2, 4, 6, 8, 10],
    }
    CASES = [
        # empty slice, one element, found, absent, prefix length boundaries
        ("sorted8", 0, 1), ("sorted8", 1, 1), ("sorted8", 1, 3),
        ("sorted8", 2, 1), ("sorted8", 2, 3), ("sorted8", 2, 5),
        ("sorted8", 3, 1), ("sorted8", 3, 15),
        ("sorted8", 8, 0), ("sorted8", 8, 1), ("sorted8", 8, 3),
        ("sorted8", 8, 9), ("sorted8", 8, 15), ("sorted8", 8, 8),
        ("sorted8", 8, 16), ("sorted8", 8, 14),
        # duplicates resolve to the lowest index holding target
        ("dups", 8, 3), ("dups", 8, 7), ("dups", 8, 1), ("dups", 8, 9),
        ("dups", 8, 4), ("dups", 8, 0), ("dups", 8, 10),
        ("dups", 4, 3), ("dups", 2, 3), ("dups", 1, 3),
        ("dups", 5, 3), ("dups", 5, 7),
        # u64 boundary values
        ("extreme", 4, MASK64), ("extreme", 4, MASK64 - 1),
        ("extreme", 4, 0), ("extreme", 4, 1),
        ("extreme", 4, MASK64 - 2), ("extreme", 4, 2),
        ("extreme", 3, MASK64), ("extreme", 3, MASK64 - 1),
        ("single", 1, MASK64), ("single", 0, MASK64), ("single", 1, 0),
        # odd length
        ("odd", 5, 2), ("odd", 5, 4), ("odd", 5, 6), ("odd", 5, 10),
        ("odd", 5, 3), ("odd", 5, 11), ("odd", 4, 10),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_binary_search_returns_lowest_index_or_minus_one(self):
        lines = [array_decl(name, "u64", values)
                 for name, values in self.ARRAYS.items()]
        expected = []
        for name, length, target in self.CASES:
            lines.append(
                f'    <print value="binary_search_u64({name}, {length}, {target})"/>')
            expected.append(str(oracle_binary_search(
                self.ARRAYS[name], length, target)))
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class LowerBoundTests(unittest.TestCase, PairMixin):
    ARRAYS = {
        "sorted8": [1, 3, 5, 7, 9, 11, 13, 15],
        "dups": [1, 3, 3, 3, 3, 7, 7, 9],
        "extreme": [0, 1, MASK64 - 1, MASK64],
        "single": [MASK64],
        "odd": [2, 4, 6, 8, 10],
    }
    CASES = [
        ("sorted8", 0, 1), ("sorted8", 1, 0), ("sorted8", 1, 1),
        ("sorted8", 1, 2), ("sorted8", 2, 2), ("sorted8", 2, 3),
        ("sorted8", 2, 5), ("sorted8", 3, 5), ("sorted8", 3, 6),
        ("sorted8", 8, 0), ("sorted8", 8, 1), ("sorted8", 8, 2),
        ("sorted8", 8, 9), ("sorted8", 8, 15), ("sorted8", 8, 16),
        ("dups", 8, 0), ("dups", 8, 1), ("dups", 8, 2), ("dups", 8, 3),
        ("dups", 8, 4), ("dups", 8, 7), ("dups", 8, 8), ("dups", 8, 9),
        ("dups", 8, 10), ("dups", 4, 3), ("dups", 2, 3), ("dups", 1, 3),
        ("dups", 5, 7),
        ("extreme", 4, 0), ("extreme", 4, 1), ("extreme", 4, 2),
        ("extreme", 4, MASK64 - 2), ("extreme", 4, MASK64 - 1),
        ("extreme", 4, MASK64), ("extreme", 3, MASK64),
        ("single", 1, 0), ("single", 1, MASK64), ("single", 1, MASK64 - 1),
        ("single", 0, 5),
        ("odd", 5, 0), ("odd", 5, 2), ("odd", 5, 3), ("odd", 5, 10),
        ("odd", 5, 11), ("odd", 4, 10),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_lower_bound_returns_first_index_ge_target_or_length(self):
        lines = [array_decl(name, "u64", values)
                 for name, values in self.ARRAYS.items()]
        expected = []
        for name, length, target in self.CASES:
            lines.append(
                f'    <print value="lower_bound_u64({name}, {length}, {target})"/>')
            expected.append(str(oracle_lower_bound(
                self.ARRAYS[name], length, target)))
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class SortTests(unittest.TestCase, PairMixin):
    """sort_u64_inplace sorts a[0..len) ascending and leaves the tail alone."""

    ARRAYS = {
        # An array literal needs 1..64 values, so the empty slice is length 0
        # of a one-element array; its single element stays untouched.
        "empty": [0],
        "single": [7],
        "pair": [2, 1],
        "pair_sorted": [1, 2],
        "dups": [3, 1, 3, 2, 1, 3, 2, 1],
        "reverse": [9, 8, 7, 6, 5, 4, 3, 2, 1],
        "sorted": [1, 2, 3, 4, 5, 6, 7, 8],
        "extreme": [MASK64, 0, 1 << 63, (1 << 63) - 1, MASK64, 0],
        "mixed": [42, 0, 17, 0, MASK64, 5],
    }
    CASES = [
        ("empty", 0), ("single", 1), ("single", 0),
        ("pair", 2), ("pair", 1), ("pair", 0),
        ("pair_sorted", 2),
        ("dups", 8), ("dups", 5), ("dups", 2),
        ("reverse", 9), ("reverse", 4),
        ("sorted", 8), ("sorted", 3),
        ("extreme", 6), ("extreme", 3), ("extreme", 1),
        ("mixed", 6), ("mixed", 4),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_sort_matches_the_oracle_and_is_sorted_afterwards(self):
        lines = [array_decl(name, "u64", values)
                 for name, values in self.ARRAYS.items()]
        expected: list[str] = []
        for name, length in self.CASES:
            lines.append(f'    <call value="sort_u64_inplace({name}, {length})"/>')
            for value in oracle_sort(self.ARRAYS[name], length):
                lines.append(f'    <print value="{value}"/>')
            expected.extend(str(value) for value in oracle_sort(self.ARRAYS[name], length))
            lines.extend(bool_lines(f"is_sorted_u64({name}, {length})").splitlines())
            expected.append("1")
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_sort_leaves_the_tail_past_len_untouched(self):
        lines = [
            padded_decl("pad", "u64", 8, [5, 1, 4, 2]),
            '    <call value="sort_u64_inplace(pad, 4)"/>',
        ]
        expected: list[str] = []
        state = [5, 1, 4, 2, 0, 0, 0, 0]
        state[:4] = sorted(state[:4])
        for index in range(8):
            lines.append(f'    <print value="pad[{index}]"/>')
            expected.append(str(state[index]))
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_sort_result_feeds_binary_search_and_lower_bound(self):
        lines = [
            array_decl("v", "u64", [5, 1, 4, 2, 8, 3, 4]),
            '    <call value="sort_u64_inplace(v, 7)"/>',
            '    <print value="binary_search_u64(v, 7, 4)"/>',
            '    <print value="lower_bound_u64(v, 7, 4)"/>',
            '    <print value="binary_search_u64(v, 7, 99)"/>',
        ]
        self.check_both(source_for("\n".join(lines)),
                        stdout=("3\n3\n-1\n").encode())

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_sort_on_an_already_sorted_slice_keeps_every_value(self):
        lines = [array_decl("v", "u64", [1, 2, 2, 3, 5]),
                 '    <call value="sort_u64_inplace(v, 5)"/>']
        expected = []
        for index in range(5):
            lines.append(f'    <print value="v[{index}]"/>')
            expected.append(str([1, 2, 2, 3, 5][index]))
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())


class CapacityFaultTests(unittest.TestCase, PairMixin):
    """The capacity travels with the reference parameter and guards each access."""

    GROW = [1, 2, 3, 4, 5, 6, 7, 8]
    SIGNED = [-1, -2, -3, -4, -5, -6, -7, -8]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_length_above_capacity_faults_identically_on_both_backends(self):
        grow = array_decl("grow", "u64", self.GROW)
        signed = array_decl("signed8", "i64", self.SIGNED)
        cases = {
            "sum_u64": (grow
                        + '\n    <print value="sum_u64(grow, 9)"/>'),
            "sum_u64_max_len": (
                grow
                + '\n    <print value="sum_u64(grow, 18446744073709551615)"/>'),
            "min_i64": (signed
                        + '\n    <print value="min_i64(signed8, 9)"/>'),
            "min_i64_max_len": (
                signed
                + '\n    <print value="min_i64(signed8, 9223372036854775807)"/>'),
            "max_i64": (signed
                        + '\n    <print value="max_i64(signed8, 9)"/>'),
            "is_sorted_u64": (
                grow + '\n' + bool_lines("is_sorted_u64(grow, 9)")),
            "reverse_u64_inplace": (
                grow
                + '\n    <call value="reverse_u64_inplace(grow, 9)"/>'
                + '\n    <print value="1"/>'),
            "reverse_u64_inplace_max_len": (
                grow
                + '\n    <call value="reverse_u64_inplace(grow, '
                  '18446744073709551615)"/>'
                + '\n    <print value="1"/>'),
            "binary_search_u64": (
                grow
                + '\n    <print value="binary_search_u64(grow, 9, 99)"/>'),
            "binary_search_u64_max_len": (
                grow
                + '\n    <print value="binary_search_u64(grow, '
                  '18446744073709551615, 5)"/>'),
            "lower_bound_u64": (
                grow
                + '\n    <print value="lower_bound_u64(grow, 9, 99)"/>'),
            "lower_bound_u64_max_len": (
                grow
                + '\n    <print value="lower_bound_u64(grow, '
                  '18446744073709551615, 5)"/>'),
            "sort_u64_inplace": (
                grow
                + '\n    <call value="sort_u64_inplace(grow, 9)"/>'
                + '\n    <print value="1"/>'),
            "sort_u64_inplace_max_len": (
                grow
                + '\n    <call value="sort_u64_inplace(grow, '
                  '18446744073709551615)"/>'
                + '\n    <print value="1"/>'),
        }
        for name, body in cases.items():
            with self.subTest(function=name):
                self.check_both(source_for(body), code=66, stdout=b"",
                                stderr=BOUNDS_MARKER)


class DemoAppTests(unittest.TestCase, PairMixin):
    """examples/stdlib/array-app.html is deterministic for a given stdin."""

    @staticmethod
    def expected_output(values: list[int], target: int) -> bytes:
        length = len(values)
        sorted_input = oracle_is_sorted(values, length)
        lines = [
            f"sum: {oracle_sum(values, length)}".encode(),
            b"sorted: " + (b"true" if sorted_input else b"false"),
        ]
        if sorted_input:
            lines.append(
                f"lower_bound: {oracle_lower_bound(values, length, target)}".encode())
            lines.append(
                f"binary_search: {oracle_binary_search(values, length, target)}".encode())
        else:
            lines.append(b"lower_bound: n/a")
            lines.append(b"binary_search: n/a")
        lines.append(b"reversed:")
        lines.extend(str(value).encode() for value in reversed(values))
        return b"\n".join(lines) + b"\n"

    CASES = [
        (b"0 5\n", [], 5),
        (b"1 42 42\n", [42], 42),
        (b"1 42 7\n", [42], 7),
        (b"5 1 3 5 7 9 5\n", [1, 3, 5, 7, 9], 5),
        (b"5 1 3 5 7 9 4\n", [1, 3, 5, 7, 9], 4),
        (b"5 1 3 5 7 9 10\n", [1, 3, 5, 7, 9], 10),
        (b"6 5 1 4 2 8 3 4\n", [5, 1, 4, 2, 8, 3], 4),
        (b"8 2 2 2 2 2 2 2 2 2\n", [2] * 8, 2),
        (b"4 18446744073709551615 1 18446744073709551615 1 1\n",
         [MASK64, 1, MASK64, 1], 1),
        (b"4 18446744073709551615 18446744073709551615 "
         b"18446744073709551615 18446744073709551615 18446744073709551615\n",
         [MASK64] * 4, MASK64),
        (b"64 " + b" ".join(str(value).encode() for value in range(1, 65))
         + b" 30\n", list(range(1, 65)), 30),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_reads_count_values_target_and_prints_the_oracle_result(self):
        source = demo_source()
        for data, values, target in self.CASES:
            with self.subTest(stdin=data[:40]):
                self.check_both(source, stdin=data,
                                stdout=self.expected_output(values, target))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_rejects_count_above_the_64_element_array(self):
        source = demo_source()
        data = (b"65 "
                + b" ".join(str(value).encode() for value in range(1, 66))
                + b" 1\n")
        self.check_both(source, stdin=data, code=66, stdout=b"",
                        stderr=BOUNDS_MARKER)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_reports_input_errors_identically_on_both_backends(self):
        source = demo_source()
        for data, stderr in (
                (b"", INPUT_EOF),
                (b"3 1 2\n", INPUT_EOF),
                (b"2 4 5\n", INPUT_EOF),
                (b"abc\n", INPUT_INVALID),
                (b"2 4 -5 4\n", INPUT_RANGE),
                (b"2 18446744073709551616 1 1\n", INPUT_RANGE)):
            with self.subTest(stdin=data):
                self.check_both(source, stdin=data, code=67, stdout=b"",
                                stderr=stderr)


if __name__ == "__main__":
    unittest.main()
