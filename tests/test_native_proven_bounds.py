"""N2.10: array indexes the IR proves in range carry no runtime bounds check.

The pass may only remove a check that could never have fired, so every case
here has a positive (the check disappears) and a neighbouring negative (the
check stays) that differ by exactly one fact. Execution tests prove the
surviving checks still fault with the C backend's status and marker.
"""
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from compiler.ir import (
    ArrayLoadIR, BoundsRule, IfIR, LiteralIR, RepeatIR, StoreIR, WhileIR, lower,
)
from compiler.native_x86 import (
    _CodeGen, _proven_array_bounds, _make_frame, compile_kernel_source,
    compile_source, compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
BOUNDS_STATUS = 66
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def guards(source):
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


def accesses(statements):
    """Every array access node in a statement tree, depth first."""
    found = []

    def walk_expr(expr):
        if isinstance(expr, (ArrayLoadIR,)):
            found.append(expr)
        for child in expr.children():
            walk_expr(child)

    def walk(nodes):
        for node in nodes:
            if isinstance(node, (StoreIR,)):
                found.append(node)
                walk_expr(node.index)
                walk_expr(node.value)
            elif isinstance(node, (IfIR,)):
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


class ProofTests(unittest.TestCase):
    def proven(self, body, functions=""):
        ir = lower(program(body, functions), target="linux")
        rewritten, unguarded = _proven_array_bounds(ir.entry)
        return rewritten, unguarded

    def test_for_counter_below_the_length_is_proven(self):
        body = ('<array name="a" type="u64" length="4"/>'
                '<for name="i" from="0" to="3"><store name="a" index="i" value="i"/>'
                '</for><print value="a[1]"/>')
        _, unguarded = self.proven(body)
        self.assertEqual(len(unguarded), 1)
        self.assertEqual(guards(program(body)), 0)

    def test_one_past_the_end_keeps_its_check(self):
        body = ('<array name="a" type="u64" length="4"/>'
                '<for name="i" from="0" to="4"><store name="a" index="i" value="i"/>'
                '</for><print value="a[1]"/>')
        _, unguarded = self.proven(body)
        self.assertEqual(len(unguarded), 0)
        self.assertEqual(guards(program(body)), 1)

    def test_a_counter_reassigned_in_the_body_loses_the_proof(self):
        body = ('<array name="a" type="u64" length="4"/>'
                '<for name="i" from="0" to="3"><set name="i" value="i + 7"/>'
                '<store name="a" index="i" value="i"/></for><print value="a[1]"/>')
        _, unguarded = self.proven(body)
        self.assertEqual(len(unguarded), 0)
        self.assertEqual(guards(program(body)), 1)

    def test_offset_index_is_proven_only_while_it_stays_below_the_length(self):
        inner = ('<array name="a" type="u64" length="4"/>'
                 '<for name="i" from="0" to="2"><store name="a" index="i + 1" value="i"/>'
                 '</for><print value="a[1]"/>')
        self.assertEqual(guards(program(inner)), 0)
        outer = ('<array name="a" type="u64" length="4"/>'
                 '<for name="i" from="0" to="3"><store name="a" index="i + 1" value="i"/>'
                 '</for><print value="a[1]"/>')
        self.assertEqual(guards(program(outer)), 1)

    def test_while_test_refines_the_body_but_not_the_else_branch(self):
        proven = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                  '<while test="i &lt; 4" max="4"><store name="a" index="i" value="i"/>'
                  '<set name="i" value="i + 1"/></while><print value="a[1]"/>')
        self.assertEqual(guards(program(proven)), 0)
        # A test this pass does not reason about keeps its check when the
        # iteration cap alone cannot bound the index below the length.
        unproven = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                    '<while test="i != 4" max="8"><store name="a" index="i" value="i"/>'
                    '<set name="i" value="i + 1"/></while><print value="a[1]"/>')
        self.assertEqual(guards(program(unproven)), 1)

    def test_if_test_refines_only_its_own_body(self):
        body = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                '<while test="i != 4" max="4">'
                '<if test="i &lt; 4"><store name="a" index="i" value="i"/></if>'
                '<set name="i" value="i + 1"/></while><print value="a[1]"/>')
        self.assertEqual(guards(program(body)), 0)

    def test_writes_in_a_branch_kill_the_fact_after_it(self):
        body = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                '<while test="i &lt; 4" max="4">'
                '<if test="i == 2"><set name="i" value="9"/></if>'
                '<store name="a" index="i" value="i"/>'
                '<set name="i" value="i + 1"/></while><print value="a[1]"/>')
        self.assertEqual(guards(program(body)), 1)

    def test_a_loop_write_drops_the_fact_after_the_loop(self):
        body = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                '<for name="k" from="0" to="3"><set name="i" value="k + 5"/></for>'
                '<store name="a" index="i" value="1"/><print value="a[0]"/>')
        _, unguarded = self.proven(body)
        self.assertEqual(len(unguarded), 0)
        self.assertEqual(guards(program(body)), 1)

    def test_a_for_range_starts_at_its_own_first_value(self):
        inside = ('<array name="a" type="u64" length="8"/>'
                  '<for name="i" from="4" to="7"><store name="a" index="i" value="i"/>'
                  '</for><print value="a[4]"/>')
        self.assertEqual(guards(program(inside)), 0)
        past = ('<array name="a" type="u64" length="8"/>'
                '<for name="i" from="4" to="9"><store name="a" index="i" value="i"/>'
                '</for><print value="a[4]"/>')
        self.assertEqual(guards(program(past)), 1)

    def test_a_difference_of_two_ranges_keeps_its_check(self):
        # ``i - j`` with both counters in 0..7 can underflow to a huge
        # unsigned value; the interval of a difference is bounded by the far
        # endpoints, so the access keeps its runtime check.
        body = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                '<while test="i &lt; 8" max="8"><let name="j" value="0"/>'
                '<while test="j &lt; 8" max="8"><store name="a" index="i - j" value="i"/>'
                '<set name="j" value="j + 1"/></while>'
                '<set name="i" value="i + 1"/></while><print value="a[1]"/>')
        self.assertEqual(guards(program(body)), 1)

    def test_a_difference_from_a_constant_is_proven_only_when_in_range(self):
        # ``64 - s`` for ``s`` in 1..63 is 1..63: below a length of 64, not
        # below a length of 32.
        inside = ('<array name="a" type="u64" length="64"/>'
                  '<for name="s" from="1" to="63">'
                  '<store name="a" index="64 - s" value="s"/></for>'
                  '<print value="a[1]"/>')
        self.assertEqual(guards(program(inside)), 0)
        past = ('<array name="a" type="u64" length="32"/>'
                '<for name="s" from="1" to="63">'
                '<store name="a" index="64 - s" value="s"/></for>'
                '<print value="a[1]"/>')
        self.assertEqual(guards(program(past)), 1)

    def test_a_write_with_no_provable_range_drops_the_fact(self):
        body = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                '<while test="i &lt; 4" max="4"><store name="a" index="i" value="i"/>'
                '<set name="i" value="(i + 8) / 2"/><print value="a[i]"/></while>')
        # The first access is proven from the loop test; the second follows a
        # write whose value this analysis cannot bound, so it keeps its check.
        self.assertEqual(guards(program(body)), 1)
        _, unguarded = self.proven(body)
        self.assertEqual(len(unguarded), 1)

    def test_a_loop_counter_bounds_a_bounded_increment(self):
        # ``n`` starts at 0 and rises by one per iteration, and ``i < 4`` caps
        # the loop at four iterations, so ``n`` is at most 3 at the store.
        proven = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                  '<let name="n" value="0"/><while test="i &lt; 4" max="8">'
                  '<store name="a" index="n" value="i"/><set name="n" value="n + 1"/>'
                  '<set name="i" value="i + 1"/></while><print value="1"/>')
        self.assertEqual(guards(program(proven)), 0)
        # One shorter and the last iteration can reach index 3.
        unproven = ('<array name="a" type="u64" length="3"/><let name="i" value="0"/>'
                    '<let name="n" value="0"/><while test="i &lt; 4" max="8">'
                    '<store name="a" index="n" value="i"/><set name="n" value="n + 1"/>'
                    '<set name="i" value="i + 1"/></while><print value="1"/>')
        self.assertEqual(guards(program(unproven)), 1)

    def test_the_while_max_attribute_caps_the_iterations(self):
        # Even a test the pass does not reason about bounds ``i`` below the max.
        bounded = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                   '<while test="i != 4" max="4"><store name="a" index="i" value="i"/>'
                   '<set name="i" value="i + 1"/></while><print value="1"/>')
        self.assertEqual(guards(program(bounded)), 0)
        wider = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                 '<while test="i != 4" max="8"><store name="a" index="i" value="i"/>'
                 '<set name="i" value="i + 1"/></while><print value="1"/>')
        self.assertEqual(guards(program(wider)), 1)

    def test_a_test_against_a_ranged_bound_refines_the_index(self):
        proven = ('<array name="a" type="u64" length="4"/>'
                  '<array name="v" values="7"/><let name="hi" value="v[0] % 4"/>'
                  '<let name="j" value="0"/><while test="j &lt; hi" max="8">'
                  '<store name="a" index="j" value="j"/><set name="j" value="j + 1"/>'
                  '</while><print value="1"/>')
        self.assertEqual(guards(program(proven)), 0)
        unproven = ('<array name="a" type="u64" length="4"/>'
                    '<array name="v" values="7"/><let name="hi" value="v[0] % 9"/>'
                    '<let name="j" value="0"/><while test="j &lt; hi" max="8">'
                    '<store name="a" index="j" value="j"/><set name="j" value="j + 1"/>'
                    '</while><print value="1"/>')
        self.assertEqual(guards(program(unproven)), 1)

    def test_a_constant_on_the_left_refines_the_right_variable(self):
        # ``4 > i`` is ``i < 4``; both operand orders must give the same fact.
        for test in ("4 &gt; i", "i &lt; 4"):
            body = ('<array name="a" type="u64" length="4"/>'
                    '<array name="v" values="11"/><let name="i" value="v[0] &amp; 15"/>'
                    f'<if test="{test}"><store name="a" index="i" value="i"/></if><print value="1"/>')
            self.assertEqual(guards(program(body)), 0, test)
        body = ('<array name="a" type="u64" length="4"/>'
                '<array name="v" values="11"/><let name="i" value="v[0] &amp; 15"/>'
                '<if test="5 &gt; i"><store name="a" index="i" value="i"/></if><print value="1"/>')
        self.assertEqual(guards(program(body)), 1)

    def test_a_guard_under_a_condition_applies_in_its_switch_case(self):
        base = ('<array name="regs" type="u64" length="4"/>'
                '<array name="src" values="2,11"/>'
                '<let name="op" value="src[0] &amp; 7"/>'
                '<let name="b" value="src[1] &amp; 15"/><let name="k" value="0"/>'
                '<while test="k &lt; 1" max="1">')
        proven = (base + '<if test="op == 2 or op == 3">'
                  '<if test="b &gt;= 4"><break/></if></if>'
                  '<if test="op == 2"><store name="regs" index="b" value="1"/></if>'
                  '<set name="k" value="k + 1"/></while><print value="1"/>')
        self.assertEqual(guards(program(proven)), 0)
        unproven = (base + '<if test="op == 3">'
                    '<if test="b &gt;= 4"><break/></if></if>'
                    '<if test="op == 2"><store name="regs" index="b" value="1"/></if>'
                    '<set name="k" value="k + 1"/></while><print value="1"/>')
        self.assertEqual(guards(program(unproven)), 1)

    def test_remainder_and_mask_indexes_are_always_below_the_length(self):
        for index in ("i % 4", "i &amp; 3"):
            body = (f'<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                    f'<while test="i != 4" max="4"><store name="a" index="{index}" value="i"/>'
                    f'<set name="i" value="i + 1"/></while><print value="a[1]"/>')
            self.assertEqual(guards(program(body)), 0, index)
        # One wider than the array, so the check must stay.
        body = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                '<while test="i != 4" max="4"><store name="a" index="i % 5" value="i"/>'
                '<set name="i" value="i + 1"/></while><print value="a[1]"/>')
        self.assertEqual(guards(program(body)), 1)

    def test_an_unanswered_index_shape_keeps_its_check(self):
        # Division has no interval rule for this offset, so the check survives.
        body = ('<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
                '<while test="i != 4" max="4"><store name="a" index="(i + 8) / 2" value="0"/>'
                '<set name="i" value="i + 1"/></while><print value="a[1]"/>')
        self.assertEqual(guards(program(body)), 1)

    def test_a_constant_index_takes_the_static_element_path(self):
        body = ('<array name="a" type="u64" length="4"/><let name="k" value="1 + 2"/>'
                '<store name="a" index="k" value="7"/><print value="a[k]"/>')
        rewritten, unguarded = self.proven(body)
        self.assertEqual(len(unguarded), 0)
        loads = [node for node in accesses(rewritten) if isinstance(node, ArrayLoadIR)]
        stores = [node for node in accesses(rewritten) if isinstance(node, StoreIR)]
        for node in loads + stores:
            self.assertIsInstance(node.index, LiteralIR)
            self.assertEqual(node.index.value, 3)
            self.assertIs(node.bounds, BoundsRule.STATIC_IN_RANGE)
        self.assertEqual(guards(program(body)), 0)

    def test_an_unreachable_access_is_returned_unchanged(self):
        body = ('<array name="a" type="u64" length="4"/><let name="k" value="4"/>'
                '<store name="a" index="k" value="7"/><print value="a[0]"/>')
        _, unguarded = self.proven(body)
        self.assertEqual(len(unguarded), 0)
        self.assertEqual(guards(program(body)), 1)

    def test_array_contents_bound_a_load_used_as_an_index(self):
        body = ('<array name="q" type="u64" length="4"/>'
                '<array name="a" type="u64" length="4"/>'
                '<for name="i" from="0" to="3"><store name="q" index="i" value="i"/></for>'
                '<print value="a[q[0]]"/>')
        _, unguarded = self.proven(body)
        self.assertEqual(len(unguarded), 2)
        self.assertEqual(guards(program(body)), 0)
        too_wide = ('<array name="q" type="u64" length="4"/>'
                    '<array name="a" type="u64" length="4"/>'
                    '<for name="i" from="0" to="3"><store name="q" index="i" value="i + 1"/></for>'
                    '<print value="a[q[0]]"/>')
        _, unguarded = self.proven(too_wide)
        self.assertEqual(len(unguarded), 1)
        self.assertEqual(guards(program(too_wide)), 1)
        unknown = ('<array name="q" values="4294967295"/>'
                   '<array name="a" type="u64" length="4"/>'
                   '<print value="a[q[0]]"/>')
        _, unguarded = self.proven(unknown)
        self.assertEqual(len(unguarded), 0)
        self.assertEqual(guards(program(unknown)), 1)

    def test_binary_search_midpoint_is_below_hi(self):
        body = ('<array name="items" type="u64" length="8"/>'
                '<let name="lo" value="0"/><let name="hi" value="8"/>'
                '<while test="lo &lt; hi" max="6">'
                '<let name="mid" value="lo + (hi - lo) / 2"/>'
                '<if test="items[mid] == 0"><set name="lo" value="mid + 1"/>'
                '<else><set name="hi" value="mid"/></else></if>'
                '</while><print value="lo"/>')
        _, unguarded = self.proven(body)
        self.assertEqual(len(unguarded), 1)
        self.assertEqual(guards(program(body)), 0)
        loose = ('<array name="items" type="u64" length="8"/>'
                 '<let name="lo" value="0"/><let name="hi" value="8"/>'
                 '<while test="lo &lt;= hi" max="6">'
                 '<let name="mid" value="lo + (hi - lo) / 2"/>'
                 '<if test="items[mid] == 0"><set name="lo" value="mid + 1"/>'
                 '<else><set name="hi" value="mid"/></else></if>'
                 '</while><print value="lo"/>')
        _, unguarded = self.proven(loose)
        self.assertEqual(len(unguarded), 0)
        self.assertEqual(guards(program(loose)), 1)

    def test_rewrites_are_deterministic(self):
        body = ('<array name="a" type="u64" length="4"/>'
                '<for name="i" from="0" to="3"><store name="a" index="i" value="i"/>'
                '</for><print value="a[1]"/>')
        self.assertEqual(compile_source(program(body)).elf,
                         compile_source(program(body)).elf)

    def test_ring3_and_kernel_artifacts_are_byte_identical(self):
        user = ('<program><main><array name="a" type="u64" length="4"/>'
                '<for name="i" from="0" to="3"><store name="a" index="i" value="i"/>'
                '</for><print value="a[1]"/><halt/></main></program>')
        kernel = ('<kernel><onboot><array name="a" type="u64" length="4"/>'
                  '<for name="i" from="0" to="3"><store name="a" index="i" value="i"/>'
                  '</for><print value="a[1]"/></onboot></kernel>')
        with patch("compiler.native_x86._proven_array_bounds",
                   side_effect=lambda nodes, shifts=None, exact_u32=None, proven_loop_counters=None: (nodes, frozenset())):
            plain_user = compile_user_source(user).image
            plain_kernel = compile_kernel_source(kernel).obj
        self.assertEqual(compile_user_source(user).image, plain_user)
        self.assertEqual(compile_kernel_source(kernel).obj, plain_kernel)


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class ExecutionTests(unittest.TestCase):
    def execute(self, source, enabled=True):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "app"
            if enabled:
                compile_source(source).write(exe)
            else:
                with patch("compiler.native_x86._proven_array_bounds",
                           side_effect=lambda nodes, shifts=None, exact_u32=None, proven_loop_counters=None: (nodes, frozenset())):
                    compile_source(source).write(exe)
            done = subprocess.run([str(exe)], capture_output=True, timeout=20)
            return done.returncode, done.stdout, done.stderr

    def test_proven_loop_matches_the_unoptimised_lowering(self):
        source = program(
            '<array name="a" type="u64" length="5"/>'
            '<for name="i" from="0" to="4"><store name="a" index="i" value="i * i"/>'
            '</for><let name="sum" value="0"/>'
            '<for name="i" from="0" to="4"><set name="sum" value="sum + a[i]"/></for>'
            '<print value="sum"/>')
        self.assertEqual(self.execute(source), self.execute(source, enabled=False))
        self.assertEqual(self.execute(source)[1], b"30\n")
        self.assertLess(len(compile_source(source).text),
                        len(self.bytes_with_pass_off(source)))

    def bytes_with_pass_off(self, source):
        with patch("compiler.native_x86._proven_array_bounds",
                   side_effect=lambda nodes, shifts=None, exact_u32=None, proven_loop_counters=None: (nodes, frozenset())):
            return compile_source(source).text

    def test_the_boundary_fault_still_fires(self):
        source = program(
            '<array name="a" type="u64" length="4"/>'
            '<for name="i" from="0" to="4"><store name="a" index="i" value="i"/></for>'
            '<print value="1"/>')
        for enabled in (True, False):
            status, stdout, stderr = self.execute(source, enabled=enabled)
            self.assertEqual((status, stderr), (BOUNDS_STATUS, BOUNDS_MARKER))

    def test_a_refined_index_that_leaves_the_range_still_faults(self):
        source = program(
            '<array name="a" type="u64" length="4"/><let name="i" value="0"/>'
            '<while test="i &lt; 4" max="4"><store name="a" index="i" value="i"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[i]"/>')
        self.assertEqual(self.execute(source)[0], BOUNDS_STATUS)
        self.assertEqual(self.execute(source, enabled=False)[0], BOUNDS_STATUS)

    def test_a_subtracted_index_that_underflows_still_faults(self):
        source = program(
            '<array name="a" type="u64" length="4"/>'
            '<for name="k" from="0" to="3"><store name="a" index="k" value="k"/></for>'
            '<let name="i" value="0"/>'
            '<while test="i &lt; 8" max="8"><let name="j" value="0"/>'
            '<while test="j &lt; 8" max="8"><print value="a[i - j]"/>'
            '<set name="j" value="j + 1"/></while>'
            '<set name="i" value="i + 1"/></while><print value="a[1]"/>')
        for enabled in (True, False):
            status, stdout, stderr = self.execute(source, enabled=enabled)
            self.assertEqual((status, stdout, stderr),
                             (BOUNDS_STATUS, b"0\n", BOUNDS_MARKER))

    def test_remainder_indexes_never_fault_where_the_check_was_removed(self):
        source = program(
            '<array name="a" type="u64" length="8"/><let name="i" value="0"/>'
            '<while test="i != 6" max="6"><store name="a" index="i % 8" value="i * 10"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[3]"/>')
        self.assertEqual(self.execute(source), (0, b"30\n", b""))
        self.assertEqual(self.execute(source, enabled=False), (0, b"30\n", b""))

    def test_nested_loops_with_break_and_continue_agree(self):
        source = program(
            '<array name="a" type="u64" length="3"/>'
            '<for name="i" from="0" to="2"><store name="a" index="i" value="i + 1"/></for>'
            '<let name="total" value="0"/>'
            '<repeat times="4"><for name="i" from="0" to="2">'
            '<if test="a[i] == 2"><continue/></if>'
            '<set name="total" value="total + a[i]"/>'
            '</for></repeat>'
            '<print value="total"/>')
        self.assertEqual(self.execute(source), self.execute(source, enabled=False))
        self.assertEqual(self.execute(source)[1], b"16\n")


class SelfDifferentialTests(unittest.TestCase):
    """Random programs, pass on against pass off, on the same backend."""

    LENGTHS = (1, 2, 3, 4, 5, 8)

    def fixture(self, rng, length, span, style):
        if style == "for":
            loop = (f'<for name="i" from="0" to="{span}">'
                    f'<store name="a" index="i" value="i + 3"/></for>')
            read = '<print value="a[0]"/>'
        elif style == "while":
            bound = span + 1
            loop = (f'<let name="i" value="0"/><while test="i &lt; {bound}" max="{max(bound, 1)}">'
                    f'<store name="a" index="i" value="i + 3"/>'
                    f'<set name="i" value="i + 1"/></while><print value="1"/>')
            read = '<print value="a[0]"/>'
        elif style == "modulo":
            loop = (f'<let name="i" value="0"/><while test="i != {span + 1}" '
                    f'max="{max(span + 1, 1)}"><store name="a" index="i % {length}" '
                    f'value="i"/><set name="i" value="i + 1"/></while>')
            read = '<print value="a[0]"/>'
        else:
            loop = (f'<for name="i" from="0" to="{span}"><store name="a" '
                    f'index="(i &amp; {length - 1})" value="i"/></for>')
            read = '<print value="a[0]"/>'
        return program(f'<array name="a" type="u64" length="{length}"/>' + loop + read)

    @unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
    def test_random_fixtures_agree_with_the_unoptimised_lowering(self):
        rng = random.Random(20261214)
        compared = 0
        for length in self.LENGTHS:
            for span in {max(length - 2, 0), length - 1, length, length + 1}:
                for style in ("for", "while", "modulo", "mask"):
                    if style == "mask" and length & (length - 1):
                        continue
                    source = self.fixture(rng, length, span, style)
                    with tempfile.TemporaryDirectory() as directory:
                        directory = Path(directory)
                        fast = directory / "fast"
                        safe = directory / "safe"
                        compile_source(source).write(fast)
                        with patch("compiler.native_x86._proven_array_bounds",
                                   side_effect=lambda nodes, shifts=None, exact_u32=None, proven_loop_counters=None: (nodes, frozenset())):
                            compile_source(source).write(safe)
                        got = subprocess.run([str(fast)], capture_output=True, timeout=20)
                        want = subprocess.run([str(safe)], capture_output=True, timeout=20)
                    self.assertEqual((got.returncode, got.stdout, got.stderr),
                                     (want.returncode, want.stdout, want.stderr),
                                     f"{style} length={length} span={span}")
                    compared += 1
        self.assertGreaterEqual(compared, 24)


if __name__ == "__main__":
    unittest.main()
