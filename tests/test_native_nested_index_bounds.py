"""Nested array-load indexes keep their own bounds check (``a[b[i]]``).

``_index_range`` answered an ``ArrayLoadIR`` with the array's stored-value hull
from ``facts`` without asking whether the load's own index was inside the
array. A zero-filled (or constant-filled) array therefore gave a single-value
interval, and ``_proven_array_bounds`` folded the whole index expression to a
literal: ``a[b[i]]`` and ``<store name="a" index="b[i]" .../>`` with
``b`` length 20 and ``i < 60`` lost the ``b[i]`` load and its bounds check, so
``--native`` ran all 60 iterations silently while the generated C oracle
raised ``HTMLK_ARRAY_BOUNDS`` (exit 66) at i = 20. The same fold hid a faulting
left operand under ``% 1``, ``& 0`` and ``>> 64`` (shapes whose interval did not
inspect that operand at all).

The analysis now answers an array load only when the load is proven inside its
array, and the dividend / mask / shift operand has to be fault-free; a
non-None interval therefore certifies a fault-free evaluation, which is what
lets the proven in-bounds fold stay. These tests pin the analysis contract
(``_index_range``, guard counts, rewritten access nodes) and the observable
C <-> ``--native`` parity: fault marker and exit status at the first
out-of-range index, the quiet run when every index fits, and value parity for
the proven-fold path.
"""
from __future__ import annotations

from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import (  # noqa: E402
    ArrayLoadIR, ArrayType, BinaryIR, BinaryOp, Binding, BoundsRule, FaultRule,
    IfIR, LiteralIR, Pos, RepeatIR, StoreIR, Type, VarIR, WhileIR, lower,
)
from compiler.native_x86 import (  # noqa: E402
    _CodeGen, _index_range, _proven_array_bounds, compile_kernel_source,
    compile_source, compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
BOUNDS_STATUS = 66
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"


def program(body: str) -> str:
    return f"<program><main>{body}</main></program>"


def nested_loop(index: str, *, store: bool = False) -> str:
    """``while i < n`` over static ``a`` (128 words) and ``b`` (20 words)."""
    statement = (f'<store name="a" index="{index}" value="i"/>' if store
                 else f'<print value="a[{index}]"/>')
    tail = '<print value="a[0]"/>' if store else ""
    return program(
        '<array name="a" type="u64" length="128"/>'
        '<array name="b" type="u64" length="20"/>'
        '<input name="n" type="u64"/>'
        '<let name="i" type="u64" value="0"/>'
        f'<while test="i &lt; n">{statement}'
        '<set name="i" value="i + 1"/></while>'
        f'{tail}')


def guards(source: str) -> int:
    """How many runtime bounds checks one build of ``source`` emits."""
    count = 0
    original = _CodeGen._guard_index

    def counting(self, length, *, reg=0):
        nonlocal count
        count += 1
        return original(self, length, reg=reg)

    with patch.object(_CodeGen, "_guard_index", counting):
        compile_source(source)
    return count


def proven(source: str):
    # The proof-contract checks below read the unversioned rewrite: N2.79's
    # loop versioning (covered in its own test module) can soundly drop the
    # inner check in a guard-proven fast copy of an input-bounded loop.
    with patch("compiler.native_x86._version_bounded_loops",
               side_effect=lambda statements: (statements, frozenset())):
        return _proven_array_bounds(lower(source, target="linux").entry)


def accesses(statements):
    """Every array access node in a statement tree, depth first."""
    found = []

    def walk_expr(expr):
        if isinstance(expr, ArrayLoadIR):
            found.append(expr)
        for child in expr.children():
            walk_expr(child)

    def walk(nodes):
        for node in nodes:
            if isinstance(node, StoreIR):
                found.append(node)
                walk_expr(node.index)
                walk_expr(node.value)
            elif isinstance(node, IfIR):
                walk_expr(node.test)
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                test = getattr(node, "test", None)
                if test is not None:
                    walk_expr(test)
                walk(node.body)
            else:
                for name in ("value", "index"):
                    expr = getattr(node, name, None)
                    if hasattr(expr, "children"):
                        walk_expr(expr)

    walk(statements)
    return found


POS = Pos(1, 1)
U64 = Type.U64


def var(binding_id: int, name: str = "i") -> VarIR:
    return VarIR(U64, POS, Binding(binding_id, name, U64, 1, "local", POS))


def load(array_id: int, length: int | None, index) -> ArrayLoadIR:
    binding = Binding(array_id, "arr", ArrayType(U64, length), 1, "array", POS)
    return ArrayLoadIR(U64, POS, binding, index,
                       BoundsRule.RUNTIME_CHECKED, FaultRule.ARRAY_BOUNDS)


class IndexRangeTests(unittest.TestCase):
    """``_index_range`` answers a load only when the load cannot fault."""

    def test_load_value_hull_answers_only_inside_the_array(self):
        i = var(1)
        b = load(2, 20, i)
        hull = {2: (0, 0)}
        self.assertEqual(_index_range(b, {**hull, 1: (0, 19)}), (0, 0))
        self.assertEqual(_index_range(b, {2: (3, 7), 1: (0, 19)}), (3, 7))
        # one past the end, all past the end, a range that straddles it
        for span in ((0, 20), (20, 20), (5, 40), (19, 20)):
            self.assertIsNone(_index_range(b, {**hull, 1: span}), span)
        # an index with no known interval may be out of range
        self.assertIsNone(_index_range(b, dict(hull)))
        # an array with no stored-value fact, or a by-reference view (no length)
        self.assertIsNone(_index_range(b, {1: (0, 19)}))
        self.assertIsNone(_index_range(load(2, None, i), {**hull, 1: (0, 19)}))
        # a nested load needs both levels proven before it answers
        outer = load(3, 128, b)
        self.assertEqual(_index_range(outer, {2: (0, 0), 3: (0, 0), 1: (0, 19)}), (0, 0))
        self.assertIsNone(_index_range(outer, {2: (0, 0), 3: (0, 0), 1: (0, 59)}))
        # a hull wider than the outer array still answers the outer index
        # range; it is the caller's bounds test that keeps the outer guard
        self.assertEqual(_index_range(outer, {2: (0, 19), 3: (0, 4), 1: (0, 19)}),
                         (0, 4))

    def test_mod_and_mask_require_a_fault_free_left_operand(self):
        i = var(1)
        n = var(9, "n")                       # no interval, but fault-free
        for op, literal, answer in ((BinaryOp.MOD, 4, (0, 3)),
                                    (BinaryOp.AND, 7, (0, 7))):
            shape = lambda left: BinaryIR(U64, POS, op, left,
                                          LiteralIR(U64, POS, literal))
            b = load(2, 20, i)
            self.assertEqual(_index_range(shape(n), {}), answer)
            self.assertEqual(_index_range(shape(b), {2: (0, 0), 1: (0, 19)}), answer)
            self.assertIsNone(_index_range(shape(b), {2: (0, 0), 1: (0, 59)}))
            self.assertIsNone(_index_range(shape(b), {2: (0, 0)}))
        # the shapes that pin the result to one value hidden behind the fold
        for op, literal in ((BinaryOp.MOD, 1), (BinaryOp.AND, 0), (BinaryOp.SHR, 64)):
            shape = lambda left: BinaryIR(U64, POS, op, left,
                                          LiteralIR(U64, POS, literal))
            b = load(2, 20, i)
            self.assertEqual(_index_range(shape(b), {2: (0, 0), 1: (0, 19)}), (0, 0))
            self.assertIsNone(_index_range(shape(b), {2: (0, 0), 1: (0, 59)}))
            self.assertEqual(_index_range(shape(n), {}), (0, 0))

    def test_unsigned_shift_drops_the_top_bits_of_any_total_operand(self):
        n = var(9, "n")
        shift = BinaryIR(U64, POS, BinaryOp.SHR, n, LiteralIR(U64, POS, 60))
        self.assertEqual(_index_range(shift, {}), (0, 15))
        b = load(2, 20, var(1))
        self.assertIsNone(_index_range(
            BinaryIR(U64, POS, BinaryOp.SHR, b, LiteralIR(U64, POS, 60)),
            {2: (0, 0), 1: (0, 59)}))
        self.assertEqual(_index_range(
            BinaryIR(U64, POS, BinaryOp.SHR, b, LiteralIR(U64, POS, 60)),
            {2: (0, 0), 1: (0, 19)}), (0, 0))
        # an in-range load with a wider hull still answers from the hull
        self.assertEqual(_index_range(
            BinaryIR(U64, POS, BinaryOp.SHR, load(2, 20, var(1)), LiteralIR(U64, POS, 1)),
            {2: (5, 9), 1: (0, 19)}), (2, 4))

    def test_a_divide_or_remainder_still_needs_a_nonzero_known_divisor(self):
        ranged = {1: (0, 100)}
        i = var(1)
        self.assertEqual(_index_range(
            BinaryIR(U64, POS, BinaryOp.DIV, i, LiteralIR(U64, POS, 4)), ranged), (0, 25))
        self.assertEqual(_index_range(
            BinaryIR(U64, POS, BinaryOp.MOD, i, LiteralIR(U64, POS, 4)), ranged), (0, 3))
        # a dividend without an interval is not answered by division
        self.assertIsNone(_index_range(
            BinaryIR(U64, POS, BinaryOp.DIV, var(9, "n"), LiteralIR(U64, POS, 4)), {}))
        # a remainder is below its divisor whatever the dividend held, but a
        # zero divisor or one the analysis cannot place at a nonzero value is
        # never assumed safe
        self.assertEqual(_index_range(
            BinaryIR(U64, POS, BinaryOp.MOD, var(9, "n"), LiteralIR(U64, POS, 4)), {}),
            (0, 3))
        for op in (BinaryOp.DIV, BinaryOp.MOD):
            self.assertIsNone(_index_range(
                BinaryIR(U64, POS, op, i, LiteralIR(U64, POS, 0)), ranged))
            self.assertIsNone(_index_range(
                BinaryIR(U64, POS, op, i, var(5, "d")), ranged))
            self.assertIsNone(_index_range(
                BinaryIR(U64, POS, op, i, var(5, "d")), {**ranged, 5: (0, 4)}))
        # a divisor the facts pin to one nonzero value is a constant divide
        self.assertEqual(_index_range(
            BinaryIR(U64, POS, BinaryOp.DIV, i, var(5, "d")), {**ranged, 5: (4, 4)}),
            (0, 25))


class ProofTests(unittest.TestCase):
    def test_unproven_nested_index_keeps_both_checks(self):
        for source in (nested_loop("b[i]"), nested_loop("b[i]", store=True),
                       nested_loop("(b[i] + 1) * 2")):
            self.assertEqual(guards(source), 2, source)
            _, unguarded = proven(source)
            self.assertEqual(len(unguarded), 0, source)
        for shape in ("b[i] % 1", "b[i] &amp; 0", "b[i] &gt;&gt; 64",
                      "b[i] &gt;&gt; 60"):
            self.assertEqual(guards(nested_loop(shape)), 2, shape)
        rewritten, unguarded = proven(nested_loop("b[i]"))
        self.assertEqual(len(unguarded), 0)
        outer = [node for node in accesses(rewritten) if node.array.name == "a"]
        self.assertEqual(len(outer), 1)
        self.assertIsInstance(outer[0].index, ArrayLoadIR)
        self.assertIs(outer[0].bounds, BoundsRule.RUNTIME_CHECKED)

    def test_a_variable_bound_to_the_load_value_keeps_its_check(self):
        head = ('<array name="a" type="u64" length="128"/>'
                '<array name="b" type="u64" length="20"/>'
                '<input name="n" type="u64"/><let name="i" type="u64" value="0"/>')
        for bound in ('<let name="x" value="b[i]"/>',
                      '<let name="x" value="b[i] + 1"/>'):
            source = program(
                head + '<while test="i &lt; n">' + bound +
                '<print value="a[x]"/><set name="i" value="i + 1"/></while>')
            self.assertEqual(guards(source), 2, bound)
        set_form = program(
            head + '<let name="k" type="u64" value="0"/>'
            '<while test="i &lt; n"><set name="k" value="b[i]"/>'
            '<store name="a" index="k" value="i"/><set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/>')
        self.assertEqual(guards(set_form), 2)

    def test_proven_in_bounds_load_still_folds_to_a_static_index(self):
        source = program(
            '<array name="a" type="u64" length="128"/>'
            '<array name="b" type="u64" length="20"/>'
            '<for name="i" from="0" to="19"><print value="a[b[i]]"/></for>')
        self.assertEqual(guards(source), 0)
        rewritten, _ = proven(source)
        loads = [node for node in accesses(rewritten) if isinstance(node, ArrayLoadIR)]
        self.assertEqual(len(loads), 1)
        self.assertEqual(loads[0].array.name, "a")
        self.assertIsInstance(loads[0].index, LiteralIR)
        self.assertEqual(loads[0].index.value, 0)
        self.assertIs(loads[0].bounds, BoundsRule.STATIC_IN_RANGE)
        # one past the end is enough to keep both checks
        past = source.replace('to="19"', 'to="20"')
        self.assertEqual(guards(past), 2)

    def test_proven_load_with_a_wider_hull_drops_only_the_outer_check(self):
        source = program(
            '<array name="q" type="u64" length="4"/>'
            '<array name="a" type="u64" length="4"/>'
            '<for name="i" from="0" to="3"><store name="q" index="i" value="i"/></for>'
            '<print value="a[q[0]]"/>')
        self.assertEqual(guards(source), 0)
        rewritten, unguarded = proven(source)
        self.assertEqual(len(unguarded), 2)
        loads = [node for node in accesses(rewritten) if isinstance(node, ArrayLoadIR)]
        self.assertEqual([node.array.name for node in loads], ["a", "q"])
        self.assertIs(loads[0].bounds, BoundsRule.RUNTIME_CHECKED)
        self.assertIn(id(loads[0]), unguarded)

    def test_plain_masks_and_shifts_still_lose_their_check(self):
        source = program(
            '<array name="a" type="u64" length="8"/><input name="n" type="u64"/>'
            '<print value="a[n % 8]"/><print value="a[n &amp; 7]"/>'
            '<print value="a[n &gt;&gt; 61]"/>')
        self.assertEqual(guards(source), 0)

    def test_ring3_and_kernel_images_ignore_the_pass(self):
        user = ('<program><main><array name="a" type="u64" length="64"/>'
                '<array name="b" type="u64" length="20"/>'
                '<for name="i" from="0" to="19"><print value="a[b[i]]"/></for>'
                '<print value="a[0]"/><halt/></main></program>')
        kernel = ('<kernel arch="x86_64"><onboot><array name="a" type="u64" length="64"/>'
                  '<array name="b" type="u64" length="20"/>'
                  '<for name="i" from="0" to="19"><print value="a[b[i]]"/></for>'
                  '<print value="a[0]"/><halt/></onboot></kernel>')
        with patch("compiler.native_x86._proven_array_bounds",
                   side_effect=lambda nodes, shifts=None, exact_u32=None,
                   proven_loop_counters=None: (nodes, frozenset())):
            plain_user = compile_user_source(user).image
            plain_kernel = compile_kernel_source(kernel).obj
        self.assertEqual(compile_user_source(user).image, plain_user)
        self.assertEqual(compile_kernel_source(kernel).obj, plain_kernel)


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class ParityTests(unittest.TestCase):
    def run_both(self, source: str, stdin: bytes):
        with tempfile.TemporaryDirectory(prefix="htmlk-nested-index-") as directory:
            work = Path(directory)
            native = work / "native"
            compile_source(source).write(native)
            got = subprocess.run([str(native)], input=stdin, capture_output=True,
                                 timeout=30)
            if GCC:
                c_path = work / "oracle.c"
                c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
                oracle = work / "oracle"
                built = subprocess.run(
                    ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                     str(c_path), "-o", str(oracle)],
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(built.returncode, 0, built.stderr)
                want = subprocess.run([str(oracle)], input=stdin, capture_output=True,
                                      timeout=30)
                self.assertEqual((got.returncode, got.stdout, got.stderr),
                                 (want.returncode, want.stdout, want.stderr), source)
            return got

    def test_print_a_of_b_faults_at_b_length(self):
        for stdin in (b"60\n", b"21\n"):
            got = self.run_both(nested_loop("b[i]"), stdin)
            self.assertEqual(got.returncode, BOUNDS_STATUS)
            self.assertEqual(got.stderr, BOUNDS_MARKER)
            self.assertEqual(got.stdout, b"0\n" * 20)   # i = 0..19 printed first
        got = self.run_both(nested_loop("b[i]", store=True), b"60\n")
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (BOUNDS_STATUS, b"", BOUNDS_MARKER))

    def test_every_index_within_b_length_runs_clean(self):
        got = self.run_both(nested_loop("b[i]"), b"20\n")
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (0, b"0\n" * 20, b""))
        got = self.run_both(nested_loop("b[i]", store=True), b"20\n")
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (0, b"19\n", b""))

    def test_composite_shapes_keep_the_load_check(self):
        for shape in ("(b[i] + 1) * 2", "b[i] % 1", "b[i] &amp; 0",
                      "b[i] &gt;&gt; 64", "b[i] &gt;&gt; 60"):
            got = self.run_both(nested_loop(shape), b"60\n")
            self.assertEqual((got.returncode, got.stderr),
                             (BOUNDS_STATUS, BOUNDS_MARKER), shape)
            self.assertEqual(got.stdout, b"0\n" * 20, shape)

    def test_binding_the_load_to_a_variable_keeps_the_fault(self):
        body = ('<array name="a" type="u64" length="128"/>'
                '<array name="b" type="u64" length="20"/>'
                '<input name="n" type="u64"/><let name="i" type="u64" value="0"/>'
                '<while test="i &lt; n"><let name="x" value="b[i] + 1"/>'
                '<print value="a[x]"/><set name="i" value="i + 1"/></while>')
        got = self.run_both(program(body), b"60\n")
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (BOUNDS_STATUS, b"0\n" * 20, BOUNDS_MARKER))
        got = self.run_both(program(body), b"20\n")
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (0, b"0\n" * 20, b""))

    def test_proven_fold_reads_the_same_values_as_the_oracle(self):
        setup = ('<array name="a" type="u64" length="128"/>'
                 '<array name="b" type="u64" length="20"/>'
                 '<for name="k" from="0" to="127">'
                 '<store name="a" index="k" value="k * 10"/></for>'
                 '<for name="k" from="0" to="19">'
                 '<store name="b" index="k" value="19 - k"/></for>')
        expected = b"".join(f"{190 - 10 * i}\n".encode() for i in range(20))
        source = program(
            setup + '<for name="i" from="0" to="19"><print value="a[b[i]]"/></for>')
        self.assertEqual(guards(source), 0)
        got = self.run_both(source, b"")
        self.assertEqual((got.returncode, got.stderr), (0, b""))
        self.assertEqual(got.stdout, expected)
        # the same program driven past b's length faults at i = 20
        driven = program(
            setup + '<input name="n" type="u64"/><let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n"><print value="a[b[i]]"/>'
            '<set name="i" value="i + 1"/></while>')
        got = self.run_both(driven, b"60\n")
        self.assertEqual((got.returncode, got.stderr), (BOUNDS_STATUS, BOUNDS_MARKER))
        self.assertEqual(got.stdout, expected)

    def test_the_pass_is_what_removed_the_fault(self):
        source = nested_loop("b[i]")
        with tempfile.TemporaryDirectory(prefix="htmlk-nested-index-") as directory:
            exe = Path(directory) / "safe"
            with patch("compiler.native_x86._proven_array_bounds",
                       side_effect=lambda nodes, shifts=None, exact_u32=None,
                       proven_loop_counters=None: (nodes, frozenset())):
                compile_source(source).write(exe)
            got = subprocess.run([str(exe)], input=b"60\n", capture_output=True,
                                 timeout=30)
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (BOUNDS_STATUS, b"0\n" * 20, BOUNDS_MARKER))


if __name__ == "__main__":
    unittest.main()
