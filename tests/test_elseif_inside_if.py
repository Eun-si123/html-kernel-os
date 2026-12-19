"""<elseif> inside <if>: the inner branch-clause form beside the sibling chain.

What this proves
----------------
* ``<if>…<elseif test="…">…</elseif><else>…</else></if>`` lowers to the same
  statement tree as the older sibling chain ``<if>…</if><elseif …>…</elseif>``
  and the hand-nested ``<else><if>…</if></else>`` form: generated C is
  byte-identical for every target and the typed IR matches (apart from source
  positions and the source digest).
* Multiple inner clauses, with or without ``<else>``, nested ``<if>`` inside an
  inner ``<elseif>``, the ``<elif>`` alias and every scope (main/onboot,
  repeat/for/while, function) behave like the sibling chain.
* Placement mistakes are refused at compile time: a statement after an inner
  ``<elseif>``/``<else>``, an ``<elseif>`` after the branch's final ``<else>``,
  a second ``<else>``, and mixing the inner form with a sibling
  ``<elseif>``/``<else>`` after ``</if>``.
* ``htmlk fmt`` keeps an inner ``<elseif>`` inside its ``<if>`` and is
  idempotent.
* The generated-C path and the direct N2 x86-64 backend print the same bytes
  as the typed-IR interpreter for the inner form.

What this does NOT prove
------------------------
Nothing here boots a kernel or runs Ring3: execution is a host Linux process.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import fields, is_dataclass, replace
from pathlib import Path

from compiler.diagnostics import diagnostic_from
from compiler.htmlk import CompileError, compile_html
from compiler.ir import Pos, lower
from compiler.language import parse

ROOT = Path(__file__).resolve().parents[1]
GCC = shutil.which("gcc")

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
from test_native_backend import (  # noqa: E402  (shared native evidence helpers)
    HOST_EXECUTES_X86_64_LINUX, run_source,
)
from test_typed_ir import _Interpreter  # noqa: E402  (reference IR evaluator)


def kernel(body: str, functions: str = "") -> str:
    return (f'<kernel arch="x86_64">{functions}<onboot>{body}'
            "</onboot></kernel>")


def program(body: str, functions: str = "") -> str:
    return f'<program>{functions}<main>{body}</main></program>'


def inner_form(tests: list[tuple[str, str]], else_body: str | None = None) -> str:
    """The new form: every branch clause sits inside one <if>...</if>."""
    (first_test, first_body), *rest = tests
    parts = [f'<if test="{first_test}">{first_body}']
    for test, body in rest:
        parts.append(f'<elseif test="{test}">{body}</elseif>')
    if else_body is not None:
        parts.append(f"<else>{else_body}</else>")
    parts.append("</if>")
    return "".join(parts)


def sibling_form(tests: list[tuple[str, str]], else_body: str | None = None) -> str:
    """The existing form: <elseif> continues an </if> at the same level."""
    (first_test, first_body), *rest = tests
    parts = [f'<if test="{first_test}">{first_body}</if>']
    for test, body in rest:
        parts.append(f'<elseif test="{test}">{body}</elseif>')
    if else_body is not None:
        parts.append(f"<else>{else_body}</else>")
    return "".join(parts)


def printed(value: str) -> str:
    return f'<print value="{value}"/>'


def strip_positions(value):
    """Drop source positions so two layouts of one tree can be compared."""
    if isinstance(value, Pos):
        return Pos(0, 0)
    if is_dataclass(value) and not isinstance(value, type):
        return replace(value, **{field.name: strip_positions(getattr(value, field.name))
                                 for field in fields(value)})
    if isinstance(value, (tuple, list)):
        return type(value)(strip_positions(item) for item in value)
    if isinstance(value, dict):
        return {key: strip_positions(item) for key, item in value.items()}
    return value


def normalized_ir(source: str, target: str):
    return replace(strip_positions(lower(source, target=target)), source_sha256="")


CHOICE = [("x == 1", printed("1")), ("x == 2", printed("2")),
          ("x == 3", printed("3"))]
GRADE = [("score >= 90", '<set name="r" value="4"/>'),
         ("score >= 80", '<set name="r" value="3"/>'),
         ("score >= 70", '<set name="r" value="2"/>')]


def branch_program(x: int) -> str:
    return program(f'<let name="x" value="{x}"/>'
                   + inner_form(CHOICE, printed("9"))
                   + "<print>done</print><halt/>")


class EquivalenceTests(unittest.TestCase):
    """The inner form is surface syntax over the same <if>/<else> tree."""

    def test_generated_c_and_typed_ir_match_for_every_target(self):
        for target in ("kernel", "linux", "user"):
            with self.subTest(target=target):
                if target == "kernel":
                    wrap = lambda style: kernel(
                        '<let name="x" value="2"/>' + style(CHOICE, printed("9"))
                        + "<halt/>")
                else:
                    wrap = lambda style: program(
                        '<let name="x" value="2"/>' + style(CHOICE, printed("9"))
                        + "<print>done</print><halt/>")
                inner = wrap(inner_form)
                sibling = wrap(sibling_form)
                self.assertEqual(compile_html(inner, target=target),
                                 compile_html(sibling, target=target))
                self.assertEqual(normalized_ir(inner, target),
                                 normalized_ir(sibling, target))

    def test_ir_is_the_expected_nested_if_chain(self):
        source = kernel('<let name="x" value="2"/>'
                        + inner_form(CHOICE, printed("9")) + "<halt/>")
        head = lower(source, target="linux").entry[1]
        branch, = head.alternative
        self.assertEqual(len(head.body), 1)
        deeper, = branch.alternative
        self.assertEqual(len(deeper.alternative), 1)
        self.assertEqual(deeper.alternative[0].value.value, 9)

    def test_without_else_and_multiple_clauses_match_the_sibling_chain(self):
        with_else = (CHOICE, printed("9"))
        no_else = (CHOICE, None)
        for tests, else_body in (with_else, no_else):
            inner = kernel('<let name="x" value="2"/>'
                           + inner_form(tests, else_body) + "<halt/>")
            sibling = kernel('<let name="x" value="2"/>'
                             + sibling_form(tests, else_body) + "<halt/>")
            self.assertEqual(compile_html(inner), compile_html(sibling))
            self.assertEqual(normalized_ir(inner, "kernel"),
                             normalized_ir(sibling, "kernel"))

    def test_nested_if_inside_an_inner_elseif_matches_the_sibling_form(self):
        inner = inner_form([
            ("x == 1", printed("1")),
            ("x == 2", '<if test="y == 1"><print>y1</print>'
                       '<elseif test="y == 2"><print>y2</print></elseif>'
                       '<else><print>yo</print></else></if>'),
        ], "<print>x-other</print>")
        sibling = sibling_form([
            ("x == 1", printed("1")),
            ("x == 2", '<if test="y == 1"><print>y1</print></if>'
                       '<elseif test="y == 2"><print>y2</print></elseif>'
                       '<else><print>yo</print></else>'),
        ], "<print>x-other</print>")
        for x, y in ((1, 1), (2, 1), (2, 2), (2, 3), (3, 1)):
            with self.subTest(x=x, y=y):
                head = (f'<let name="x" value="{x}"/><let name="y" value="{y}"/>')
                src_a = kernel(head + inner + "<halt/>")
                src_b = kernel(head + sibling + "<halt/>")
                self.assertEqual(compile_html(src_a), compile_html(src_b))
                self.assertEqual(
                    _Interpreter(lower(src_a, target="linux")).run(),
                    _Interpreter(lower(src_b, target="linux")).run())

    def test_elif_alias_works_inside_if(self):
        inner_elif = inner_form(CHOICE, printed("9")).replace("elseif", "elif")
        self.assertEqual(compile_html(kernel('<let name="x" value="2"/>'
                                            + inner_elif + "<halt/>")),
                         compile_html(kernel('<let name="x" value="2"/>'
                                             + inner_form(CHOICE, printed("9"))
                                             + "<halt/>")))

    def test_all_scopes_accept_the_inner_form(self):
        def grade(style) -> str:
            return ('<function name="grade" params="score:u64" returns="u64">'
                    '<let name="r" value="1"/>'
                    + style(GRADE, '<set name="r" value="1"/>')
                    + '<return value="r"/></function>')

        scopes = {
            "onboot": "",
            "repeat": '<repeat times="2">{} </repeat>',
            "for": '<for name="i" from="1" to="2">{} </for>',
            "while": '<while test="x == 1" max="1">{} </while>',
            "function": '<print value="grade(85)"/>',
        }
        bodies = {
            "onboot": lambda style: (
                '<let name="x" value="2"/>' + style(CHOICE, printed("9"))),
            "repeat": lambda style: (
                '<let name="x" value="2"/>'
                + scopes["repeat"].format(style(CHOICE, printed("9")))),
            "for": lambda style: (
                '<let name="x" value="2"/>'
                + scopes["for"].format(style(CHOICE, printed("9")))),
            "while": lambda style: (
                '<let name="x" value="2"/>'
                + scopes["while"].format(style(CHOICE, printed("9")))),
            "function": lambda style: '<print value="grade(85)"/>',
        }
        for name, body in bodies.items():
            with self.subTest(scope=name):
                functions = grade(inner_form) if name == "function" else ""
                funcs_sibling = grade(sibling_form) if name == "function" else ""
                inner = kernel(body(inner_form) + "<halt/>", functions)
                sibling = kernel(body(sibling_form) + "<halt/>", funcs_sibling)
                self.assertEqual(compile_html(inner), compile_html(sibling))

    def test_parser_tree_shape_ignores_inner_marker(self):
        source = kernel('<let name="x" value="2"/>'
                        + inner_form(CHOICE, printed("9")) + "<halt/>")
        parsed = parse(source, target="linux")
        head = parsed.statements[1]
        self.assertEqual(head.tag, "if")
        self.assertEqual([child.tag for child in head.children],
                         ["print", "else"])


class ExecutionTests(unittest.TestCase):
    """Generated C, the N2 machine-code backend and the IR agree at run time."""

    def test_ir_interpreter_follows_every_branch(self):
        for x, expected in ((1, "1\ndone\n"), (2, "2\ndone\n"),
                            (3, "3\ndone\n"), (4, "9\ndone\n")):
            with self.subTest(x=x):
                self.assertEqual(
                    _Interpreter(lower(branch_program(x), target="linux")).run(),
                    expected)

    @unittest.skipUnless(GCC, "host gcc unavailable for the C execution path")
    def test_generated_c_actually_prints_each_branch(self):
        for x, expected in ((1, "1\ndone\n"), (2, "2\ndone\n"),
                            (3, "3\ndone\n"), (4, "9\ndone\n")):
            with self.subTest(x=x), tempfile.TemporaryDirectory() as directory:
                work = Path(directory)
                source = work / "decision.c"
                binary = work / "decision"
                source.write_text(compile_html(branch_program(x),
                                               target="linux"), encoding="utf-8")
                build = subprocess.run([GCC, "-std=c11", "-O0", str(source),
                                        "-o", str(binary)],
                                       capture_output=True, text=True, timeout=60)
                self.assertEqual(build.returncode, 0, build.stderr)
                done = subprocess.run([str(binary)], capture_output=True,
                                      text=True, timeout=10)
                self.assertEqual((done.returncode, done.stdout), (0, expected))

    @unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX,
                         "executes x86-64 Linux machine code")
    def test_n2_machine_code_prints_the_same_bytes_as_the_ir(self):
        for x, expected in ((1, "1\ndone\n"), (2, "2\ndone\n"),
                            (3, "3\ndone\n"), (4, "9\ndone\n")):
            with self.subTest(x=x), tempfile.TemporaryDirectory() as directory:
                done = run_source(branch_program(x), Path(directory))
                self.assertEqual((done.returncode, done.stdout),
                                 (0, expected.encode()))


class RejectionTests(unittest.TestCase):
    def reject(self, body: str, reason: str, code: str | None = None) -> None:
        with self.assertRaisesRegex(CompileError, reason) as caught:
            compile_html(kernel(body))
        if code is not None:
            self.assertEqual(diagnostic_from(caught.exception).code, code)

    def test_statement_after_inner_elseif_or_else_is_refused(self):
        self.reject('<if test="1 == 1"><print>a</print>'
                    '<elseif test="1 == 2"><print>b</print></elseif>'
                    '<print>c</print></if>',
                    r"<elseif> must be the final child of <if>")
        self.reject('<if test="1 == 1"><print>a</print>'
                    '<else><print>b</print></else><print>c</print></if>',
                    r"<else> must be the final child of <if>")

    def test_inner_elseif_after_the_branch_closed_with_else(self):
        self.reject('<if test="1 == 1"><print>a</print>'
                    '<else><print>b</print></else>'
                    '<elseif test="1 == 2"><print>c</print></elseif></if>',
                    r"an <elseif> cannot follow a final <else>", "HK108_CHAIN")
        self.reject('<if test="1 == 1"><print>a</print>'
                    '<elseif test="1 == 2"><print>b</print>'
                    '<else><print>x</print></else></elseif>'
                    '<elseif test="1 == 3"><print>c</print></elseif></if>',
                    r"an <elseif> cannot follow a final <else>", "HK108_CHAIN")

    def test_duplicate_inner_else_is_refused(self):
        self.reject('<if test="1 == 1"><print>a</print><else><print>b</print></else>'
                    '<else><print>c</print></else></if>',
                    r"<if> may contain at most one <else>")
        self.reject('<if test="1 == 1"><print>a</print>'
                    '<elseif test="1 == 2"><print>b</print></elseif>'
                    '<else><print>c</print></else><else><print>d</print></else></if>',
                    r"already ends with <else>", "HK108_CHAIN")

    def test_mixing_inner_clauses_with_an_outer_sibling_branch_is_refused(self):
        for tail in ('<elseif test="1 == 3"><print>c</print></elseif>',
                     "<else><print>c</print></else>"):
            with self.subTest(tail=tail):
                self.reject('<if test="1 == 1"><print>a</print>'
                            '<elseif test="1 == 2"><print>b</print></elseif></if>'
                            + tail,
                            r"do not mix <elseif>/<else> written inside <if> "
                            r"with a sibling <elseif>/<else> after </if>",
                            "HK108_CHAIN")

    def test_mixing_an_inner_else_with_an_outer_sibling_branch_is_refused(self):
        for tail in ('<elseif test="1 == 3"><print>c</print></elseif>',
                     "<else><print>c</print></else>"):
            with self.subTest(tail=tail):
                self.reject('<if test="1 == 1"><print>a</print>'
                            '<else><print>b</print></else></if>' + tail,
                            r"do not mix <elseif>/<else> written inside <if> "
                            r"with a sibling <elseif>/<else> after </if>",
                            "HK108_CHAIN")

    def test_sibling_chain_placement_rules_are_unchanged(self):
        self.reject('<print value="1"/>'
                    '<elseif test="1 == 1"><print value="2"/></elseif>',
                    r"an <elseif> must directly follow an </if>, </elseif> or </elif>",
                    "HK108_CHAIN")
        self.reject('<if test="1 == 2"><print value="1"/></if>'
                    '<elseif test="1 == 3"><print value="2"/></elseif>'
                    '<else><print value="3"/></else>'
                    '<elseif test="1 == 4"><print value="4"/></elseif>',
                    r"an <elseif> cannot follow a final <else>", "HK108_CHAIN")


class FormatterTests(unittest.TestCase):
    def test_inner_elseif_formatting_is_idempotent_and_keeps_nesting(self):
        from scripts import htmlk_fmt

        source = ('<program>\n<main>\n<let name="x" value="2"/>\n'
                  '<if test="x == 1"><print>one</print>'
                  '<elseif test="x == 2"><print>two</print></elseif>'
                  '<else><print>other</print></else></if>\n'
                  '<halt/>\n</main>\n</program>\n')
        result = htmlk_fmt.format_source(source, target="linux")
        self.assertIn('<elseif test="x == 2">', result.text)
        lines = result.text.splitlines()
        if_line = next(line for line in lines if line.strip().startswith("<if "))
        elseif_line = next(line for line in lines
                           if line.strip().startswith("<elseif "))
        indent = lambda line: len(line) - len(line.lstrip())
        self.assertGreater(indent(elseif_line), indent(if_line))
        self.assertEqual(htmlk_fmt.format_source(result.text, target="linux").text,
                         result.text)
        self.assertEqual(compile_html(result.text, target="linux"),
                         compile_html(source, target="linux"))

    def test_inner_elif_alias_spelling_is_preserved(self):
        from scripts import htmlk_fmt

        source = ('<program>\n<main>\n<let name="x" value="2"/>\n'
                  '<if test="x == 1"><print>one</print>'
                  '<elif test="x == 2"><print>two</print></elif></if>\n'
                  '<print>done</print><halt/>\n</main>\n</program>\n')
        result = htmlk_fmt.format_source(source, target="linux")
        self.assertIn("<elif test=", result.text)
        self.assertEqual(htmlk_fmt.format_source(result.text, target="linux").text,
                         result.text)


if __name__ == "__main__":
    unittest.main()
