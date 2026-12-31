"""Typed IR call tracking for struct-valued and hoisted struct calls (Bug D/E).

What this proves
----------------
* A struct-returning call written as a whole struct value
  (``<let type="P" value="f(n - 1)">``, ``<set>``, ``<return>``) and a call
  hoisted into a hidden struct temporary (``<if test="f(n - 1) == p">``,
  ``take(f(n - 1))``) is counted in the typed IR call graph exactly like a
  scalar call. Kernel and user recursion is rejected with the generated-C
  message on the C, typed IR and direct native paths alike.
* The browser untimed step budget (``check_untimed_user``) sees a heavy
  struct-returning call and rejects it with the same worst-case work message
  as the identical scalar-returning function.
* A ``<store index="...">`` parses the index text on its own, as the generated-C
  path does: ``index="0] #"`` is rejected with the same message on both paths,
  a 256-byte index expression is accepted on both, and a call inside the index
  is still counted in the call graph.

What this does NOT prove
------------------------
* No QEMU boot, Ring3 execution or physical hardware. Only compiler lowering,
  generated-C validation and direct native compilation are compared.
"""
from __future__ import annotations

import unittest

from compiler import native_x86, numeric_types
from compiler.htmlk import CompileError, compile_html
from compiler.ir import lower

POINT = '<struct name="P"><field name="x" type="u64"/></struct>'


def kernel_program(body: str, helpers: str = "") -> str:
    return ('<kernel>' + POINT +
            '<function name="f" params="n:u64" returns="P">'
            '<let name="p" type="P"/><set name="p.x" value="n"/>'
            + body +
            '<return value="p"/></function>' + helpers +
            '<onboot><let name="r" type="P" value="f(1)"/>'
            '<print value="r.x"/></onboot></kernel>')


def user_program(body: str, helpers: str = "") -> str:
    return ('<program>' + POINT +
            '<function name="f" params="n:u64" returns="P">'
            '<let name="p" type="P"/><set name="p.x" value="n"/>'
            + body +
            '<return value="p"/></function>' + helpers +
            '<main><let name="r" type="P" value="f(1)"/>'
            '<print value="r.x"/><print>ok</print><halt/></main></program>')


class StructCallRecursionTests(unittest.TestCase):
    def assert_rejected_everywhere(self, source: str, target: str,
                                   native) -> str:
        failures = []
        for label, compile_call in (
                ("C", lambda: compile_html(source, target=target)),
                ("IR", lambda: lower(source, target=target)),
                ("native", lambda: native(source))):
            with self.assertRaises(CompileError, msg=label) as caught:
                compile_call()
            failures.append((label, str(caught.exception)))
        messages = {message for _, message in failures}
        self.assertEqual(len(messages), 1, failures)
        return failures[0][1]

    def test_kernel_recursion_through_struct_valued_let_is_rejected(self):
        source = kernel_program(
            '<if test="n > 0">'
            '<let name="q" type="P" value="f(n - 1)"/>'
            '</if>')
        message = self.assert_rejected_everywhere(
            source, "kernel", native_x86.compile_kernel_source)
        self.assertRegex(message, r"^line \d+, column \d+: recursive function calls: f -> f$")

    def test_kernel_recursion_through_hoisted_struct_comparison_is_rejected(self):
        source = kernel_program(
            '<if test="n > 0">'
            '<if test="f(n - 1) == p"><set name="p.x" value="1"/></if>'
            '</if>')
        message = self.assert_rejected_everywhere(
            source, "kernel", native_x86.compile_kernel_source)
        self.assertRegex(message, r"^line \d+, column \d+: recursive function calls: f -> f$")

    def test_kernel_recursion_through_struct_argument_and_return_is_rejected(self):
        helpers = ('<function name="take" params="q:P" returns="P">'
                   '<let name="out" type="P"/><set name="out.x" value="q.x"/>'
                   '<return value="out"/></function>')
        cases = (
            ("struct argument",
             '<if test="n > 0">'
             '<let name="q" type="P" value="take(f(n - 1))"/>'
             '</if>'),
            ("struct return",
             '<if test="n > 0"><return value="f(n - 1)"/></if>'),
            ("struct set",
             '<if test="n > 0"><set name="p" value="f(n - 1)"/></if>'),
        )
        for label, body in cases:
            with self.subTest(label=label):
                message = self.assert_rejected_everywhere(
                    kernel_program(body, helpers), "kernel",
                    native_x86.compile_kernel_source)
                self.assertIn("recursive function calls", message)

    def test_user_recursion_through_struct_valued_let_is_rejected(self):
        source = user_program(
            '<if test="n > 0">'
            '<let name="q" type="P" value="f(n - 1)"/>'
            '</if>')
        message = self.assert_rejected_everywhere(
            source, "user", native_x86.compile_user_source)
        self.assertRegex(message, r"^line \d+, column \d+: recursive function calls: f -> f$")

    def test_user_recursion_through_hoisted_comparison_is_rejected(self):
        source = user_program(
            '<if test="n > 0">'
            '<if test="f(n - 1) == p"><set name="p.x" value="1"/></if>'
            '</if>')
        message = self.assert_rejected_everywhere(
            source, "user", native_x86.compile_user_source)
        self.assertRegex(message, r"^line \d+, column \d+: recursive function calls: f -> f$")


def heavy_body(target: str) -> str:
    increments = f'<set name="{target}" value="{target} + 1"/>' * 9
    return f'<repeat times="64"><repeat times="64">{increments}</repeat></repeat>'


def heavy_program(struct_return: bool) -> str:
    if struct_return:
        return ('<program>' + POINT +
                '<function name="heavy" params="" returns="P">'
                '<let name="p" type="P"/>' + heavy_body("p.x") +
                '<return value="p"/></function>'
                '<main><let name="r" type="P" value="heavy()"/>'
                '<print>done</print><halt/></main></program>')
    return ('<program>'
            '<function name="heavy" params="" returns="u64">'
            '<let name="acc" type="u64" value="0"/>' + heavy_body("acc") +
            '<return value="acc"/></function>'
            '<main><let name="r" type="u64" value="heavy()"/>'
            '<print>done</print><halt/></main></program>')


class UntimedStructCallBudgetTests(unittest.TestCase):
    def test_heavy_struct_call_is_rejected_with_the_scalar_work_message(self):
        messages = {}
        for label, returns_struct in (("scalar", False), ("struct", True)):
            with self.subTest(label=label):
                with self.assertRaises(CompileError) as caught:
                    numeric_types.check_untimed_user(heavy_program(returns_struct))
                messages[label] = str(caught.exception)
        self.assertIn("estimated work exceeds 20000 steps", messages["struct"])
        self.assertEqual(messages["struct"], messages["scalar"])

    def test_small_struct_call_fits_the_untimed_budget(self):
        source = ('<program>' + POINT +
                  '<function name="heavy" params="" returns="P">'
                  '<let name="p" type="P"/><set name="p.x" value="1"/>'
                  '<return value="p"/></function>'
                  '<main><let name="r" type="P" value="heavy()"/>'
                  '<print>done</print><halt/></main></program>')
        numeric_types.check_untimed_user(source)


class StoreIndexParityTests(unittest.TestCase):
    def test_store_index_with_unmatched_bracket_is_rejected_everywhere(self):
        source = ('<program><main>\n'
                  '<array name="a" type="u64" length="8"/>\n'
                  '<store name="a" index="0] #" value="9"/>\n'
                  '<print value="a[0]"/>\n'
                  '</main></program>')
        messages = []
        for compile_call in (lambda: compile_html(source, target="linux"),
                             lambda: lower(source, target="linux"),
                             lambda: native_x86.compile_source(source)):
            with self.assertRaises(CompileError) as caught:
                compile_call()
            messages.append(str(caught.exception))
        self.assertEqual(messages[0],
                         "line 3, column 1: invalid expression '0] #': unmatched ']'")
        self.assertEqual(len(set(messages)), 1, messages)

    def test_256_byte_store_index_is_accepted_like_generated_c(self):
        index = "1" + " " * 255
        self.assertEqual(len(index.encode("utf-8")), 256)
        source = ('<program><main>\n'
                  '<array name="a" type="u64" length="8"/>\n'
                  f'<store name="a" index="{index}" value="9"/>\n'
                  '<print value="a[1]"/>\n'
                  '</main></program>')
        compile_html(source, target="linux")
        lower(source, target="linux")
        native_x86.compile_source(source)

    def test_call_in_store_index_still_counts_for_recursion(self):
        source = ('<kernel>'
                  '<function name="g" params="n:u64" returns="u64">'
                  '<array name="a" type="u64" length="2"/>'
                  '<if test="n > 0">'
                  '<store name="a" index="g(n - 1)" value="1"/>'
                  '</if><return value="n"/></function>'
                  '<onboot><print value="g(1)"/></onboot></kernel>')
        failures = []
        for compile_call in (lambda: compile_html(source, target="kernel"),
                             lambda: lower(source, target="kernel"),
                             lambda: native_x86.compile_kernel_source(source)):
            with self.assertRaises(CompileError) as caught:
                compile_call()
            failures.append(str(caught.exception))
        self.assertRegex(failures[0],
                         r"^line \d+, column \d+: recursive function calls: g -> g$")
        self.assertEqual(len(set(failures)), 1, failures)


class NonRecursiveStructCallTests(unittest.TestCase):
    def test_kernel_non_recursive_struct_calls_compile_everywhere(self):
        source = ('<kernel>' + POINT +
                  '<function name="make" params="v:u64" returns="P">'
                  '<let name="p" type="P"/><set name="p.x" value="v"/>'
                  '<return value="p"/></function>'
                  '<function name="take" params="q:P" returns="u64">'
                  '<return value="q.x"/></function>'
                  '<onboot><let name="a" type="P" value="make(2)"/>'
                  '<if test="make(2) == a"><print value="take(make(4))"/></if>'
                  '</onboot></kernel>')
        compile_html(source, target="kernel")
        lower(source, target="kernel")
        native_x86.compile_kernel_source(source)

    def test_user_non_recursive_struct_calls_compile_everywhere(self):
        source = ('<program>' + POINT +
                  '<function name="make" params="v:u64" returns="P">'
                  '<let name="p" type="P"/><set name="p.x" value="v"/>'
                  '<return value="p"/></function>'
                  '<function name="take" params="q:P" returns="u64">'
                  '<return value="q.x"/></function>'
                  '<main><let name="a" type="P" value="make(2)"/>'
                  '<let name="b" type="P" value="make(7)"/>'
                  '<set name="a" value="make(5)"/>'
                  '<array name="pts" type="P" length="2"/>'
                  '<set name="pts[0]" value="make(9)"/>'
                  '<if test="b == make(7)"><print value="take(make(4))"/></if>'
                  '<print value="a.x"/><print value="pts[0].x"/>'
                  '<print>ok</print><halt/></main></program>')
        compile_html(source, target="user")
        lower(source, target="user")
        native_x86.compile_user_source(source)


if __name__ == "__main__":
    unittest.main()
