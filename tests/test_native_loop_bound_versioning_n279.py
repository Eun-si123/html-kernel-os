"""N2.79: loop-versioned array bounds guards for bounded leaf loops.

``_proven_array_bounds`` already proves an array index inside its length from
interval facts. An input-bounded loop such as the ``sieve`` marking loop
(``while m <= limit: composite[m / 64] = ...``) has no static interval for
``limit``, so the per-iteration bounds guard stayed in the hot loop body.

The new pre-pass ``_version_bounded_loops`` finds a leaf loop (no nested loop,
declaration or call in its body) whose unsigned test caps a written variable
``v`` at a stable variable ``B`` and whose body has a runtime-checked access
indexed by ``v``, ``v / D`` or ``v >> s`` before any write to ``v``. It wraps
the loop in a guard ``B < D * length`` (``D * length + 1`` for an exclusive
test) with a cloned fast copy and the original slow copy. In the fast copy
the guard narrows ``B`` and the loop test caps ``v``, so the access proof drops
the bounds guard; otherwise the original loop still faults at the same place.

These tests pin the guard/threshold shapes, the negative predicates, the
Ring3/kernel gate, the unguarded fast copy and the guarded slow copy, the
``sieve`` transformation, and native <-> C parity including the exact boundary
inputs where the fast path stops applying and the slow path faults.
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

from compiler import native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import (  # noqa: E402
    ArrayFieldIR, ArrayLoadIR, ArrayType, BinaryIR, BinaryOp, Binding,
    BoundsRule, CallIR, CompareIR, CompareOp, FaultRule, IfIR, LetIR,
    LiteralIR, Pos, RepeatIR, SetIR, StoreIR, Type, VarIR, WhileIR, lower,
)
from compiler.native_x86 import (  # noqa: E402
    _PROVEN_LIMIT, _proven_array_bounds, _version_bounded_loops,
    _versioned_loop_candidate, compile_kernel_source, compile_source,
    compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
BOUNDS_STATUS = 66
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
POS = Pos(1, 1)
U64 = Type.U64


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def versioned_ifs(statements):
    """Every guard-wrapped fast/slow loop pair in a rewritten statement tree."""
    found = []

    def walk(nodes):
        for node in nodes:
            if isinstance(node, IfIR):
                if (len(node.body) == 1 and isinstance(node.body[0], WhileIR)
                        and len(node.alternative) == 1
                        and isinstance(node.alternative[0], WhileIR)):
                    found.append(node)
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (WhileIR, RepeatIR)):
                walk(node.body)

    walk(statements)
    return found


def while_loops(statements):
    found = []

    def walk(nodes):
        for node in nodes:
            if isinstance(node, WhileIR):
                found.append(node)
                walk(node.body)
            elif isinstance(node, IfIR):
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, RepeatIR):
                walk(node.body)

    walk(statements)
    return found


def guarded_nodes(nodes):
    """Every runtime-checked array access node in a statement tree."""
    found = []

    def walk_expr(expr):
        if (isinstance(expr, (ArrayLoadIR, ArrayFieldIR))
                and expr.bounds is BoundsRule.RUNTIME_CHECKED):
            found.append(expr)
        for child in expr.children():
            walk_expr(child)

    def walk(nodes):
        for node in nodes:
            if isinstance(node, StoreIR):
                if node.bounds is BoundsRule.RUNTIME_CHECKED:
                    found.append(node)
                walk_expr(node.index)
                walk_expr(node.value)
            elif isinstance(node, IfIR):
                walk_expr(node.test)
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, WhileIR):
                walk_expr(node.test)
                walk(node.body)
            elif isinstance(node, RepeatIR):
                walk(node.body)
            elif isinstance(node, (SetIR, LetIR)):
                walk_expr(node.value)

    walk(nodes)
    return found


def call_count(statements) -> int:
    """Number of ``CallIR`` nodes in every expression slot of a statement tree."""
    count = 0

    def walk_expr(expr):
        nonlocal count
        if expr is None:
            return
        if isinstance(expr, CallIR):
            count += 1
        for child in expr.children():
            walk_expr(child)

    def walk(nodes):
        for node in nodes:
            if isinstance(node, StoreIR):
                walk_expr(node.index)
                walk_expr(node.value)
            elif isinstance(node, IfIR):
                walk_expr(node.test)
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, WhileIR):
                walk_expr(node.test)
                walk(node.body)
            elif isinstance(node, RepeatIR):
                walk(node.body)
            elif isinstance(node, (SetIR, LetIR)):
                walk_expr(node.value)

    walk(statements)
    return count


def rewritten(source: str):
    return _proven_array_bounds(lower(source, target="linux").entry)


def run_native(source: str, stdin: bytes = b"") -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory(prefix="htmlk-n279-") as directory:
        binary = Path(directory) / "native"
        compile_source(source).write(binary)
        return subprocess.run([str(binary)], input=stdin,
                              capture_output=True, timeout=20)


def check_parity(case: unittest.TestCase, source: str, stdin: bytes,
                 outcome: tuple[int, bytes, bytes] | None = None
                 ) -> subprocess.CompletedProcess:
    if not HOST:
        case.skipTest("executes Linux x86-64 machine code")
    native = run_native(source, stdin)
    if outcome is not None:
        case.assertEqual((native.returncode, native.stdout, native.stderr), outcome)
    if GCC:
        with tempfile.TemporaryDirectory(prefix="htmlk-n279-gcc-") as directory:
            c_path = Path(directory) / "oracle.c"
            c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
            oracle = Path(directory) / "oracle"
            built = subprocess.run(
                ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(c_path), "-o", str(oracle)],
                capture_output=True, text=True, timeout=60)
            case.assertEqual(built.returncode, 0, built.stderr)
            want = subprocess.run([str(oracle)], input=stdin,
                                  capture_output=True, timeout=20)
            case.assertEqual(
                (native.returncode, native.stdout, native.stderr),
                (want.returncode, want.stdout, want.stderr))
    return native


def bitmap_loop(body: str = "", length: int = 8) -> str:
    """``bits`` (``length`` u64 words) filled for ``m = 0..n`` stepping by 16."""
    return program(
        f'<array name="bits" type="u64" length="{length}"/>'
        '<input name="n" type="u64"/>'
        '<let name="m" type="u64" value="0"/>'
        '<while test="m &lt;= n">'
        '<store name="bits" index="m / 64" '
        'value="bits[m / 64] | (1 &lt;&lt; (m % 64))"/>'
        f'{body}'
        '<set name="m" value="m + 16"/></while>'
        '<print value="bits[0]"/><print value="bits[1]"/>')


TWICE = ('<function name="twice" params="x:u64" returns="u64">'
         '<return value="x * 2"/></function>')


def guarded_loop(body: str) -> str:
    """A bounded leaf loop ``i = 0..n`` whose body is ``body`` plus ``i += 1``."""
    return program(
        '<array name="a" type="u64" length="30"/>'
        '<input name="n" type="u64"/>'
        '<let name="i" type="u64" value="0"/>'
        '<let name="s" type="u64" value="0"/>'
        '<while test="i &lt; n">'
        f'{body}'
        '<set name="i" value="i + 1"/></while>'
        '<print value="a[0]"/>',
        functions=TWICE)


class VersioningShapeTests(unittest.TestCase):
    """The pre-pass guard threshold and the fast/slow proof split."""

    def test_inclusive_division_loop_gets_guard_and_fast_copy(self):
        source = bitmap_loop(length=8)
        result, unguarded = rewritten(source)
        guards = versioned_ifs(result)
        self.assertEqual(len(guards), 1)
        guard = guards[0]
        self.assertIsInstance(guard.test, CompareIR)
        self.assertIs(guard.test.op, CompareOp.LT)
        self.assertIsInstance(guard.test.left, VarIR)
        self.assertEqual(guard.test.left.binding.name, "n")
        self.assertEqual(guard.test.right.value, 8 * 64)
        # array access in the fast loop and its inner load are both proven
        fast_guarded = guarded_nodes(guard.body)
        slow_guarded = guarded_nodes(guard.alternative)
        self.assertEqual(len(fast_guarded), 2)
        self.assertEqual(len(slow_guarded), 2)
        for node in fast_guarded:
            self.assertIn(id(node), unguarded)
        for node in slow_guarded:
            self.assertNotIn(id(node), unguarded)

    def test_exclusive_test_uses_length_plus_one_threshold(self):
        source = program(
            '<array name="a" type="u64" length="30"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n"><store name="a" index="i" value="i"/>'
            '<set name="i" value="i + 1"/></while><print value="a[0]"/>')
        result, unguarded = rewritten(source)
        guards = versioned_ifs(result)
        self.assertEqual(len(guards), 1)
        self.assertEqual(guards[0].test.right.value, 31)
        fast = guarded_nodes(guards[0].body)
        self.assertEqual(len(fast), 1)
        self.assertIn(id(fast[0]), unguarded)

    def test_shift_and_direct_index_scales(self):
        shifted = program(
            '<array name="a" type="u64" length="5"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt;= n"><store name="a" index="i &gt;&gt; 3" value="i"/>'
            '<set name="i" value="i + 8"/></while><print value="a[0]"/>')
        result, _ = rewritten(shifted)
        guards = versioned_ifs(result)
        self.assertEqual(len(guards), 1)
        self.assertEqual(guards[0].test.right.value, 5 << 3)
        direct = program(
            '<array name="a" type="u64" length="40"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt;= n"><store name="a" index="i" value="i"/>'
            '<set name="i" value="i + 1"/></while><print value="a[0]"/>')
        result, _ = rewritten(direct)
        guards = versioned_ifs(result)
        self.assertEqual(len(guards), 1)
        self.assertEqual(guards[0].test.right.value, 40)

    def test_literal_bound_flattens_to_the_fast_copy_only(self):
        source = program(
            '<array name="a" type="u64" length="8"/>'
            '<let name="limit" value="7"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt;= limit"><store name="a" index="i" value="i"/>'
            '<set name="i" value="i + 1"/></while><print value="a[7]"/>')
        result, unguarded = rewritten(source)
        self.assertEqual(versioned_ifs(result), [])
        self.assertEqual(len(guarded_nodes(result)), 1)
        self.assertEqual(len(unguarded), 1)

    def test_negative_shapes_stay_unversioned(self):
        tail = '<print value="a[0]"/>'
        head = ('<array name="a" type="u64" length="30"/>'
                '<input name="n" type="u64"/>'
                '<let name="i" type="u64" value="0"/>')
        cases = {
            "bound rewritten": program(head + (
                '<while test="i &lt; n"><store name="a" index="i" value="i"/>'
                '<set name="n" value="n + 0"/><set name="i" value="i + 1"/></while>') + tail),
            "access after write": program(head + (
                '<while test="i &lt; n"><set name="i" value="i + 1"/>'
                '<store name="a" index="i" value="i"/></while>') + tail),
            "signed test": program(
                '<array name="a" type="i64" length="30"/>'
                '<input name="n" type="i64"/>'
                '<let name="i" type="i64" value="0"/>'
                '<while test="i &lt; n"><store name="a" index="i" value="i"/>'
                '<set name="i" value="i + 1"/></while>' + tail),
            "reversed comparison": program(head + (
                '<while test="n &gt;= i"><store name="a" index="i" value="i"/>'
                '<set name="i" value="i + 1"/></while>') + tail),
            "declaration in body": program(head + (
                '<while test="i &lt; n"><let name="x" value="i + 1"/>'
                '<store name="a" index="i" value="x"/><set name="i" value="i + 1"/></while>') + tail),
            "nested loop in body": program(head + (
                '<while test="i &lt; n"><let name="j" value="0"/>'
                '<while test="j &lt; 2"><set name="j" value="j + 1"/></while>'
                '<store name="a" index="i" value="i"/><set name="i" value="i + 1"/></while>') + tail),
            "compound index": program(
                '<array name="a" type="u64" length="30"/>'
                '<input name="n" type="u64"/>'
                '<let name="i" type="u64" value="0"/>'
                '<while test="i &lt; n"><store name="a" index="i + 1" value="i"/>'
                '<set name="i" value="i + 1"/></while>' + tail),
        }
        for label, source in cases.items():
            result, unguarded = rewritten(source)
            self.assertEqual(versioned_ifs(result), [], label)
            self.assertEqual(unguarded, frozenset(), label)

    def test_threshold_beyond_the_proven_limit_is_skipped(self):
        v = VarIR(U64, POS, Binding(1, "i", U64, 1, "local", POS))
        bound = VarIR(U64, POS, Binding(2, "n", U64, 1, "local", POS))
        test = CompareIR(Type.BOOL, POS, CompareOp.LE, v, bound, U64)
        step = SetIR(POS, (1,), 1, Binding(1, "i", U64, 1, "local", POS),
                     BinaryIR(U64, POS, BinaryOp.ADD, v, LiteralIR(U64, POS, 1)))

        def candidate_for(length: int):
            array = Binding(3, "a", ArrayType(U64, length), 1, "array", POS)
            store = StoreIR(POS, (1,), 1, array, v, LiteralIR(U64, POS, 1),
                            BoundsRule.RUNTIME_CHECKED, FaultRule.ARRAY_BOUNDS)
            return _versioned_loop_candidate(WhileIR(POS, (1,), 1, None, test,
                                                     (store, step)))

        # threshold = length must stay inside the fact domain
        self.assertIsNone(candidate_for(_PROVEN_LIMIT))
        candidate = candidate_for(_PROVEN_LIMIT - 1)
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate[0].test.right.value, _PROVEN_LIMIT - 1)

    def test_ring3_and_kernel_never_run_the_versioning_pass(self):
        non_linux_body = (
            '<array name="a" type="u64" length="8"/>'
            '<let name="limit" value="1000"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt;= limit" max="64">'
            '<store name="a" index="i / 64" value="i"/>'
            '<set name="i" value="i + 64"/></while><print value="a[0]"/><halt/>')
        with mock.patch.object(native_x86, "_version_bounded_loops",
                               side_effect=AssertionError("versioned non-Linux")):
            compile_user_source(program(non_linux_body))
            compile_kernel_source(f"<kernel><onboot>{non_linux_body}</onboot></kernel>")
        calls = []
        original = native_x86._version_bounded_loops

        def spy(statements):
            calls.append(1)
            return original(statements)

        with mock.patch.object(native_x86, "_version_bounded_loops", spy):
            compile_source(bitmap_loop(length=8))
        self.assertGreaterEqual(len(calls), 1)


class FollowUpFilterTests(unittest.TestCase):
    """N2.79 follow-up: no call duplication and no dead-access versioning."""

    def test_call_in_leaf_expressions_is_not_versioned(self):
        cases = {
            "set value": (
                '<set name="s" value="twice(i)"/>'
                '<store name="a" index="i" value="s"/>', 1),
            "store value": (
                '<store name="a" index="i" value="twice(i)"/>', 1),
            "store index": (
                '<store name="a" index="i" value="i"/>'
                '<store name="a" index="twice(0)" value="i"/>', 2),
            "if test": (
                '<if test="twice(i) &gt; 0">'
                '<store name="a" index="i" value="i"/></if>', 1),
        }
        for label, (body, guarded) in cases.items():
            with self.subTest(label):
                result, unguarded = rewritten(guarded_loop(body))
                self.assertEqual(versioned_ifs(result), [], label)
                self.assertEqual(call_count(result), 1, label)
                self.assertEqual(unguarded, frozenset(), label)
                self.assertEqual(len(guarded_nodes(result)), guarded, label)
        # control: the same loop without a call is versioned
        result, unguarded = rewritten(guarded_loop(
            '<set name="s" value="i + 1"/>'
            '<store name="a" index="i" value="s"/>'))
        self.assertEqual(len(versioned_ifs(result)), 1)
        self.assertEqual(call_count(result), 0)
        self.assertEqual(len(unguarded), 1)

    def test_unreachable_access_after_control_transfer_is_not_versioned(self):
        access = '<store name="a" index="i" value="i"/>'
        cases = {
            "break": '<break/>' + access,
            "continue": '<continue/>' + access,
            "break in if branch": '<if test="i &gt; 0"><break/>' + access + '</if>',
            "continue in if branch": '<if test="i &gt; 0"><continue/>' + access + '</if>',
        }
        for label, body in cases.items():
            with self.subTest(label):
                result, unguarded = rewritten(guarded_loop(body))
                self.assertEqual(versioned_ifs(result), [], label)
                self.assertEqual(unguarded, frozenset(), label)
        # control: the access alone (no preceding jump) is versioned
        result, unguarded = rewritten(guarded_loop(access))
        self.assertEqual(len(versioned_ifs(result)), 1)
        self.assertEqual(len(unguarded), 1)

    def test_reachable_access_around_a_jump_still_versions(self):
        access = '<store name="a" index="i" value="i"/>'
        cases = {
            "access before unconditional break": access + '<break/>',
            "conditional break before access": '<if test="i &gt; 2"><break/></if>' + access,
        }
        for label, body in cases.items():
            with self.subTest(label):
                result, unguarded = rewritten(guarded_loop(body))
                guards = versioned_ifs(result)
                self.assertEqual(len(guards), 1, label)
                self.assertTrue(guarded_nodes(guards[0].body), label)
                self.assertGreaterEqual(len(unguarded), 1, label)


class SieveTransformationTests(unittest.TestCase):
    def test_sieve_versions_both_inner_loops(self):
        source = (ROOT / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        result, unguarded = rewritten(source)
        guards = versioned_ifs(result)
        self.assertEqual(len(guards), 2)
        self.assertEqual([guard.test.right.value for guard in guards],
                         [64 * 1562501, 64 * 1562501])
        # fast marking store+load and fast counting load are proven
        self.assertEqual(len(unguarded), 3)
        for guard in guards:
            fast = guarded_nodes(guard.body)
            slow = guarded_nodes(guard.alternative)
            self.assertTrue(fast)
            self.assertEqual(len(fast), len(slow))
            for node in fast:
                self.assertIn(id(node), unguarded)
            for node in slow:
                self.assertNotIn(id(node), unguarded)

    def test_sieve_small_inputs_match_c(self):
        source = (ROOT / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        check_parity(self, source, b"1000\n", (0, b"168\n76127\n", b""))
        check_parity(self, source, b"10000\n", (0, b"1229\n5736396\n", b""))


class ParityAndFaultTests(unittest.TestCase):
    """The fast loop is exact and the slow loop still faults at the boundary."""

    def test_inclusive_loop_boundary_and_fault(self):
        source = program(
            '<array name="a" type="u64" length="8"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="i &lt;= n"><store name="a" index="i" value="i + 1"/>'
            '<set name="s" value="s + a[i]"/><set name="i" value="i + 1"/></while>'
            '<print value="s"/>')
        # fast path: n <= 7 is inside the guard n < 8
        check_parity(self, source, b"0\n", (0, b"1\n", b""))
        check_parity(self, source, b"7\n", (0, b"36\n", b""))
        # n = 8 takes the slow path; i = 8 is the first out-of-range index
        check_parity(self, source, b"8\n", (BOUNDS_STATUS, b"", BOUNDS_MARKER))

    def test_exclusive_loop_boundary_uses_length_plus_one(self):
        source = program(
            '<array name="a" type="u64" length="4"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n"><store name="a" index="i" value="i * 3"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><print value="a[3]"/>')
        check_parity(self, source, b"4\n", (0, b"0\n9\n", b""))
        # n = 4 is the largest fast-path input (guard n < 5); n = 5 faults at i = 4
        check_parity(self, source, b"5\n", (BOUNDS_STATUS, b"", BOUNDS_MARKER))

    def test_bitmap_division_index_boundary(self):
        source = bitmap_loop(length=2)
        # bits at 0,16,32,48 of each word: 0x0001000100010001
        word = b"281479271743489\n281479271743489\n"
        # n = 127: guard 127 < 128 holds; the last m is 112 (bits stay in range)
        check_parity(self, source, b"127\n", (0, word, b""))
        # n = 128: guard fails, slow loop reaches m = 128 -> word 2 is out of range
        check_parity(self, source, b"128\n", (BOUNDS_STATUS, b"", BOUNDS_MARKER))

    def test_shift_index_matches_c_across_the_boundary(self):
        source = program(
            '<array name="a" type="u64" length="4"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="i &lt;= n"><store name="a" index="i &gt;&gt; 3" value="i"/>'
            '<set name="s" value="s + a[i &gt;&gt; 3]"/><set name="i" value="i + 1"/></while>'
            '<print value="s"/>')
        for n in (0, 1, 7, 8, 31):
            check_parity(self, source, f"{n}\n".encode())
        # 32 >> 3 = 4 is out of range; the guard is n < 32, so n = 32 faults
        check_parity(self, source, b"32\n", (BOUNDS_STATUS, b"", BOUNDS_MARKER))

    def test_u32_loop_matches_c(self):
        source = program(
            '<array name="a" type="u32" length="10"/>'
            '<input name="n" type="u32"/>'
            '<let name="i" type="u32" value="0"/>'
            '<while test="i &lt; n"><store name="a" index="i" value="i + 5"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><print value="a[9]"/>')
        check_parity(self, source, b"10\n", (0, b"5\n14\n", b""))
        check_parity(self, source, b"11\n", (BOUNDS_STATUS, b"", BOUNDS_MARKER))


if __name__ == "__main__":
    unittest.main()
