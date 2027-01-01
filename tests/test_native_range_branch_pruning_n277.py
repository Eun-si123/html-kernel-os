"""N2.77: a range-decided unsigned guard is pruned from the Linux IR.

``_proven_array_bounds`` already carries exact unsigned intervals (literal
array contents, taken guard clauses, ``<for>`` ranges and loop invariants).
N2.77 lets the same facts decide a conditional whose test those intervals
settle: a proved-false guard keeps only its fallthrough, a proved-true branch
is flattened (the unreachable alternative is dropped), and a test the ranges
leave open is untouched. The ``tiny-cpu`` interpreter's ``word > 65535`` guard
is dead because its literal ``code`` array's values top out at 25,092, and the
narrowed ``op`` range then removes ``op > 7`` and the unreachable final switch
case.

These tests pin the rewrite on both outcomes, the fault-order rule for
short-circuit boolean tests (an unknown/faulting operand before a constant
one must still run, and a range-decided operand beside a faulting one must
not settle the test), that signed tests and unproven array loads stay open,
that Ring3/kernel never call the pass, and that the ``tiny-cpu`` fixture keeps
its oracle output.
"""
from __future__ import annotations

from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import (  # noqa: E402
    CompareIR, IfIR, LetIR, LiteralIR, NotIR, VarIR, lower,
)
from compiler.native_x86 import (  # noqa: E402
    _proven_array_bounds, _test_truth, compile_kernel_source, compile_source,
    compile_user_source,
)
from scripts.benchmark_linux import tiny_cpu_input, tiny_cpu_reference  # noqa: E402

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def rewritten(source: str):
    return _proven_array_bounds(lower(source, target="linux").entry)[0]


def if_tests(nodes) -> list:
    """Every remaining IfIR test in these statements, at any depth."""
    found = []
    for node in nodes:
        if isinstance(node, IfIR):
            found.append(node.test)
            found.extend(if_tests(node.body))
            found.extend(if_tests(node.alternative))
        elif hasattr(node, "body"):
            found.extend(if_tests(node.body))
    return found


def has_literal(test, value: int) -> bool:
    if isinstance(test, CompareIR):
        return any(isinstance(side, LiteralIR) and side.value == value
                   for side in (test.left, test.right))
    return False


def scalar_facts(statements) -> dict[int, tuple[int, int]]:
    """Range facts for the top-level constant ``<let>`` bindings."""
    facts = {}
    for node in statements:
        if isinstance(node, LetIR) and isinstance(node.value, LiteralIR):
            facts[node.binding.id] = (node.value.value, node.value.value)
    return facts


def comparison_on(test, name: str):
    """The unsigned comparison inside ``test`` that reads variable ``name``."""
    if isinstance(test, CompareIR):
        if any(isinstance(side, VarIR) and side.binding.name == name
               for side in (test.left, test.right)):
            return test
        return None
    if isinstance(test, NotIR):
        return comparison_on(test.operand, name)
    for operand in getattr(test, "operands", ()):
        found = comparison_on(operand, name)
        if found is not None:
            return found
    return None


class RewriteTests(unittest.TestCase):
    def test_literal_array_hull_prunes_a_proved_false_guard(self):
        source = program(
            '<input name="k" type="u64"/>'
            '<array name="code" values="4352,4097,4865,16911,8448"/>'
            '<let name="pc" type="u64" value="0"/>'
            '<let name="status" type="u64" value="4"/>'
            '<while test="status == 4">'
            '<if test="pc >= 5"><set name="status" value="1"/><break/></if>'
            '<let name="word" type="u64" value="code[pc]"/>'
            '<if test="word &gt; 65535"><set name="status" value="2"/><break/></if>'
            '<set name="pc" value="1"/>'
            '</while><print value="k + status"/>')
        tests = if_tests(rewritten(source))
        # Only the pc bounds guard survives; word's 65,535 guard is gone.
        self.assertFalse(any(has_literal(test, 65535) for test in tests))
        self.assertTrue(any(has_literal(test, 5) for test in tests))

    def test_a_proved_true_branch_is_flattened_and_its_else_is_dropped(self):
        source = program(
            '<let name="n" type="u64" value="0"/>'
            '<for name="p" from="0" to="3">'
            '<if test="p &lt;= 5"><set name="n" value="n + p"/>'
            '<else><set name="n" value="n + 99"/></else></if></for>'
            '<print value="n"/>')
        tests = if_tests(rewritten(source))
        self.assertEqual(tests, [])

    def test_a_narrowed_guard_decides_the_next_guard(self):
        source = program(
            '<input name="k" type="u64"/>'
            '<let name="op" type="u64" value="k &amp; 15"/>'
            '<let name="status" type="u64" value="4"/>'
            '<while test="status == 4">'
            '<if test="op &gt;= 8"><set name="status" value="2"/><break/></if>'
            '<if test="op &gt; 7"><set name="status" value="3"/><break/></if>'
            '<set name="status" value="1"/><break/>'
            '</while><print value="status"/>')
        # The first guard narrows op to 0..7 on its fallthrough, so op > 7 is
        # decided false; the first test (op >= 8) remains.
        tests = if_tests(rewritten(source))
        self.assertFalse(any(has_literal(test, 7) for test in tests))
        self.assertTrue(any(has_literal(test, 8) for test in tests))

    def test_an_open_comparison_is_not_pruned(self):
        source = program(
            '<input name="k" type="u64"/>'
            '<array name="a" values="1,2"/>'
            '<let name="v" type="u64" value="a[k]"/>'
            '<if test="v &gt; 10"><print value="1"/></if><print value="2"/>')
        # a[k] has no interval until its bounds check succeeds at run time.
        self.assertTrue(any(has_literal(test, 10) for test in if_tests(rewritten(source))))

    def test_signed_comparison_stays_open(self):
        source = program(
            '<let name="s" type="i64" value="-1"/>'
            '<if test="s &lt; 0"><print value="1"/></if><print value="2"/>')
        with mock.patch("compiler.native_x86._prune_constant_branches",
                        side_effect=lambda nodes: nodes):
            rewritten_source = rewritten(source)
        self.assertTrue(any(has_literal(test, 0) for test in if_tests(rewritten_source)))

    def test_test_truth_requires_unsigned_total_operands(self):
        source = program(
            '<input name="k" type="u64"/>'
            '<array name="a" values="1,2"/>'
            '<let name="v" type="u64" value="a[k]"/>'
            '<if test="v &gt; 10 and 1 == 0"><print value="1"/></if>')
        test = if_tests(lower(source, target="linux").entry)[0]
        self.assertIsNone(_test_truth(test, {}))
        # Every operand is a total unsigned literal: the answer is decided.
        decided = program(
            '<let name="a" type="u64" value="1"/>'
            '<if test="1 &lt; 2 and 2 != 3"><print value="1"/></if>')
        known_test = if_tests(lower(decided, target="linux").entry)[0]
        self.assertIs(_test_truth(known_test, {}), True)


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class ExecutionTests(unittest.TestCase):
    def run_native(self, source: str, stdin: bytes = b""):
        with tempfile.TemporaryDirectory(prefix="htmlk-n277-") as directory:
            binary = Path(directory) / "native"
            compile_source(source).write(binary)
            return subprocess.run([str(binary)], input=stdin,
                                  capture_output=True, timeout=20)

    def check_parity(self, source: str, stdin: bytes, expected: bytes):
        got = self.run_native(source, stdin)
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (0, expected, b""))
        if GCC:
            with tempfile.TemporaryDirectory(prefix="htmlk-n277-gcc-") as directory:
                c_path = Path(directory) / "oracle.c"
                c_path.write_text(compile_html(source, target="linux"),
                                  encoding="utf-8")
                oracle = Path(directory) / "oracle"
                built = subprocess.run(
                    ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                     str(c_path), "-o", str(oracle)],
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(built.returncode, 0, built.stderr)
                want = subprocess.run([str(oracle)], input=stdin,
                                      capture_output=True, timeout=20)
                self.assertEqual((want.returncode, want.stdout, want.stderr),
                                 (0, expected, b""))

    def test_pruned_and_flattened_branches_keep_their_output(self):
        source = program(
            '<input name="k" type="u64"/>'
            '<array name="code" values="4352,4097,4865,16911,8448,12848,8240,25092"/>'
            '<let name="pc" type="u64" value="0"/>'
            '<let name="status" type="u64" value="4"/>'
            '<let name="n" type="u64" value="0"/>'
            '<while test="status == 4">'
            '<if test="pc >= 8"><set name="status" value="1"/><break/></if>'
            '<let name="word" type="u64" value="code[pc]"/>'
            '<if test="word &gt; 65535"><set name="status" value="2"/><break/></if>'
            '<set name="n" value="n + code[pc]"/>'
            '<set name="pc" value="pc + 1"/>'
            '</while>'
            '<for name="p" from="0" to="3">'
            '<if test="p &lt;= 5"><set name="n" value="n + p + k"/>'
            '<else><set name="n" value="n + 1000"/></else></if></for>'
            '<print value="n"/><print value="status"/>')
        self.check_parity(source, b"7\n", b"84887\n1\n")

    def check_fault_kept(self, source: str, code: int, stderr: bytes,
                         decided: bool):
        # The range facts reaching the guard decide the `x` comparison, yet the
        # test must stay open because its other operand may fault, and the
        # whole guard must survive the N2.77 rewrite.
        original = lower(source, target="linux").entry
        guard = if_tests(original)[0]
        facts = scalar_facts(original)
        x_test = comparison_on(guard, "x")
        self.assertIsNotNone(x_test)
        self.assertIs(_test_truth(x_test, facts), decided)
        self.assertIsNone(_test_truth(guard, facts))
        self.assertEqual(len(if_tests(rewritten(source))), 1)
        got = self.run_native(source)
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (code, b"", stderr))
        if GCC:
            with tempfile.TemporaryDirectory(prefix="htmlk-n277-gcc-") as directory:
                c_path = Path(directory) / "oracle.c"
                c_path.write_text(compile_html(source, target="linux"),
                                  encoding="utf-8")
                oracle = Path(directory) / "oracle"
                built = subprocess.run(
                    ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                     str(c_path), "-o", str(oracle)],
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(built.returncode, 0, built.stderr)
                want = subprocess.run([str(oracle)], capture_output=True, timeout=20)
                self.assertEqual((want.returncode, want.stdout, want.stderr),
                                 (code, b"", stderr))

    def test_fact_true_in_and_before_divide_by_zero_keeps_the_fault(self):
        # x == 2 is decided true by the facts, but an `and` must still
        # evaluate y, so the divide-by-zero fault must survive.
        source = program(
            '<let name="x" value="2"/>'
            '<let name="z" value="0"/>'
            '<if test="x == 2 and (10 / z) == 0"><print value="1"/>'
            '<else><print value="2"/></else></if>'
            '<print value="99"/>')
        self.check_fault_kept(source, 65, b"HTMLK_DIVIDE_BY_ZERO\n", True)

    def test_fact_false_in_or_before_divide_by_zero_keeps_the_fault(self):
        # x == 9 is decided false, but an `or` must still evaluate the right
        # operand, so the divide-by-zero fault must survive.
        source = program(
            '<let name="x" value="2"/>'
            '<let name="z" value="0"/>'
            '<if test="x == 9 or (10 / z) == 0"><print value="1"/>'
            '<else><print value="2"/></else></if>'
            '<print value="99"/>')
        self.check_fault_kept(source, 65, b"HTMLK_DIVIDE_BY_ZERO\n", False)

    def test_not_over_fact_false_or_divide_by_zero_keeps_the_fault(self):
        # `not` of an undecided `or` (fact-false left, faulting right) is still
        # undecided; the fault must survive.
        source = program(
            '<let name="x" value="2"/>'
            '<let name="z" value="0"/>'
            '<if test="not (x == 9 or (10 / z) == 0)"><print value="1"/>'
            '<else><print value="2"/></else></if>'
            '<print value="99"/>')
        self.check_fault_kept(source, 65, b"HTMLK_DIVIDE_BY_ZERO\n", False)

    def test_out_of_bounds_load_before_fact_false_and_keeps_the_fault(self):
        # a[i] is out of bounds and runs first; the range-decided x == 9 after
        # it cannot drop the load or the bounds fault.
        source = program(
            '<array name="a" values="1,2,3"/>'
            '<let name="i" value="3"/>'
            '<let name="x" value="2"/>'
            '<if test="a[i] == 0 and x == 9"><print value="1"/>'
            '<else><print value="2"/></else></if>'
            '<print value="99"/>')
        self.check_fault_kept(source, 66, b"HTMLK_ARRAY_BOUNDS\n", False)

    def test_out_of_bounds_load_before_fact_true_or_keeps_the_fault(self):
        # Same out-of-bounds load before a range-decided true operand in `or`.
        source = program(
            '<array name="a" values="1,2,3"/>'
            '<let name="i" value="3"/>'
            '<let name="x" value="2"/>'
            '<if test="a[i] == 0 or x == 2"><print value="1"/>'
            '<else><print value="2"/></else></if>'
            '<print value="99"/>')
        self.check_fault_kept(source, 66, b"HTMLK_ARRAY_BOUNDS\n", True)

    def test_fault_order_in_short_circuit_boolean_tests_is_kept(self):
        # a[i] is out of bounds and must fault before "1 == 0" can decide and.
        and_source = program(
            '<let name="i" type="u64" value="2"/>'
            '<array name="a" values="1,2"/>'
            '<if test="a[i] == 0 and 1 == 0"><print value="1"/></if>')
        got = self.run_native(and_source)
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))
        # Likewise an out-of-bounds operand before a constant true in or.
        or_source = program(
            '<let name="i" type="u64" value="2"/>'
            '<array name="a" values="1,2"/>'
            '<if test="a[i] == 0 or 1 == 1"><print value="1"/></if>')
        got = self.run_native(or_source)
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))

    def test_tiny_cpu_guard_is_pruned_and_output_matches_its_oracle(self):
        source = (ROOT / "benchmarks" / "linux" / "tiny-cpu.html").read_text(
            encoding="utf-8")
        self.assertFalse(any(has_literal(test, 65535)
                             for test in if_tests(rewritten(source))))
        self.assertFalse(any(has_literal(test, 7)
                             for test in if_tests(rewritten(source))))
        for limit in (1, 9, 200):
            got = self.run_native(source, tiny_cpu_input(limit))
            self.assertEqual((got.returncode, got.stderr), (0, b""))
            self.assertEqual(got.stdout, tiny_cpu_reference(4 * limit + 16, limit))


class TargetGateTests(unittest.TestCase):
    def test_ring3_and_kernel_never_run_the_range_branch_pass(self):
        user_source = (
            '<program><main><let name="x" type="u64" value="1"/>'
            '<if test="x &lt; 2"><print value="1"/></if><print value="2"/>'
            '<halt/></main></program>')
        kernel_source = (
            '<kernel arch="x86_64"><onboot>'
            '<let name="x" type="u64" value="1"/>'
            '<if test="x &lt; 2"><print value="1"/></if><print value="2"/>'
            '<halt/></onboot></kernel>')
        with mock.patch("compiler.native_x86._test_truth",
                        side_effect=AssertionError(
                            "range branch pass ran on Ring3/kernel")):
            compile_user_source(user_source)
            compile_kernel_source(kernel_source)


if __name__ == "__main__":
    unittest.main()
