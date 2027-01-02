"""Linux N2: a halving-search proof uses the real worst-case shrink for k.

``_halving_search_cap`` proves a ``<while test="lo < hi" max="M">`` binary
search bounded by its own test and drops the hidden ``max=`` counter. For
``mid = lo + (hi - lo) / k`` with ``k >= 3`` the ``lo = mid + 1`` branch leaves
a span of ``d - floor(d / k) - 1`` (about ``(1 - 1/k) * d``), not ``d / 2``.
The proof used to simulate ``span //= 2`` for every ``k >= 2``, so it
under-estimated the iteration count and stripped the ``max=`` guard from a
loop that really runs longer, making native disagree with generated C.

Each case below is checked against the exact expected output and, when a host
gcc exists, against the generated-C oracle.
"""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.native_x86 import _CodeGen  # noqa: E402

GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


def run_native(source: str, work: Path) -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=b"", capture_output=True,
                          timeout=30, check=False)


def run_c(source: str, work: Path) -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary)], input=b"", capture_output=True,
                          timeout=30, check=False)


def proven_loops(source: str) -> int:
    """How many loops the Linux optimizer proves and lowers without max=."""
    ir = lower(source, target="linux")
    gen = _CodeGen(ir)
    gen.run()
    return len(gen._proven_loop_counters)


def search_program(k: int, hi: int, max_iter: int, *, lo: int = 0,
                   target: int = 1000000) -> str:
    """A binary search that always takes the ``lo = mid + 1`` branch."""
    return ('<program><main>'
            f'<let name="lo" type="u64" value="{lo}"/>'
            f'<let name="hi" type="u64" value="{hi}"/>'
            f'<let name="target" type="u64" value="{target}"/>'
            f'<while test="lo &lt; hi" max="{max_iter}">'
            f'<let name="mid" type="u64" value="lo + (hi - lo) / {k}"/>'
            '<if test="mid &lt; target">'
            '<set name="lo" value="mid + 1"/>'
            '<else><set name="hi" value="mid"/></else>'
            '</if></while>'
            '<print value="lo"/><print value="hi"/><halt/>'
            '</main></program>')


def worst_steps(k: int, span: int) -> int:
    """Exact worst-case iterations: d -> max(d // k, d - d // k - 1)."""
    steps = 0
    while span >= 1:
        steps += 1
        span = max(span // k, span - span // k - 1)
    return steps


# The two minimal reproducers from the post-#632 verification audit.
K3_AUDIT_REPRODUCER = """<program>
  <main>
    <let name="lo" type="u64" value="0"/>
    <let name="hi" type="u64" value="100"/>
    <let name="target" type="u64" value="1000000"/>
    <while test="lo &lt; hi" max="7">
      <let name="mid" type="u64" value="lo + (hi - lo) / 3"/>
      <if test="mid &lt; target">
        <set name="lo" value="mid + 1"/>
      <else>
        <set name="hi" value="mid"/>
      </else>
      </if>
    </while>
    <print value="lo"/>
    <print value="hi"/>
    <halt/>
  </main>
</program>
"""

K4_AUDIT_REPRODUCER = """<program>
  <main>
    <let name="lo" type="u64" value="0"/>
    <let name="hi" type="u64" value="120"/>
    <let name="target" type="u64" value="1000000"/>
    <while test="lo &lt; hi" max="10">
      <let name="mid" type="u64" value="lo + (hi - lo) / 4"/>
      <if test="mid &lt; target">
        <set name="lo" value="mid + 1"/>
      <else>
        <set name="hi" value="mid"/>
      </else>
      </if>
    </while>
    <print value="lo"/>
    <print value="hi"/>
    <halt/>
  </main>
</program>
"""


class HalvingSearchCapTests(unittest.TestCase):
    """A max= below the true worst-case iteration count stays in the loop."""

    def assert_exact_and_parity(self, source: str, expected: bytes) -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-halving-cap-") as directory:
            work = Path(directory)
            if HOST:
                native = run_native(source, work)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (0, expected, b""))
            if HOST and GCC:
                oracle = run_c(source, work)
                self.assertEqual(
                    (oracle.returncode, oracle.stdout, oracle.stderr),
                    (0, expected, b""))

    def test_k3_audit_reproducer_matches_c(self):
        # Before the fix native dropped max=7 and printed 100\n100\n while
        # generated C stopped after seven iterations at 96\n100\n.
        self.assert_exact_and_parity(K3_AUDIT_REPRODUCER, b"96\n100\n")

    def test_k4_audit_reproducer_matches_c(self):
        # Before the fix native printed 120\n120\n vs C 115\n120\n.
        self.assert_exact_and_parity(K4_AUDIT_REPRODUCER, b"115\n120\n")

    def test_tight_max_guards_stop_before_the_search_finishes(self):
        cases = (
            # k=2 still halves: max=6 keeps the guard, max=7 is proven and
            # the loop ends naturally on the same iteration.
            (2, 100, 6, b"100\n100\n"),
            (2, 100, 7, b"100\n100\n"),
            (3, 100, 7, b"96\n100\n"),
            (3, 100, 9, b"99\n100\n"),
            (4, 120, 10, b"115\n120\n"),
            (4, 120, 13, b"119\n120\n"),
            (16, 1000, 10, b"480\n1000\n"),
            (16, 1000, 72, b"999\n1000\n"),
            (64, 100000, 17, b"23497\n100000\n"),
            (64, 100000, 502, b"99999\n100000\n"),
        )
        for k, hi, max_iter, expected in cases:
            with self.subTest(k=k, hi=hi, max_iter=max_iter):
                self.assert_exact_and_parity(
                    search_program(k, hi, max_iter), expected)

    def test_cap_equal_to_the_true_worst_case_still_runs_to_completion(self):
        cases = (
            (2, 100, b"100\n100\n"),
            (3, 100, b"100\n100\n"),
            (4, 120, b"120\n120\n"),
            (16, 1000, b"1000\n1000\n"),
            (64, 100000, b"100000\n100000\n"),
        )
        for k, hi, expected in cases:
            cap = worst_steps(k, hi)
            with self.subTest(k=k, hi=hi, cap=cap):
                self.assert_exact_and_parity(
                    search_program(k, hi, cap), expected)
                self.assert_exact_and_parity(
                    search_program(k, hi, cap + 1), expected)

    def test_derived_cap_matches_the_worst_case_shrink(self):
        # max=cap is proven (the test lo < hi is pure), max=cap-1 is not:
        # the old span //= 2 simulation proved k >= 3 with max=cap-1 (or
        # even the log2 cap) and dropped the guard too early.
        for k, hi in ((2, 100), (2, 128), (3, 100), (3, 120), (4, 120),
                      (16, 1000), (64, 100000), (3, 8), (16, 8), (64, 8)):
            cap = worst_steps(k, hi)
            with self.subTest(k=k, hi=hi, cap=cap):
                self.assertEqual(proven_loops(search_program(k, hi, cap)), 1)
                self.assertEqual(proven_loops(search_program(k, hi, cap - 1)), 0)
        self.assertEqual(worst_steps(2, 100), (100).bit_length())
        self.assertEqual(worst_steps(2, 128), (128).bit_length())

    def test_two_midpoints_use_the_slowest_divisor(self):
        # lo advances through mid16 (k=16) while hi can only fall through
        # mid2 (k=2): the proof must simulate the slow k=16 shrink.
        def source(max_iter: int) -> str:
            return ('<program><main>'
                    '<let name="lo" type="u64" value="0"/>'
                    '<let name="hi" type="u64" value="1000"/>'
                    '<let name="target" type="u64" value="1000000"/>'
                    f'<while test="lo &lt; hi" max="{max_iter}">'
                    '<let name="mid2" type="u64" value="lo + (hi - lo) / 2"/>'
                    '<let name="mid16" type="u64" value="lo + (hi - lo) / 16"/>'
                    '<if test="mid16 &lt; target">'
                    '<set name="lo" value="mid16 + 1"/>'
                    '<else><set name="hi" value="mid2"/></else>'
                    '</if></while>'
                    '<print value="lo"/><print value="hi"/><halt/>'
                    '</main></program>')
        cap = worst_steps(16, 1000)
        self.assertEqual(proven_loops(source(cap)), 1)
        self.assertEqual(proven_loops(source(cap - 1)), 0)
        self.assert_exact_and_parity(source(10), b"480\n1000\n")


if __name__ == "__main__":
    unittest.main()
