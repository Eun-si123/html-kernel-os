"""u32 truncation must survive tests that only prove a lower bound.

Regression for the Round 3 fuzzer mismatch (seed 202612323, case 201):
``_test_range_facts`` claimed ``v > 3`` bounds an unsigned variable above by
``2**31 - 1``. A ``u64`` (or ``u32``) variable can hold far more, so after the
``<if>`` the analysis believed ``v`` fitted in 31 bits and ``note_exact_u32``
let the emitter drop the ``MOV EAX, EAX`` that truncates ``u32(v)``. The direct
backend then printed ``6000000000`` where the C backend printed ``1705032704``.

Every fact this analysis records must be true for the variable's own type:
an unsigned comparison that only proves a lower bound (``>``/``>=`` and the
negations of ``<``/``<=``) has the type's maximum as its upper end, which does
not fit the exact interval domain, so it records no fact at all.
"""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

from compiler.ir import ConvertIR, IfIR, RepeatIR, Type, WhileIR, lower
from compiler.native_x86 import (
    _negated_test_facts, _proven_array_bounds, _test_range_facts, compile_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def find_node(statements, kind):
    """First node of ``kind`` in a statement tree, depth first."""
    for node in statements:
        if isinstance(node, kind):
            return node
        if isinstance(node, IfIR):
            found = find_node(node.body, kind) or find_node(node.alternative, kind)
        elif isinstance(node, (WhileIR, RepeatIR)):
            found = find_node(node.body, kind)
        else:
            found = None
        if found is not None:
            return found
    return None


def walk_expressions(statements, visit):
    def walk_expr(expr):
        visit(expr)
        for child in expr.children():
            walk_expr(child)

    def walk(nodes):
        for node in nodes:
            for name in ("value", "index", "test", "length", "count"):
                expr = getattr(node, name, None)
                if hasattr(expr, "children"):
                    walk_expr(expr)
            if isinstance(node, IfIR):
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (WhileIR, RepeatIR)):
                walk(node.body)

    walk(statements)


def var_id(test):
    return test.left.binding.id if hasattr(test.left, "binding") else test.right.binding.id


class RangeFactTests(unittest.TestCase):
    def lowered_test(self, condition, type_name="u64"):
        source = program(f'<let name="v" type="{type_name}" value="7"/>'
                         f'<if test="{condition}"><print value="1"/></if>')
        ir = lower(source, target="linux")
        return find_node(ir.entry, IfIR).test

    def test_lower_bound_only_positive_tests_record_no_fact(self):
        # ``v > b`` / ``v >= b`` say nothing representable about how large
        # ``v`` may be for u32/u64: the upper end exceeds 2**31 - 1.
        for condition in ("v &gt; 3", "v &gt;= 3", "3 &lt; v", "3 &lt;= v"):
            for type_name in ("u64", "u32"):
                test = self.lowered_test(condition, type_name)
                self.assertEqual(_test_range_facts(test, {}), {}, (condition, type_name))

    def test_lower_bound_only_tests_only_tighten_a_known_interval(self):
        cases = (("v &gt; 3", (4, 10)), ("v &gt;= 3", (3, 10)),
                 ("3 &lt; v", (4, 10)), ("3 &lt;= v", (3, 10)))
        for condition, expected in cases:
            for type_name in ("u64", "u32"):
                test = self.lowered_test(condition, type_name)
                binding = var_id(test)
                self.assertEqual(
                    _test_range_facts(test, {binding: (0, 10)}), {binding: expected},
                    (condition, type_name))
                # A contradicting test leaves the known interval alone.
                self.assertEqual(
                    _test_range_facts(test, {binding: (0, 2)}), {},
                    (condition, type_name))

    def test_lower_bound_only_negated_tests_record_no_fact(self):
        # ``v < b`` false means ``v >= b``; same missing upper end.
        for condition in ("v &lt; 3", "v &lt;= 3", "3 &gt; v", "3 &gt;= v"):
            for type_name in ("u64", "u32"):
                test = self.lowered_test(condition, type_name)
                self.assertEqual(_negated_test_facts(test, {}), {}, (condition, type_name))

    def test_lower_bound_only_negated_tests_only_tighten_a_known_interval(self):
        cases = (("v &lt; 3", (3, 10)), ("v &lt;= 3", (4, 10)),
                 ("3 &gt; v", (3, 10)), ("3 &gt;= v", (4, 10)))
        for condition, expected in cases:
            for type_name in ("u64", "u32"):
                test = self.lowered_test(condition, type_name)
                binding = var_id(test)
                self.assertEqual(
                    _negated_test_facts(test, {binding: (0, 10)}), {binding: expected},
                    (condition, type_name))
                self.assertEqual(
                    _negated_test_facts(test, {binding: (0, 2)}), {},
                    (condition, type_name))

    def test_upper_bound_tests_keep_their_sound_refinement(self):
        cases = (("v &lt; 3", (0, 2)), ("v &lt;= 3", (0, 3)),
                 ("3 &gt; v", (0, 2)), ("3 &gt;= v", (0, 3)),
                 ("v == 3", (3, 3)), ("3 == v", (3, 3)))
        for condition, expected in cases:
            for type_name in ("u64", "u32"):
                test = self.lowered_test(condition, type_name)
                binding = var_id(test)
                self.assertEqual(_test_range_facts(test, {}), {binding: expected},
                                 (condition, type_name))

    def test_negated_upper_bound_tests_keep_their_sound_refinement(self):
        cases = (("v &gt;= 3", (0, 2)), ("v &gt; 3", (0, 3)),
                 ("3 &lt;= v", (0, 2)), ("3 &lt; v", (0, 3)))
        for condition, expected in cases:
            for type_name in ("u64", "u32"):
                test = self.lowered_test(condition, type_name)
                binding = var_id(test)
                self.assertEqual(_negated_test_facts(test, {}), {binding: expected},
                                 (condition, type_name))

    def test_negated_equality_narrows_only_a_known_range(self):
        test = self.lowered_test("v == 3")
        binding = var_id(test)
        self.assertEqual(_negated_test_facts(test, {binding: (0, 3)}), {binding: (0, 2)})
        self.assertEqual(_negated_test_facts(test, {binding: (3, 7)}), {binding: (4, 7)})
        self.assertEqual(_negated_test_facts(test, {}), {})

    def test_signed_tests_are_still_declined(self):
        for condition in ("v &gt; 3", "v &lt; 3", "v &gt;= 3", "v &lt;= 3", "v == 3"):
            test = self.lowered_test(condition, "i64")
            self.assertEqual(_test_range_facts(test, {}), {}, condition)
            self.assertEqual(_negated_test_facts(test, {}), {}, condition)


class ExactU32Tests(unittest.TestCase):
    def exact_flags(self, body):
        ir = lower(program(body), target="linux")
        exact = set()
        rewritten, _ = _proven_array_bounds(ir.entry, exact_u32=exact)
        converts = []
        walk_expressions(
            rewritten,
            lambda expr: converts.append(expr)
            if isinstance(expr, ConvertIR) and expr.type == Type.U32 else None)
        return exact, converts

    def test_lower_bound_only_branch_does_not_mark_u32_conversion_exact(self):
        for condition in ("v &gt; 3", "v &gt;= 3", "3 &lt; v", "3 &lt;= v"):
            exact, converts = self.exact_flags(
                '<let name="v" type="u64" value="6000000000"/>'
                f'<if test="{condition}"><print value="u32(v)"/></if>')
            self.assertTrue(converts, condition)
            self.assertFalse(any(id(node) in exact for node in converts), condition)

    def test_upper_bound_branch_still_marks_u32_conversion_exact(self):
        # Positive control: ``v < 3`` does prove v fits in 31 bits.
        for condition in ("v &lt; 3", "v &lt;= 3", "3 &gt; v", "3 &gt;= v"):
            exact, converts = self.exact_flags(
                '<let name="v" type="u64" value="2"/>'
                f'<if test="{condition}"><print value="u32(v)"/></if>')
            self.assertTrue(converts, condition)
            self.assertTrue(all(id(node) in exact for node in converts), condition)

    def test_else_branch_hull_does_not_mark_u32_conversion_exact(self):
        exact, converts = self.exact_flags(
            '<let name="v" type="u64" value="6000000000"/>'
            '<if test="v &gt; 3"><let name="k" value="1"/>'
            '<else><let name="k" value="2"/></else></if>'
            '<print value="u32(v)"/>')
        self.assertTrue(converts)
        self.assertFalse(any(id(node) in exact for node in converts))

    def test_lower_bound_only_test_inside_a_loop_does_not_mark_conversion_exact(self):
        exact, converts = self.exact_flags(
            '<let name="v" type="u64" value="6000000000"/>'
            '<for name="i" from="0" to="2">'
            '<if test="v &gt;= 3"><print value="u32(v)"/></if></for>')
        self.assertTrue(converts)
        self.assertFalse(any(id(node) in exact for node in converts))


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class ExecutionTests(unittest.TestCase):
    def run_native(self, source):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "app"
            compile_source(source).write(exe)
            done = subprocess.run([str(exe)], capture_output=True, timeout=20)
            return done.returncode, done.stdout, done.stderr

    def test_original_repro_truncates_u64_to_u32(self):
        source = ('<program>'
                  '<function name="f" params="v:u64" returns="u32">'
                  '<if test="v &gt; 3"><let name="k" value="1"/></if>'
                  '<return value="u32(v)"/>'
                  '</function>'
                  '<main><print value="f(6000000000)"/></main>'
                  '</program>')
        self.assertEqual(self.run_native(source), (0, b"1705032704\n", b""))

    def test_every_comparison_and_operand_order_truncates_correctly(self):
        values = (6000000000, 4294967296, 4294967295, 3, 2)
        conditions = ("v &gt; 3", "v &gt;= 3", "3 &lt; v", "3 &lt;= v",
                      "v &lt; 3", "v &lt;= 3", "3 &gt; v", "3 &gt;= v",
                      "v == 3", "v != 3")
        for condition in conditions:
            function = ('<function name="f" params="v:u64" returns="u32">'
                        f'<if test="{condition}"><let name="k" value="1"/></if>'
                        '<return value="u32(v)"/></function>')
            for value in values:
                source = program(f'<print value="f({value})"/>', function)
                expected = f"{value % (1 << 32)}\n".encode()
                self.assertEqual(self.run_native(source), (0, expected, b""),
                                 (condition, value))

    def test_else_branch_hull_truncates_correctly(self):
        function = ('<function name="f" params="v:u64" returns="u32">'
                    '<if test="v &gt; 3"><let name="k" value="1"/>'
                    '<else><let name="k" value="2"/></else></if>'
                    '<return value="u32(v)"/></function>')
        for value in (6000000000, 4294967297, 2):
            source = program(f'<print value="f({value})"/>', function)
            expected = f"{value % (1 << 32)}\n".encode()
            self.assertEqual(self.run_native(source), (0, expected, b""), value)

    def test_loop_body_truncates_after_a_lower_bound_only_test(self):
        function = ('<function name="f" params="v:u64" returns="u32">'
                    '<let name="r" type="u32" value="0"/>'
                    '<let name="i" type="u64" value="0"/>'
                    '<while test="i &lt; 3" max="3">'
                    '<if test="v &gt; 3"><set name="r" value="u32(v)"/></if>'
                    '<set name="i" value="i + 1"/></while>'
                    '<return value="r"/></function>')
        self.assertEqual(self.run_native(program('<print value="f(6000000000)"/>', function)),
                         (0, b"1705032704\n", b""))
        self.assertEqual(self.run_native(program('<print value="f(2)"/>', function)),
                         (0, b"0\n", b""))

    def test_repeat_body_truncates_after_a_lower_bound_only_test(self):
        function = ('<function name="f" params="v:u64" returns="u32">'
                    '<let name="r" type="u32" value="0"/>'
                    '<repeat times="2">'
                    '<if test="v &gt;= 3"><set name="r" value="u32(v)"/></if>'
                    '</repeat>'
                    '<return value="r"/></function>')
        self.assertEqual(self.run_native(program('<print value="f(6000000000)"/>', function)),
                         (0, b"1705032704\n", b""))

    def test_while_test_with_lower_bound_only_does_not_over_truncate(self):
        function = ('<function name="f" params="v:u64" returns="u32">'
                    '<let name="r" type="u32" value="0"/>'
                    '<let name="n" type="u64" value="v"/>'
                    '<while test="n &gt; 3" max="4">'
                    '<set name="r" value="u32(n)"/>'
                    '<set name="n" value="n - 1000000000"/></while>'
                    '<return value="r"/></function>')
        # Iterations: 6000000000, 5000000000, 4000000000, 3000000000.
        self.assertEqual(self.run_native(program('<print value="f(6000000000)"/>', function)),
                         (0, b"3000000000\n", b""))
        self.assertEqual(self.run_native(program('<print value="f(2)"/>', function)),
                         (0, b"0\n", b""))

    def test_u32_parameter_after_a_lower_bound_only_test(self):
        function = ('<function name="g" params="x:u32" returns="u32">'
                    '<if test="x &gt; u32(3)"><let name="k" value="1"/></if>'
                    '<return value="x"/></function>')
        source = program('<print value="g(u32(6000000000))"/>', function)
        self.assertEqual(self.run_native(source), (0, b"1705032704\n", b""))


if __name__ == "__main__":
    unittest.main()
