"""The <switch> case ceiling is explained and hinted, and its literal edge
diagnostics are clean (2027-01-02 frontend/IR audit F3, F4).

What this proves
----------------
* `htmlk explain HK110_SWITCH` publishes the real case ceiling (64 on
  kernel/Ring3, 4096 on Linux) as its own cause, and the HK301_BOUNDS elseif
  cause names HK110_SWITCH as the code an over-limit <switch> gets.
* The over-limit message (`a <switch> supports at most N <case> elements`)
  gets a ceiling-specific HK110_SWITCH hint naming both limits and the split
  remedy, not the generic switch-shape hint.
* A decimal or 0x <case> literal past u64 reports `integer literal outside
  u64 range` (HK202_TYPE) instead of `must be an integer literal`, at the
  <case> tag, and leading zeros count by value, not by digit count.
* A bare decimal <switch expr="02"> is normalised to 2 (decimals are never
  octal): it compiles, evaluates as 2 in the typed IR, and never leaks the
  synthetic `(02) == (2)` Python SyntaxError. An optionally signed decimal
  subject normalises the same way by value (`-02` is -2, `+08` is 8, `- 02`
  is -2, trimmed), a signed literal past u64 reports the same range error
  instead of an expression-size or Python leading-zero error, and a negative
  subject past INT64_MIN reports the ordinary i64 range error at the switch.
* The explain cause and the over-limit hint bind each ceiling to its target
  (64 to kernel/Ring3, 4096 to Linux), and the subject tests exercise the
  second case and the final <default>, not only the first case.

What this does NOT prove
------------------------
* No QEMU boot, browser /live/, or physical hardware: every limit here is
  checked through compile_html, ir.lower and diagnostics.check on this host.
"""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.diagnostics import check  # noqa: E402
from compiler.htmlk import CompileError, compile_html  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.language import (  # noqa: E402
    MAX_ELSEIF_CLAUSES, MAX_LINUX_SWITCH_CASES, MAX_SWITCH_CASES,
)
from scripts import htmlk_explain  # noqa: E402


def kernel(body: str) -> str:
    return f'<kernel arch="x86_64"><onboot>{body}</onboot></kernel>'


def program(body: str) -> str:
    return f"<program><main>{body}</main></program>"


def manual_body(body: str) -> str:
    return f'<let name="x" value="0"/>{body}<halt/>'


def cases(count: int) -> str:
    return "".join(f'<case value="{i}"><print value="{i}"/></case>'
                   for i in range(count))


def ceiling_source(count: int, target: str) -> str:
    body = manual_body(f'<switch expr="x">{cases(count)}</switch>')
    return kernel(body) if target == "kernel" else program(body)


def case_source(value: str) -> str:
    return program('<switch expr="1">'
                   f'<case value="{value}"><print value="1"/></case>'
                   '<default><print value="0"/></default></switch><halt/>')


def subject_source(literal: str, matched: int, other: int) -> str:
    return program(f'<switch expr="{literal}">'
                   f'<case value="{matched}"><print>hit</print></case>'
                   f'<case value="{other}"><print>miss</print></case>'
                   '<default><print>none</print></default></switch><halt/>')


def message_of(run) -> str:
    try:
        run()
    except CompileError as error:
        return str(error)
    raise AssertionError("expected a CompileError")


class SwitchCeilingExplainTests(unittest.TestCase):
    def assert_ceilings_bound_to_targets(self, causes: list[str]) -> None:
        """Each ceiling must sit next to its own target, so swapped values fail."""
        ceiling = next(cause for cause in causes
                       if "more than" in cause and "<case> elements" in cause)
        self.assertRegex(ceiling,
                         rf"more than {MAX_SWITCH_CASES} <case> elements"
                         rf"[^,]*\bon kernel/Ring3\b")
        self.assertRegex(ceiling,
                         rf"more than {MAX_LINUX_SWITCH_CASES} <case> elements"
                         rf"[^,]*\bon Linux\b")

    def test_hk110_causes_publish_both_case_ceilings(self) -> None:
        self.assertEqual((MAX_SWITCH_CASES, MAX_LINUX_SWITCH_CASES), (64, 4096))
        entry = htmlk_explain.resolve("HK110_SWITCH")
        self.assert_ceilings_bound_to_targets(list(entry.causes))
        causes = " ".join(entry.causes)
        self.assertIn("nested <if>", causes)
        self.assertIn("<function>", entry.fix)
        self.assertIn("HK301_BOUNDS", entry.related)

    def test_explain_json_carries_the_ceilings_and_related_code(self) -> None:
        document = htmlk_explain.explain_document(
            htmlk_explain.resolve("HK110_SWITCH"))
        causes = document["explain"]["causes"]
        self.assert_ceilings_bound_to_targets(causes)
        self.assertIn("HK301_BOUNDS", document["explain"]["related"])

    def test_hk301_elseif_cause_points_at_hk110_for_switches(self) -> None:
        entry = htmlk_explain.resolve("HK301_BOUNDS")
        cause = next(item for item in entry.causes if "elseif" in item)
        self.assertIn(str(MAX_ELSEIF_CLAUSES), cause)
        self.assertIn("<switch>", cause)
        self.assertIn("HK110_SWITCH", cause)
        self.assertNotIn("HK110_SWITCH", entry.fix)
        self.assertIn("HK110_SWITCH", entry.related)


class SwitchCeilingHintTests(unittest.TestCase):
    def assert_ceiling(self, target: str, count: int, limit: int) -> None:
        source = ceiling_source(count, target)
        compiled = message_of(lambda: compile_html(source, target=target))
        lowered = message_of(lambda: lower(source, target=target))
        self.assertEqual(compiled, lowered)
        self.assertRegex(compiled,
                         rf"^line 1, column \d+: a <switch> supports at most "
                         rf"{limit} <case> elements")
        diagnostic = check(source, target=target, file="cap.html")["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK110_SWITCH")
        hint = diagnostic["hint"]
        self.assertIn(f"at most {MAX_SWITCH_CASES} <case> elements on kernel/Ring3",
                      hint)
        self.assertIn(f"and {MAX_LINUX_SWITCH_CASES} on Linux", hint)
        self.assertIn("nested <if>", hint)
        self.assertIn("<function>", hint)
        # The ceiling error gets its own repair, not the generic switch-shape
        # hint that talks about unique literals and a final <default>.
        self.assertNotIn("at most one final <default>", hint)

    def test_kernel_over_64_cases_gets_the_ceiling_hint(self) -> None:
        self.assert_ceiling("kernel", MAX_SWITCH_CASES + 1, MAX_SWITCH_CASES)

    def test_linux_over_4096_cases_gets_the_ceiling_hint(self) -> None:
        self.assert_ceiling("linux", MAX_LINUX_SWITCH_CASES + 1,
                            MAX_LINUX_SWITCH_CASES)


class CaseLiteralRangeTests(unittest.TestCase):
    def assert_range_error(self, value: str) -> None:
        source = case_source(value)
        compiled = message_of(lambda: compile_html(source, target="linux"))
        lowered = message_of(lambda: lower(source, target="linux"))
        self.assertEqual(compiled, lowered)
        self.assertEqual(compiled,
                         f'line 1, column {source.index("<case") + 1}: '
                         "integer literal outside u64 range")
        self.assertNotIn("must be an integer literal", compiled)
        diagnostic = check(source, target="linux", file="case.html")["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertEqual(diagnostic["message"], "integer literal outside u64 range")
        self.assertEqual(diagnostic["column"], source.index("<case") + 1)
        self.assertIn("fits the declared type", diagnostic["hint"])

    def test_hex_and_decimal_literals_past_u64_both_report_range(self) -> None:
        for value in ("0x10000000000000000", "0xfffffffffffffffff",
                      "18446744073709551616", "99999999999999999999",
                      "-0x10000000000000000"):
            with self.subTest(value=value):
                self.assert_range_error(value)

    def test_values_at_or_below_u64_max_are_accepted(self) -> None:
        for value in ("0xFFFFFFFFFFFFFFFF", "0x00000000000000001",
                      "000000000000000000001", "0x0", "0"):
            with self.subTest(value=value):
                source = case_source(value)
                compile_html(source, target="linux")
                lower(source, target="linux")
                self.assertTrue(check(source, target="linux", file="ok.html")["ok"])

    def test_leading_zero_case_values_compare_by_value(self) -> None:
        a = program('<switch expr="2"><case value="2"><print value="1"/></case>'
                    '<case value="02"><print value="2"/></case></switch><halt/>')
        b = program('<switch expr="1"><case value="1"><print value="1"/></case>'
                    '<case value="0x00000000000000001"><print value="2"/></case>'
                    '</switch><halt/>')
        for source, quoted in ((a, "value 02"), (b, "value 0x00000000000000001")):
            with self.subTest(quoted=quoted):
                compiled = message_of(lambda: compile_html(source, target="linux"))
                lowered = message_of(lambda: lower(source, target="linux"))
                self.assertEqual(compiled, lowered)
                self.assertRegex(compiled,
                                 rf"duplicate <case> {quoted} in one <switch>")
                diagnostic = check(source, target="linux", file="dup.html")["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK110_SWITCH")

    def test_malformed_literals_still_ask_for_an_integer_literal(self) -> None:
        for value in ("0x", "0x1g", "1 + 1"):
            with self.subTest(value=value):
                compiled = message_of(
                    lambda: compile_html(case_source(value), target="linux"))
                self.assertIn("must be an integer literal", compiled)
                diagnostic = check(case_source(value), target="linux",
                                   file="bad.html")["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK110_SWITCH")


class SwitchSubjectLiteralTests(unittest.TestCase):
    def test_leading_zero_decimal_subject_is_normalised_by_value(self) -> None:
        from tests.test_typed_ir import _Interpreter
        for literal, matched, other in (("02", 2, 3), ("007", 7, 8),
                                        ("00", 0, 1),
                                        ("0000000000000000000002", 2, 3),
                                        (" 02 ", 2, 3)):
            with self.subTest(literal=literal, branch="first"):
                source = subject_source(literal, matched, other)
                compiled = compile_html(source, target="linux")
                self.assertNotIn("leading zeros", compiled)
                typed = lower(source, target="linux")
                self.assertEqual(_Interpreter(typed).run(), "hit\n")
                report = check(source, target="linux", file="subject.html")
                self.assertTrue(report["ok"], report["diagnostics"])
        # "hit" alone would also pass with a lowering that always took the
        # first case: the second case and the final <default> each need a
        # subject that must NOT match the first one.
        for literal, expected in (("003", "miss\n"), ("004", "none\n"),
                                  ("+03", "miss\n"), ("-03", "none\n")):
            with self.subTest(literal=literal, branch=expected.strip()):
                source = subject_source(literal, 2, 3)
                typed = lower(source, target="linux")
                self.assertEqual(_Interpreter(typed).run(), expected)
                report = check(source, target="linux", file="subject.html")
                self.assertTrue(report["ok"], report["diagnostics"])

    def test_signed_decimal_subject_is_normalised_by_value(self) -> None:
        from tests.test_typed_ir import _Interpreter
        for literal, matched, other, expected in (
                ("-02", -2, 0, "hit\n"), ("+08", 8, 0, "hit\n"),
                ("-0008", -8, 0, "hit\n"), ("  -02  ", -2, 0, "hit\n"),
                ("- 02", -2, 0, "hit\n"), ("+ 08", 8, 0, "hit\n"),
                ("-0", 0, 1, "hit\n"), ("+000", 0, 1, "hit\n"),
                ("-9223372036854775808", -(1 << 63), 0, "hit\n"),
                ("-003", 2, -3, "miss\n"), ("-04", -2, -3, "none\n")):
            with self.subTest(literal=literal, branch=expected.strip()):
                source = subject_source(literal, matched, other)
                compiled = compile_html(source, target="linux")
                self.assertNotIn("leading zeros", compiled)
                typed = lower(source, target="linux")
                self.assertEqual(_Interpreter(typed).run(), expected)
                report = check(source, target="linux", file="signed.html")
                self.assertTrue(report["ok"], report["diagnostics"])

    def test_negative_subject_past_i64_min_reports_i64_range_at_the_switch(self) -> None:
        for literal, digits in (("-9223372036854775809", "9223372036854775809"),
                                ("-18446744073709551615", "18446744073709551615"),
                                ("- 09223372036854775809", "9223372036854775809")):
            with self.subTest(literal=literal):
                source = program(
                    f'<switch expr="{literal}"><case value="1">'
                    '<print value="1"/></case></switch><halt/>')
                expected = (f'line 1, column {source.index("<switch") + 1}: '
                            f"negative integer literal -{digits} outside i64 range")
                compiled = message_of(
                    lambda: compile_html(source, target="linux"))
                lowered = message_of(lambda: lower(source, target="linux"))
                self.assertEqual(compiled, lowered)
                self.assertEqual(compiled, expected)
                diagnostic = check(source, target="linux",
                                   file="neg-range.html")["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK202_TYPE")

    def test_out_of_range_numeric_subject_reports_range_at_the_switch(self) -> None:
        for literal in ("18446744073709551616",
                        "00000000000000000000018446744073709551616",
                        "9" * 5000, "-" + "9" * 300, "+" + "9" * 300,
                        "-18446744073709551616"):
            with self.subTest(sign=literal[:1], digits=len(literal)):
                source = program(
                    f'<switch expr="{literal}"><case value="1">'
                    '<print value="1"/></case></switch><halt/>')
                compiled = message_of(
                    lambda: compile_html(source, target="linux"))
                lowered = message_of(lambda: lower(source, target="linux"))
                self.assertEqual(compiled, lowered)
                self.assertEqual(compiled,
                                 f'line 1, column {source.index("<switch") + 1}: '
                                 "integer literal outside u64 range")
                diagnostic = check(source, target="linux",
                                   file="big.html")["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK202_TYPE")


if __name__ == "__main__":
    unittest.main()
