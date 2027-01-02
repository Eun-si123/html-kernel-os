"""`<switch expr>` obeys the shared 256-byte attribute-expression limit.

The 2027-01-02 read-only post-#594/#597 audit (PR #602 review, F1, Low) found
that the `<switch>` simple-subject fast path strips the attribute text and
compares a bare name or literal directly, skipping `parse_expression_ast()`
and with it the 256 UTF-8 byte expression bound: a whitespace-padded subject
of 257 to 1,000 bytes compiled on kernel, linux and user while
`<if test="...">` refused the same text with
`expression must contain 1..256 UTF-8 bytes`.

The whole attribute text (spaces included) is now measured against
`compiler.language.MAX_EXPRESSION_BYTES` before that fast path, with the same
positioned message, and the constant is still read from its owning module, so
changing it alone moves this boundary too.

What this does NOT prove
------------------------
* No QEMU boot, browser /live/ or host execution: every check here is
  compile_html and diagnostics.check on this host.
"""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, language  # noqa: E402
from compiler.htmlk import CompileError, compile_html  # noqa: E402


def kernel(expr: str) -> str:
    return ('<kernel arch="x86_64"><onboot><let name="a" value="1"/>'
            f'<switch expr="{expr}"><case value="1"><print value="1"/>'
            '</case></switch></onboot></kernel>')


def linux(expr: str) -> str:
    return ('<program><main><let name="a" type="i64" value="1"/>'
            f'<switch expr="{expr}"><case value="1"><print value="1"/>'
            '</case></switch><halt/></main></program>')


def user(expr: str) -> str:
    return ('<program><main><let name="a" type="i64" value="1"/>'
            f'<switch expr="{expr}"><case value="1"><print value="1"/>'
            '</case></switch><print value="0"/><halt/></main></program>')


SOURCES = {"kernel": kernel, "linux": linux, "user": user}
SUBJECTS = {"literal": "1", "variable": "a", "expression": "a + 1"}


class SwitchExpressionByteLimitTests(unittest.TestCase):
    """F1: the <switch> fast path enforces the shared expression byte bound."""

    def test_the_bound_is_the_shared_language_constant(self):
        self.assertEqual(language.MAX_EXPRESSION_BYTES, 256)

    def test_literal_variable_and_expression_subjects_hit_the_same_boundary(self):
        limit = language.MAX_EXPRESSION_BYTES
        for target, build in SOURCES.items():
            for kind, subject in SUBJECTS.items():
                with self.subTest(target=target, subject=kind):
                    accepted = subject + " " * (limit - len(subject))
                    self.assertEqual(len(accepted.encode("utf-8")), limit)
                    compile_html(build(accepted), target=target)
                    with self.assertRaises(CompileError) as caught:
                        compile_html(build(accepted + " "), target=target)
                    self.assertIn(
                        f"expression must contain 1..{limit} UTF-8 bytes",
                        str(caught.exception))

    def test_the_refusal_is_positioned_at_the_switch_tag(self):
        limit = language.MAX_EXPRESSION_BYTES
        source = linux("1" + " " * limit)
        column = source.index("<switch") + 1
        with self.assertRaises(CompileError) as caught:
            compile_html(source, target="linux")
        self.assertTrue(str(caught.exception).startswith(
            f"line 1, column {column}: expression must contain "))

    def test_the_message_matches_the_other_attribute_expressions(self):
        padded = "1" + " " * language.MAX_EXPRESSION_BYTES  # 257 bytes

        def if_program() -> str:
            return ('<program><main><let name="a" type="i64" value="1"/>'
                    f'<if test="{padded}"><print value="1"/></if>'
                    '<halt/></main></program>')
        with self.assertRaises(CompileError) as switch_caught:
            compile_html(linux(padded), target="linux")
        with self.assertRaises(CompileError) as if_caught:
            compile_html(if_program(), target="linux")
        self.assertEqual(str(switch_caught.exception).split(": ", 1)[1],
                         str(if_caught.exception).split(": ", 1)[1])

    def test_diagnostics_check_reports_the_same_refusal(self):
        limit = language.MAX_EXPRESSION_BYTES
        report = diagnostics.check(linux("1" + " " * limit), target="linux",
                                   file="switch.html")
        self.assertFalse(report["ok"])
        self.assertIn(f"expression must contain 1..{limit} UTF-8 bytes",
                      report["diagnostics"][0]["message"])

    def test_empty_and_blank_subjects_are_still_refused(self):
        limit = language.MAX_EXPRESSION_BYTES
        for target, build in SOURCES.items():
            with self.subTest(target=target, kind="empty"):
                with self.assertRaises(CompileError) as caught:
                    compile_html(build(""), target=target)
                self.assertIn(
                    f"expression must contain 1..{limit} UTF-8 bytes",
                    str(caught.exception))
            with self.subTest(target=target, kind="blank"):
                with self.assertRaises(CompileError) as caught:
                    compile_html(build("   "), target=target)
                self.assertIn("invalid expression", str(caught.exception))

    def test_whitespace_around_a_simple_subject_still_compiles_identically(self):
        def switch(expr: str) -> str:
            return ('<program><main><let name="x" value="3"/>'
                    f'<switch expr="{expr}"><case value="1"><print>one</print>'
                    '</case><case value="3"><print>three</print></case>'
                    '<default><print>other</print></default></switch>'
                    '<halt/></main></program>')
        self.assertEqual(compile_html(switch("x"), target="linux"),
                         compile_html(switch("  x  "), target="linux"))

    def test_the_boundary_follows_a_changed_language_constant(self):
        original = language.MAX_EXPRESSION_BYTES
        language.MAX_EXPRESSION_BYTES = 11
        try:
            for target, build in SOURCES.items():
                with self.subTest(target=target):
                    compile_html(build("1" + " " * 10), target=target)
                    with self.assertRaises(CompileError) as caught:
                        compile_html(build("1" + " " * 11), target=target)
                    self.assertIn("expression must contain 1..11 UTF-8 bytes",
                                  str(caught.exception))
        finally:
            language.MAX_EXPRESSION_BYTES = original


if __name__ == "__main__":
    unittest.main()
