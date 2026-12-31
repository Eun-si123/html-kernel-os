"""Dedicated codes for the last two HK100_COMPILE fall-throughs (Blood PR-B).

Two rejections used to reach the generic ``HK100_COMPILE`` with no hint:

* a Ring3/browser text ``<print>`` outside 1..95 printable-ASCII bytes now
  reports ``HK214_USER_TEXT`` (compiler/htmlk.py and compiler/ir.py);
* an array name used where one scalar value belongs (a scalar parameter,
  ``<print value=...>``, ``<let>``, ``<set>``, ``test=...`` or ``<return>``)
  now reports ``HK203_ARRAY_SCALAR``.

These tests pin the positive route (each refusal carries its dedicated code
and a hint that names the fix), the negative route (neighbouring refusals keep
their own codes and accepted programs still compile to the same canonical C),
and both front halves (generated C and typed IR).  The catalog examples
themselves are verified against the real tools by tests/test_htmlk_explain.py.
"""
from __future__ import annotations

from hashlib import sha256
import unittest

from compiler import diagnostics
from compiler.htmlk import compile_html
from compiler.ir import lower
from compiler.language import CompileError


def program(body: str, declarations: str = "") -> str:
    return (f"<program>{declarations}<main>{body}"
            "<print>ok</print><halt/></main></program>")


def check(source: str, target: str = "linux") -> dict:
    return diagnostics.check(source, target=target, file="fixture.html")


class UserTextBoundCodeTests(unittest.TestCase):
    """HK214_USER_TEXT: the Ring3/browser printable-ASCII text bound."""

    def test_non_ascii_text_on_user_target_carries_its_own_code(self):
        result = check(program("<print>가나다</print>"), "user")
        self.assertFalse(result["ok"])
        diagnostic = result["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK214_USER_TEXT")
        self.assertEqual(diagnostic["severity"], "error")
        self.assertIn("printable ASCII", diagnostic["message"])
        self.assertIsNotNone(diagnostic["line"])
        self.assertIsNotNone(diagnostic["column"])
        self.assertIn("printable ASCII", diagnostic["hint"])
        self.assertIn("--target linux", diagnostic["hint"])

    def test_overlong_ascii_text_carries_the_same_code(self):
        # 95 visible bytes plus the compiler's final LF is the documented
        # bound (96 payload bytes); one more visible byte is refused by name.
        accepted = check(program("<print>" + "a" * 95 + "</print>"), "user")
        self.assertTrue(accepted["ok"], accepted["diagnostics"])
        refused = check(program("<print>" + "a" * 96 + "</print>"), "user")
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["diagnostics"][0]["code"], "HK214_USER_TEXT")

    def test_tab_and_embedded_newline_carry_the_same_code(self):
        # Every visible byte must be printable ASCII 0x20..0x7E: a tab or an
        # embedded newline is a control character, not a second output line.
        for body in ("<print>a\tb</print>", "<print>a\nb</print>"):
            with self.subTest(body=body):
                result = check(program(body), "user")
                self.assertFalse(result["ok"])
                self.assertEqual(result["diagnostics"][0]["code"],
                                 "HK214_USER_TEXT")

    def test_typed_ir_front_half_refuses_with_the_same_message(self):
        # compile_html and lower() are the two front halves; the browser
        # /live/ compiler runs the IR one, so both must refuse identically.
        source = program("<print>가나다</print>")
        with self.assertRaisesRegex(
                CompileError, "user text output allows only printable ASCII"):
            lower(source, target="user")
        self.assertEqual(check(source, "user")["diagnostics"][0]["code"],
                         "HK214_USER_TEXT")

    def test_native_emitter_guard_messages_map_to_the_same_code(self):
        # The direct backend re-checks the bound defensively; its own wording
        # is the same rule and must resolve to the same named code and hint.
        for message in (
                "native backend: Ring3 text report is 120 bytes; the kernel "
                "accepts 1..96",
                "native backend: Ring3 text report must be printable ASCII "
                "followed by a newline"):
            with self.subTest(message=message):
                code, hint = diagnostics.hint_for(message)
                self.assertEqual(code, "HK214_USER_TEXT")
                self.assertIn("printable ASCII", hint)
                self.assertIn("--target linux", hint)

    def test_linux_and_kernel_still_accept_utf8_text(self):
        self.assertTrue(check(program("<print>가나다</print>"), "linux")["ok"])
        kernel = ('<kernel arch="x86_64"><onboot><print>가나다</print>'
                  '<halt/></onboot></kernel>')
        self.assertTrue(check(kernel, "kernel")["ok"])

    def test_neighbouring_user_target_refusals_keep_their_own_codes(self):
        cases = [
            ("report budget", "".join('<print value="1"/>' for _ in range(9)),
             "HK210_USER_TARGET"),
            ("newline false", '<print newline="false">x</print>',
             "HK211_TARGET"),
            ("bytes buffer", '<let name="s" type="bytes" length="4"/>',
             "HK211_TARGET"),
            ("print text attribute", '<print text="x"/>', "HK102_ATTRS"),
        ]
        for name, body, code in cases:
            with self.subTest(case=name):
                # The report budget is the untimed browser guest's bound only
                # (owner decision 2026-12-31): timed Ring3 streams reports.
                untimed = name == "report budget"
                if untimed:
                    self.assertTrue(check(program(body), "user")["ok"])
                result, _ = diagnostics.check_with_c(
                    program(body), target="user", file="fixture.html", untimed=untimed)
                self.assertFalse(result["ok"])
                self.assertEqual(result["diagnostics"][0]["code"], code)
                self.assertNotEqual(code, "HK214_USER_TEXT")


class ArrayScalarCodeTests(unittest.TestCase):
    """HK203_ARRAY_SCALAR: an array name is not one scalar value."""

    SCALAR_PARAMETER = (
        '<function name="scale" params="n:u64" returns="u64">'
        '<return value="n * 2"/></function>')
    ARRAY_TO_SCALAR = program(
        '<array name="xs" values="3,4"/><print value="scale(xs)"/>',
        SCALAR_PARAMETER)

    def test_array_name_passed_to_scalar_parameter_carries_its_own_code(self):
        result = check(self.ARRAY_TO_SCALAR, "linux")
        self.assertFalse(result["ok"])
        diagnostic = result["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK203_ARRAY_SCALAR")
        self.assertEqual(diagnostic["message"],
                         "array 'xs' requires an indexed element; use xs[index]")
        self.assertIn("xs[i]", diagnostic["hint"])
        self.assertIn("a:u64[]", diagnostic["hint"])

    def test_both_front_halves_refuse_the_same_way(self):
        with self.assertRaisesRegex(
                CompileError,
                r"array 'xs' requires an indexed element; use xs\[index\]"):
            compile_html(self.ARRAY_TO_SCALAR, target="linux")
        with self.assertRaisesRegex(
                CompileError,
                r"array 'xs' requires an indexed element; use xs\[index\]"):
            lower(self.ARRAY_TO_SCALAR, target="linux")

    def test_the_code_is_target_independent(self):
        kernel = (
            '<kernel arch="x86_64"><function name="scale" params="n:u64" '
            'returns="u64"><return value="n * 2"/></function><onboot>'
            '<array name="xs" values="3,4"/><print value="scale(xs)"/>'
            '<halt/></onboot></kernel>')
        self.assertEqual(check(kernel, "kernel")["diagnostics"][0]["code"],
                         "HK203_ARRAY_SCALAR")
        self.assertEqual(check(self.ARRAY_TO_SCALAR, "user")
                         ["diagnostics"][0]["code"], "HK203_ARRAY_SCALAR")

    def test_every_scalar_position_uses_the_same_code(self):
        bodies = {
            "let": '<let name="y" value="xs"/>',
            "print": '<print value="xs"/>',
            "store value": '<store name="xs" index="0" value="xs"/>',
            "condition": '<if test="xs"><print value="1"/></if>',
            "set": '<set name="xs" value="1"/>',
        }
        for name, body in bodies.items():
            with self.subTest(position=name):
                source = program('<array name="xs" values="1,2"/>' + body)
                result = check(source, "linux")
                self.assertFalse(result["ok"])
                diagnostic = result["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK203_ARRAY_SCALAR")
                self.assertIn("xs", diagnostic["hint"])
                self.assertIn("requires an indexed element",
                              diagnostic["message"])

    def test_set_on_an_array_points_at_store(self):
        result = check(program('<array name="xs" values="1,2"/>'
                               '<set name="xs" value="1"/>'), "linux")
        diagnostic = result["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK203_ARRAY_SCALAR")
        self.assertIn("use <store>", diagnostic["message"])
        self.assertIn("<store", diagnostic["hint"])

    def test_return_of_an_array_uses_the_same_code(self):
        source = (
            '<program><function name="f" params="p:u64" returns="u64">'
            '<array name="xs" values="1,2"/><return value="xs"/></function>'
            '<main><print value="f(1)"/><halt/></main></program>')
        result = check(source, "linux")
        self.assertFalse(result["ok"])
        self.assertEqual(result["diagnostics"][0]["code"],
                         "HK203_ARRAY_SCALAR")

    def test_typed_ir_front_half_refuses_the_bare_array_name(self):
        source = program('<array name="xs" values="1,2"/>'
                         '<print value="xs"/>')
        with self.assertRaisesRegex(
                CompileError,
                r"array 'xs' requires an indexed element; use xs\[index\]"):
            lower(source, target="linux")
        self.assertEqual(check(source, "linux")["diagnostics"][0]["code"],
                         "HK203_ARRAY_SCALAR")

    def test_neighbouring_type_refusals_keep_their_own_codes(self):
        cases = [
            ("scalar to array reference",
             '<program><function name="f" params="a:u64[]" returns="u64">'
             '<return value="a[0]"/></function><main>'
             '<let name="x" type="u64" value="1"/>'
             '<print value="f(x)"/><halt/></main></program>', "linux",
             "HK202_TYPE"),
            ("literal to array reference",
             '<program><function name="f" params="a:u64[]" returns="u64">'
             '<return value="a[0]"/></function><main>'
             '<print value="f(1)"/><halt/></main></program>', "linux",
             "HK202_TYPE"),
            ("bytes buffer as a value",
             program('<let name="s" type="bytes" length="4"/>'
                     '<print value="s"/>'), "linux", "HK202_TYPE"),
            ("whole struct as a value",
             program('<let name="p" type="Point"/><print value="p"/>',
                     '<struct name="Point"><field name="x" type="u64"/>'
                     '</struct>'), "linux", "HK202_TYPE"),
            ("array reference on kernel",
             '<kernel arch="x86_64"><function name="f" params="a:u64[]" '
             'returns="u64"><return value="a[0]"/></function><onboot>'
             '<array name="xs" values="1,2"/><print value="f(xs)"/>'
             '<halt/></onboot></kernel>', "kernel", "HK211_TARGET"),
        ]
        for name, source, target, code in cases:
            with self.subTest(case=name):
                result = check(source, target)
                self.assertFalse(result["ok"])
                self.assertEqual(result["diagnostics"][0]["code"], code)

    def test_accepted_array_programs_keep_the_canonical_c_bytes(self):
        # A diagnostics-only change must not touch code generation: the C
        # emitted through check() is byte-identical to compile_html().
        source = program('<array name="xs" values="3,4"/>'
                         '<store name="xs" index="0" value="xs[1]"/>'
                         '<print value="xs[0]"/>')
        report = check(source, "linux")
        self.assertTrue(report["ok"], report["diagnostics"])
        expected = sha256(compile_html(source, target="linux")
                          .encode("utf-8")).hexdigest()
        self.assertEqual(report["generated_c_sha256"], expected)

    def test_array_reference_call_and_indexed_access_still_compile(self):
        source = (
            '<program><function name="bump" params="a:u64[]" returns="u64">'
            '<store name="a" index="0" value="a[0] + 1"/>'
            '<return value="a[0]"/></function><main>'
            '<array name="xs" values="3,4"/>'
            '<print value="bump(xs)"/><print value="xs[0]"/>'
            '<halt/></main></program>')
        report = check(source, "linux")
        self.assertTrue(report["ok"], report["diagnostics"])


if __name__ == "__main__":
    unittest.main()
