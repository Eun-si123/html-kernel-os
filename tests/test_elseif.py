"""M2-UX20 flat branch chains: <elseif>/<elif> and the chain-closing <else>.

What this proves
----------------
* A chain is *surface syntax only*: the parser lowers
  ``<if>…</if><elseif test="…">…</elseif><else>…</else>`` into the same
  statement tree as the hand-nested ``<if>…<else><if>…</else></if>`` form, so the
  generated C is byte-identical for every target and the typed IR matches.
* Both execution paths agree with that tree: generated C on a real host CPU
  (Linux) and the direct x86-64 backend's machine code print the same bytes.
* Placement is refused deterministically: <elseif> with no <if>/<elseif> before
  it, <elseif> after the chain's final <else>, a second statement-level <else>,
  and a top-level <else> with no chain to close. Nested <else> inside <if>
  keeps its original meaning, so existing sources are unchanged.
* A chain keeps every existing static bound: the work/output budget counts the
  *largest* branch, not the sum, and each branch costs one node and one open
  element rather than two, so a long chain is not a nesting-depth problem.

What this does NOT prove
------------------------
Nothing here boots a kernel or runs Ring3: the Linux execution below is a host
process. The QEMU/Ring3 evidence for the same lowering is the kernel object
corpus in ``tests/test_native_kernel.py`` plus the QEMU scripts CI boots. No
human or model usability claim is made.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler.diagnostics import describe
from compiler.htmlk import CompileError, compile_html
from compiler.ir import IfIR, lower
from compiler.language import MAX_OUTPUT_BYTES

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "elseif-kernel.html"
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


def chain(pairs: list[tuple[str, str]], final_body: str) -> str:
    """One flat chain: <if>, then an <elseif> per extra test, then one <else>."""
    (first_test, first_body), *rest = pairs
    parts = [f'<if test="{first_test}">{first_body}</if>']
    for test, body in rest:
        parts.append(f'<elseif test="{test}">{body}</elseif>')
    parts.append(f"<else>{final_body}</else>")
    return "".join(parts)


def nested(pairs: list[tuple[str, str]], final_body: str) -> str:
    """The same decision written with <else><if> nesting, one level per branch."""

    def build(remaining: list[tuple[str, str]]) -> str:
        test, body = remaining[0]
        if len(remaining) == 1:
            return (f'<if test="{test}">{body}'
                    f"<else>{final_body}</else></if>")
        return (f'<if test="{test}">{body}'
                f"<else>{build(remaining[1:])}</else></if>")

    return build(pairs)


def printed(value: str) -> str:
    return f'<print value="{value}"/>'


SCORE = [("score &gt;= 90", printed("4")), ("score &gt;= 80", printed("3")),
         ("score &gt;= 70", printed("2"))]
GRADE = [("score &gt;= 90", '<set name="r" value="4"/>'),
         ("score &gt;= 80", '<set name="r" value="3"/>'),
         ("score &gt;= 70", '<set name="r" value="2"/>')]


def grade(style) -> str:
    """A function whose whole body is one branch decision (no <print> there)."""
    return ('<function name="grade" params="score:u64" returns="u64">'
            '<let name="r" value="1"/>'
            f'{style()}<return value="r"/></function>')


class EquivalenceTests(unittest.TestCase):
    """A chain must be indistinguishable from the nesting it replaces."""

    def test_generated_c_is_byte_identical_for_every_target(self):
        for target in ("kernel", "linux", "user"):
            with self.subTest(target=target):
                program = ('<program><let name="score" value="85"/>'
                           '{body}<print value="0"/><halt/></program>').format
                flat = (('<let name="score" value="85"/>{body}<halt/>').format(
                    body=chain(SCORE, printed("1"))) if target == "kernel" else
                    program(body=chain(SCORE, printed("1"))))
                hand = (('<let name="score" value="85"/>{body}<halt/>').format(
                    body=nested(SCORE, printed("1"))) if target == "kernel" else
                    program(body=nested(SCORE, printed("1"))))
                if target == "kernel":
                    flat, hand = kernel(flat), kernel(hand)
                self.assertEqual(compile_html(flat, target=target),
                                 compile_html(hand, target=target))

    def test_elif_alias_lowers_exactly_like_elseif(self):
        flat = kernel('<let name="x" value="2"/>'
                      '<if test="x == 1"><print value="1"/></if>'
                      '<elif test="x == 2"><print value="2"/></elif>'
                      '<else><print value="3"/></else><halt/>')
        canonical = flat.replace("elif", "elseif")
        self.assertEqual(compile_html(flat), compile_html(canonical))

    def test_chain_inside_function_and_loop_matches_nesting(self):
        flat = kernel(
            '<print value="grade(75)"/><print value="grade(95)"/>'
            '<repeat times="2">'
            '<if test="1 == 1"><print value="7"/></if>'
            '<elseif test="2 == 2"><print value="8"/></elseif>'
            '<else><print value="9"/></else></repeat><halt/>',
            grade(lambda: chain(GRADE, '<set name="r" value="1"/>')))
        hand = kernel(
            '<print value="grade(75)"/><print value="grade(95)"/>'
            '<repeat times="2">'
            '<if test="1 == 1"><print value="7"/>'
            '<else><if test="2 == 2"><print value="8"/>'
            '<else><print value="9"/></else></if></else></if></repeat><halt/>',
            grade(lambda: nested(GRADE, '<set name="r" value="1"/>')))
        self.assertEqual(compile_html(flat), compile_html(hand))

    def test_typed_ir_lowers_a_chain_to_the_nested_if_tree(self):
        program = lower(kernel('<let name="x" value="2"/>'
                               '<if test="x == 1"><print value="1"/></if>'
                               '<elseif test="x == 2"><print value="2"/></elseif>'
                               '<else><print value="3"/></else><halt/>'),
                        target="linux")
        head = program.entry[1]
        self.assertIsInstance(head, IfIR)
        self.assertEqual(len(head.body), 1)
        branch, = head.alternative
        self.assertIsInstance(branch, IfIR)           # no second conditional node
        self.assertEqual(len(branch.alternative), 1)  # the chain's <else> body
        self.assertEqual(branch.alternative[0].value.type.value, "u64")

    def test_ir_evaluation_matches_the_hand_nested_program(self):
        flat = kernel('<let name="score" value="75"/>'
                      f'{chain(SCORE, printed("1"))}<print value="0"/><halt/>')
        hand = kernel('<let name="score" value="75"/>'
                      f'{nested(SCORE, printed("1"))}<print value="0"/><halt/>')
        self.assertEqual(_Interpreter(lower(flat, target="linux")).run(),
                         _Interpreter(lower(hand, target="linux")).run())
        self.assertEqual(_Interpreter(lower(flat, target="linux")).run(), "2\n0\n")


class ExampleTests(unittest.TestCase):
    def test_shipped_example_compiles_with_one_else_per_branch(self):
        c = compile_html(EXAMPLE.read_text(encoding="utf-8"))
        # four chain/final <else> bodies plus the nested <else> in mode == 2
        self.assertEqual(c.count("} else {"), 8)
        self.assertIn("0x63, 0x68, 0x61, 0x69, 0x6e", c)  # "chain" text bytes

    @unittest.skipUnless(GCC, "host gcc unavailable for the C execution path")
    def test_example_runs_on_the_generated_c_path(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            source = work / "example.c"
            binary = work / "example"
            source.write_text(
                compile_html(EXAMPLE.read_text(encoding="utf-8"), target="linux"),
                encoding="utf-8")
            build = subprocess.run([GCC, "-std=c11", "-O0", str(source),
                                    "-o", str(binary)],
                                   capture_output=True, text=True, timeout=60)
            self.assertEqual(build.returncode, 0, build.stderr)
            done = subprocess.run([str(binary)], capture_output=True, text=True,
                                  timeout=10)
            self.assertEqual((done.returncode, done.stdout),
                             (0, "Flat branch chains!\nchain PASS\n4\n3\n2\n1\n22\n"))


class RunTests(unittest.TestCase):
    """The two real code paths must agree for a chain, not just on paper."""

    def test_native_machine_code_matches_the_c_path_output(self):
        flat = kernel('<let name="score" value="85"/>'
                      f'{chain(SCORE, printed("1"))}<halt/>')
        hand = kernel('<let name="score" value="85"/>'
                      f'{nested(SCORE, printed("1"))}<halt/>')
        expected = _Interpreter(lower(flat, target="linux")).run()
        self.assertEqual(expected, "3\n")
        self.assertEqual(_Interpreter(lower(hand, target="linux")).run(), expected)
        if not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("executes x86-64 Linux machine code")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            flat_run = run_source(flat, work)
            hand_run = run_source(hand, work)
            self.assertEqual((flat_run.returncode, flat_run.stdout),
                             (0, expected.encode()))
            self.assertEqual(hand_run.stdout, flat_run.stdout)


class RejectionTests(unittest.TestCase):
    def reject(self, body: str, reason: str, functions: str = "") -> None:
        with self.assertRaisesRegex(CompileError, reason):
            compile_html(kernel(body, functions))

    def test_elseif_without_a_preceding_branch(self):
        self.reject('<print value="1"/>'
                    '<elseif test="1 == 1"><print value="2"/></elseif>',
                    r"an <elseif> must directly follow an </if>, </elseif> or </elif>")
        self.reject('<elseif test="1 == 1"><print value="2"/></elseif>',
                    r"an <elseif> must directly follow")
        self.reject('<print value="1"/><elif test="1 == 1"><print value="2"/></elif>',
                    r"an <elif> must directly follow")

    def test_elseif_after_the_chain_closed_with_else(self):
        self.reject('<if test="1 == 2"><print value="1"/></if>'
                    '<elseif test="1 == 3"><print value="2"/></elseif>'
                    '<else><print value="3"/></else>'
                    '<elseif test="1 == 4"><print value="4"/></elseif>',
                    r"an <elseif> cannot follow a final <else>")

    def test_second_statement_level_else(self):
        self.reject('<if test="1 == 2"><print value="1"/></if>'
                    '<elseif test="1 == 3"><print value="2"/></elseif>'
                    '<else><print value="3"/></else><else><print value="4"/></else>',
                    r"already ends with <else>")

    def test_top_level_else_needs_a_branch_before_it(self):
        self.reject('<else><print value="1"/></else>',
                    r"a top-level <else> must directly follow an </if>, </elseif>")
        self.reject('<print value="1"/><else><print value="2"/></else>',
                    r"a top-level <else> must directly follow an </if>, </elseif>")
        self.reject('<repeat times="1"><else><print value="2"/></else></repeat>',
                    r"a top-level <else> must directly follow an </if>, </elseif>")

    def test_a_plain_two_way_branch_is_accepted_flat_or_nested(self):
        flat = kernel('<let name="x" value="1"/><if test="x == 2">'
                      '<print value="1"/></if><else><print value="2"/></else><halt/>')
        nested = kernel('<let name="x" value="1"/><if test="x == 2">'
                        '<print value="1"/><else><print value="2"/></else></if>'
                        '<halt/>')
        self.assertEqual(compile_html(flat), compile_html(nested))
        self.assertIn("} else {", compile_html(flat))

    def test_elseif_attributes_and_children_are_validated(self):
        self.reject('<if test="1 == 1"><print value="1"/></if>'
                    '<elseif><print value="2"/></elseif>',
                    r"invalid attributes on <elseif>")
        self.reject('<if test="1 == 1"><print value="1"/></if>'
                    '<elseif test="1 == 2" extra="1"><print value="2"/></elseif>',
                    r"invalid attributes on <elseif>")
        self.reject('<if test="1 == 1"><print value="1"/></if>'
                    '<elseif test="1 == 2">loose text</elseif>',
                    r"text is only allowed inside <print>")
        self.reject('<if test="1 == 1"><print value="1"/></if>'
                    '<elseif test="1 == 2"><print value="2"/>'
                    '<else><print value="3"/></else><else><print value="4"/></else>'
                    '</elseif>',
                    r"<elseif> may contain at most one <else>")

    def test_nested_else_inside_if_keeps_its_original_meaning(self):
        c = compile_html(kernel('<let name="x" value="1"/>'
                                '<if test="x == 1"><print value="1"/>'
                                '<else><print value="2"/></else></if><halt/>'))
        self.assertIn("} else {", c)

    def test_chain_does_not_spend_nesting_depth(self):
        branches = "".join(f'<elseif test="x == {i}"><print value="{i}"/></elseif>'
                           for i in range(1, 12))
        flat = kernel(f'<let name="x" value="3"/><if test="x == 0">'
                      f'<print value="0"/></if>{branches}'
                      '<else><print value="99"/></else><halt/>')
        self.assertIn("} else {", compile_html(flat))
        hand = ""
        for i in range(11, 0, -1):
            hand = (f'<if test="x == {i}"><print value="{i}"/><else>{hand}</else>'
                    '</if>')
        deep = kernel(f'<let name="x" value="3"/><if test="x == 0">'
                      f'<print value="0"/><else>{hand}</else></if><halt/>')
        with self.assertRaisesRegex(CompileError,
                                    r"source contains too many nodes or deeply "
                                    r"nested elements"):
            compile_html(deep)

    def test_output_budget_uses_the_largest_branch_not_the_sum(self):
        text = "A" * 4095
        branch = f'<print>{text}</print>'
        flat = kernel(f'<let name="x" value="1"/><if test="x == 0">{branch}</if>'
                      f'<elseif test="x == 1">{branch}</elseif>'
                      f'<elseif test="x == 2">{branch}</elseif>'
                      f'<elseif test="x == 3">{branch}</elseif>'
                      f'<elseif test="x == 4">{branch}</elseif>{branch}<halt/>')
        # Five exclusive branches of 4096 bytes each are still one worst path.
        self.assertGreater(5 * 4096, MAX_OUTPUT_BYTES)
        self.assertIn("0x41", compile_html(flat))
        too_much = kernel(f'{branch}{branch}{branch}{branch}{branch}<halt/>')
        with self.assertRaisesRegex(CompileError, r"estimated output exceeds"):
            compile_html(too_much)

    def test_ring3_chain_keeps_the_report_budget(self):
        source = ('<program><main><let name="x" value="2"/>'
                  '<if test="x == 1"><print value="1"/></if>'
                  '<elseif test="x == 2"><print value="2"/></elseif>'
                  '<else><print value="3"/></else>'
                  '<print>done</print><halt/></main></program>')
        self.assertIn("htmlk_user_call(UINT64_C(2)",
                      compile_html(source, target="user"))


class ToolingTests(unittest.TestCase):
    def test_grammar_metadata_exposes_the_chain(self):
        tags = describe()["tags"]
        self.assertIn("elseif", tags)
        self.assertNotIn("elif", tags)  # an alias, not a second tag
        self.assertEqual(tags["elseif"]["attributes"], ["test"])
        self.assertEqual(tags["elseif"]["required_attributes"], ["test"])
        self.assertEqual(tags["elseif"]["parents"], tags["if"]["parents"])

    def test_formatter_preserves_both_spellings_and_is_idempotent(self):
        from scripts import htmlk_fmt

        source = ('<program>\n<main>\n<let name="x" value="1"/>\n'
                  '<if test="x == 1"><print value="1"/>\n</if>\n'
                  '<elif test="x == 2"><print value="2"/>\n</elif>\n'
                  '<else><print value="3"/></else>\n<halt/>\n</main>\n</program>\n')
        result = htmlk_fmt.format_source(source, target="linux")
        self.assertIn("<elif test=", result.text)
        self.assertEqual(htmlk_fmt.format_source(result.text, target="linux").text,
                         result.text)

    def test_both_spellings_map_to_the_chain_code(self):
        from compiler.diagnostics import diagnostic_from

        for spelling in ("elseif", "elif"):
            source = ('<program><main><print value="1"/>'
                      f'<{spelling} test="1 == 1"><print value="2"/></{spelling}>'
                      '<halt/></main></program>')
            with self.assertRaises(CompileError) as caught:
                compile_html(source, target="linux")
            diagnostic = diagnostic_from(caught.exception)
            self.assertEqual(diagnostic.code, "HK108_CHAIN", spelling)
            self.assertTrue(diagnostic.hint and "elseif" in diagnostic.hint, spelling)

    def test_cli_json_reports_the_chain_code_and_position(self):
        source = ('<program>\n  <main>\n    <print value="1"/>\n'
                  '    <elseif test="1 == 1">\n      <print value="2"/>\n'
                  '    </elseif>\n    <halt/>\n  </main>\n</program>\n')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chain.html"
            path.write_text(source, encoding="utf-8")
            done = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "htmlk_check.py"),
                 str(path), "--target", "linux", "--json"],
                capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1, done.stderr)
        diagnostic, = json.loads(done.stdout)["diagnostics"]
        self.assertEqual(diagnostic["code"], "HK108_CHAIN")
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (4, 5))
        self.assertIn("elseif", diagnostic["hint"])


if __name__ == "__main__":
    unittest.main()
