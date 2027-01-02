"""Agent-facing diagnostics: near-limit headroom, the boolean boundary and the brief.

Issue #104 and docs/AGENT_MEMORY.md record the two first-attempt failures of a
free-tier model writing HTMLK: an array of 101 elements against the limit of 64,
and a comparison stored in a u64 `<let>`. At the time both ended as
`HK100_COMPILE` with no hint, so the model repaired without knowing how much
room was left or what to write instead. These tests pin the fix:

  * the message names the request and the headroom,
  * the hint carries a concrete alternative that this file compiles and runs,
  * `htmlk describe --brief` states the limits before the first attempt.

Nothing here relaxes the language: every pattern is checked by the canonical
compiler, and the brief is a summary of constants the compiler already enforces.
"""
from pathlib import Path
import json
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.diagnostics import brief, check, check_with_c, describe, render_brief  # noqa: E402
from compiler.language import MAX_ARRAY_LENGTH, MAX_LOOP_TIMES, MAX_RUNTIME_STEPS  # noqa: E402
from compiler.native_x86 import compile_source  # noqa: E402

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
CLI = ROOT / "scripts" / "htmlk.py"


def program(body: str, *, root: str = "program") -> str:
    if root == "program":
        return f'<program>\n  <main>\n{body}  </main>\n</program>\n'
    return f'<kernel arch="x86_64">\n  <onboot>\n{body}  </onboot>\n</kernel>\n'


FLAGS_101 = ", ".join(str(value) for value in range(1, 102))


class NearLimitDiagnostics(unittest.TestCase):
    """A rejected near-limit program must say how far over the limit it is."""

    def diagnose(self, source: str) -> dict:
        report = check(source, target="linux", file="agent.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def diagnose_kernel(self, source: str) -> dict:
        """Loop and step limits stay enforced on the kernel target."""
        report = check(source, target="kernel", file="agent.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def test_array_values_over_the_limit_report_the_count_and_a_split(self):
        # Kernel/Ring3 keep 64 elements; Linux accepts this list.
        diagnostic = self.diagnose_kernel(program(
            f'    <array name="flags" values="{FLAGS_101}"/>\n'
            '    <print value="flags[0]"/>\n    <halt/>\n', root="kernel"))
        self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
        self.assertIn(f"(this list has {len(FLAGS_101.split(','))})", diagnostic["message"])
        self.assertIn(f"{len(FLAGS_101.split(','))} requested", diagnostic["hint"])
        self.assertIn(f"{len(FLAGS_101.split(',')) - MAX_ARRAY_LENGTH} over the "
                      f"{MAX_ARRAY_LENGTH} limit", diagnostic["hint"])
        self.assertIn("flags[b / 64]", diagnostic["hint"])

    def test_array_length_over_the_limit_reports_the_request(self):
        diagnostic = self.diagnose(program(
            '<array name="a" type="u64" length="134217729"/>\n'
            '    <print value="a[0]"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
        self.assertIn("got '134217729'", diagnostic["message"])
        self.assertIn("1 over the 134217728 limit", diagnostic["hint"])
        bounded = self.diagnose_kernel(program(
            '<array name="a" type="u64" length="101"/>\n'
            '    <print value="a[0]"/>\n    <halt/>\n', root="kernel"))
        self.assertEqual(bounded["code"], "HK301_BOUNDS")
        self.assertIn("37 over the 64 limit", bounded["hint"])

    def test_for_range_over_the_limit_reports_span_and_headroom(self):
        diagnostic = self.diagnose_kernel(program(
            '<for name="i" from="2" to="100"><print value="i"/></for>\n    <halt/>\n',
            root="kernel"))
        self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
        self.assertIn("from=2 to=100 spans 99", diagnostic["message"])
        self.assertIn("35 over the limit", diagnostic["message"])
        self.assertIn('from="0" to="63"', diagnostic["hint"])

    def test_while_and_repeat_over_the_limit_report_the_count(self):
        for tag, attribute in (("while", 'test="1 == 1" max="100"'), ("repeat", 'times="100"')):
            with self.subTest(tag=tag):
                diagnostic = self.diagnose_kernel(program(
                    f"<{tag} {attribute}><print value=\"1\"/></{tag}>\n    <halt/>\n",
                    root="kernel"))
                self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
                self.assertIn("(got 100)", diagnostic["message"])
                self.assertIn("64", diagnostic["hint"])
                # The Linux target lifts the 64-iteration cap for the same source.
                self.assertTrue(check(program(
                    f"<{tag} {attribute}><print value=\"1\"/></{tag}>\n    <halt/>\n"),
                    target="linux", file="agent.html")["ok"])

    def test_literal_index_out_of_bounds_lists_the_valid_range(self):
        diagnostic = self.diagnose(program(
            '<array name="a" type="u64" length="4"/>\n'
            '    <print value="a[9]"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
        self.assertIn("(valid indexes are 0..3)", diagnostic["message"])
        self.assertIn("a[3]", diagnostic["hint"])

    def test_estimated_work_reports_the_worst_case(self):
        body = ('<repeat times="64"><repeat times="64">'
                + '<set name="step" value="step + 1"/>' * 5
                + '</repeat></repeat>\n')
        body_text = ('<let name="step" value="0"/>\n' + body
                     + '    <print value="step"/>\n    <halt/>\n')
        diagnostic = self.diagnose_kernel(program(body_text, root="kernel"))
        self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
        self.assertIn("estimated work exceeds", diagnostic["message"])
        self.assertIn(f"{MAX_RUNTIME_STEPS} steps", diagnostic["message"])
        self.assertIn("worst case", diagnostic["message"])
        # Linux lifts the 20,000-step budget: the same source is accepted.
        self.assertTrue(check(program(body_text), target="linux", file="agent.html")["ok"])


class BooleanBoundaryDiagnostics(unittest.TestCase):
    """#104's second failure: a comparison is a condition, not a number."""

    def diagnose(self, source: str) -> dict:
        report = check(source, target="linux", file="agent.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def test_comparison_in_a_let_explains_the_numeric_flag_recipe(self):
        diagnostic = self.diagnose(program(
            '<let name="p" value="7 &gt; 3"/>\n    <print value="p"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("expected number expression, got boolean", diagnostic["message"])
        hint = diagnostic["hint"]
        self.assertIn("condition, not a number", hint)
        self.assertIn('<let name="flag" value="0"/>', hint)
        self.assertIn('<set name="flag" value="1"/>', hint)

    def test_number_as_a_condition_asks_for_a_comparison(self):
        diagnostic = self.diagnose(program(
            '<if test="42"><print value="1"/></if>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("expected boolean expression, got number", diagnostic["message"])
        self.assertIn('test="n != 0"', diagnostic["hint"])

    def test_print_with_child_text_gets_a_concrete_alternative(self):
        diagnostic = self.diagnose(program(
            '<print value="0">0</print>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK105_TEXT")
        self.assertIn("cannot contain text", diagnostic["message"])
        self.assertIn('<print value="x"/>', diagnostic["hint"])

    def test_a_list_of_values_in_one_print_shows_the_split(self):
        diagnostic = self.diagnose(program(
            '<print value="1 1 2 3 5"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK201_EXPR")
        self.assertIn("One <print> prints one number", diagnostic["hint"])
        self.assertIn('<print value="1"/><print value="2"/>', diagnostic["hint"])

    def test_indexed_write_names_store(self):
        diagnostic = self.diagnose(program(
            '<array name="flags" type="u64" length="2"/>\n'
            '    <set name="flags[1]" value="1"/>\n'
            '    <print value="flags[1]"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertIn('<store name="a" index="i"', diagnostic["hint"])


class BriefSheet(unittest.TestCase):
    """`htmlk describe --brief` must state what the compiler enforces."""

    def setUp(self):
        self.sheet = brief()
        self.text = render_brief(self.sheet)

    def test_limits_match_the_compiler_constants(self):
        limits = self.sheet["limits"]
        self.assertEqual(limits["array_elements"], MAX_ARRAY_LENGTH)
        self.assertEqual(limits["loop_iterations"], MAX_LOOP_TIMES)
        self.assertEqual(limits["estimated_steps"], MAX_RUNTIME_STEPS)
        for value in (MAX_ARRAY_LENGTH, MAX_LOOP_TIMES, MAX_RUNTIME_STEPS):
            self.assertIn(str(value), self.text)

    def test_the_sheet_stays_short_enough_to_read_first(self):
        # Four patterns now (array/for, flag, bitset, function helper); the
        # cap keeps the sheet to roughly one screen instead of a guide.
        self.assertLessEqual(len(self.text.splitlines()), 80)
        self.assertIn("before the first attempt", self.text)
        self.assertIn("condition, not a number", self.text)

    def test_ring3_limit_wording_names_the_timed_and_untimed_profiles(self):
        # Owner decision 2026-12-31 (#493): the 64-iteration loop cap, 20000-step
        # budget and 16384-byte output cap apply only on the kernel and untimed
        # bounded Ring3 (browser /live/ guest, --user-untimed-bounded images);
        # default timed Ring3 and Linux lift them. The brief used to say all of
        # Ring3 was capped and only Linux was lifted.
        self.assertNotIn("Kernel/Ring3 only", self.text)
        self.assertNotIn("; Linux accepts up to", self.text)
        self.assertNotIn("kernel/user keep", self.text)
        loops = next(line for line in self.text.splitlines()
                     if line.startswith("  loops "))
        self.assertIn("64 iterations", loops)
        self.assertIn("on Kernel and untimed bounded Ring3", loops)
        self.assertIn("Linux and default timed Ring3 accept up to", loops)
        program_line = next(line for line in self.text.splitlines()
                            if line.startswith("  program "))
        self.assertIn("Kernel and untimed bounded Ring3 only", program_line)
        self.assertIn("lifted on Linux and default timed Ring3", program_line)
        note = next(note for note in self.sheet["numbers"]
                    if "lift the loop, step" in note)
        self.assertIn("Linux and default timed Ring3 (target user) lift", note)
        self.assertIn("--user-untimed-bounded", note)

    def test_ring3_limit_wording_matches_the_compiler_boundaries(self):
        # Ground the wording in compiler behavior: a 200-iteration loop and an
        # unbounded <while> compile on default timed Ring3 and Linux, while the
        # kernel and the untimed bounded Ring3 profile refuse them.
        line = "<print>" + "A" * 90 + "</print>"
        for_loop = ('<program><main>'
                    f'<for name="i" from="1" to="200">{line}</for>'
                    '<print value="1"/><halt/></main></program>')
        while_loop = ('<program><main><let name="n" value="0"/>'
                      f'<while test="n &lt; 3"><set name="n" value="n + 1"/>{line}</while>'
                      '<print value="1"/><halt/></main></program>')
        for source, untimed_reason in ((for_loop, "64 iterations"),
                                       (while_loop, "missing=['max']")):
            with self.subTest(source=source[:60]):
                self.assertTrue(check(source, target="user", file="ring3.html")["ok"])
                self.assertTrue(check(source, target="linux", file="ring3.html")["ok"])
                self.assertFalse(check(source, target="kernel", file="ring3.html")["ok"])
                untimed, _ = check_with_c(source, target="user", file="ring3.html",
                                          untimed=True)
                self.assertFalse(untimed["ok"])
                self.assertIn(untimed_reason, untimed["diagnostics"][0]["message"])

    def test_every_pattern_compiles(self):
        for pattern in self.sheet["patterns"]:
            with self.subTest(pattern=pattern["name"]):
                report = check(pattern["source"], target="linux", file="brief.html")
                self.assertTrue(report["ok"], report["diagnostics"])

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on linux x86-64 only")
    def test_every_pattern_prints_its_recorded_output(self):
        for pattern in self.sheet["patterns"]:
            with self.subTest(pattern=pattern["name"]):
                with tempfile.TemporaryDirectory(prefix="htmlk-brief-") as directory:
                    binary = Path(directory) / "program"
                    compile_source(pattern["source"]).write(binary)
                    executed = subprocess.run([str(binary)], capture_output=True, timeout=10)
                self.assertEqual(executed.returncode, 0, executed.stderr)
                self.assertEqual(executed.stdout.decode(), pattern["expected_stdout"])

    def test_cli_prints_text_and_json(self):
        text = subprocess.run([sys.executable, str(CLI), "describe", "--brief"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("HTMLK brief", text.stdout)
        as_json = subprocess.run([sys.executable, str(CLI), "describe", "--brief", "--json"],
                                 capture_output=True, text=True, timeout=120)
        self.assertEqual(as_json.returncode, 0, as_json.stderr)
        self.assertEqual(json.loads(as_json.stdout)["schema_version"], 1)


class ExistingHintsAreKept(unittest.TestCase):
    """The generic hints other catalog entries record must not drift."""

    def test_unknown_tag_still_suggests_a_close_tag(self):
        report = check(program("<print value=\"1\"/>\n    <pint value=\"2\"/>\n    <halt/>\n"),
                       target="linux", file="agent.html")
        diagnostic = report["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertIn("Did you mean", diagnostic["hint"])

    def test_output_budget_keeps_its_catalog_hint(self):
        source = program(
            "<print>" + "A" * 4095 + "</print><print>" + "B" * 4095 + "</print>"
            "<print>" + "C" * 4095 + "</print><print>" + "D" * 4096 + "</print>\n    <halt/>\n")
        diagnostic = check(source, target="kernel", file="agent.html")["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
        self.assertEqual(diagnostic["hint"],
                         "Reduce input size, nesting, loop count, or static output budget.")


class RepairHintDiagnostics(unittest.TestCase):
    """PR-M3: the last two hint gaps — a misspelled function and a struct argument.

    The message text is unchanged (scripts/eval_language_comparison.py keys on
    the `undefined function ` prefix); the hint carries the repair and each
    hinted repair compiles here with the same compiler.
    """

    POINT = ('<struct name="Point"><field name="x" type="u64"/>'
             '<field name="y" type="u64"/></struct>')

    def diagnose(self, source: str) -> dict:
        report = check(source, target="linux", file="agent.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def test_misspelled_function_call_suggests_the_declared_function(self):
        source = ('<program>\n'
                  '  <function name="double" params="x:u64" returns="u64">\n'
                  '    <return value="x * 2"/>\n'
                  '  </function>\n'
                  '  <main>\n    <print value="doubel(2)"/>\n    <halt/>\n'
                  '  </main>\n'
                  '</program>\n')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(diagnostic["message"], "undefined function 'doubel'")
        self.assertEqual(
            diagnostic["hint"],
            "Did you mean 'double'? Declare it with "
            "<function name=\"double\" params=\"x:u64\" returns=\"u64\"> at the "
            "document root.")
        fixed = source.replace("doubel(2)", "double(2)")
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_unknown_function_without_a_close_name_names_the_declaration_form(self):
        diagnostic = self.diagnose(program(
            '    <print value="totally_other(2)"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(diagnostic["message"], "undefined function 'totally_other'")
        self.assertNotIn("Did you mean", diagnostic["hint"])
        self.assertIn('<function name="totally_other" params="x:u64" returns="u64">',
                      diagnostic["hint"])
        self.assertIn("at the document root", diagnostic["hint"])
        self.assertIn('<import path="./lib.html"/>', diagnostic["hint"])
        # The hinted declaration shape compiles at the document root.
        fixed = ('<program>\n'
                 '  <function name="totally_other" params="x:u64" returns="u64">\n'
                 '    <return value="x"/>\n'
                 '  </function>\n'
                 '  <main>\n    <print value="totally_other(2)"/>\n    <halt/>\n'
                 '  </main>\n'
                 '</program>\n')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_struct_argument_wrong_variable_offers_the_whole_struct_copy(self):
        source = ('<program>\n'
                  '  ' + self.POINT + '\n'
                  '  <function name="f" params="p:Point" returns="u64">\n'
                  '    <return value="p.x"/>\n'
                  '  </function>\n'
                  '  <main>\n    <let name="a" value="3"/>\n'
                  '    <print value="f(a)"/>\n    <halt/>\n'
                  '  </main>\n'
                  '</program>\n')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(
            diagnostic["message"],
            "function 'f' parameter 'p' requires struct Point; pass a Point variable")
        self.assertEqual(
            diagnostic["hint"],
            "Pass a Point variable, or copy a whole struct value with "
            "<let name=\"q\" type=\"Point\" value=\"p\"/>.")
        # The hinted copy shape compiles and passes a whole struct value.
        fixed = ('<program>\n'
                 '  ' + self.POINT + '\n'
                 '  <function name="f" params="p:Point" returns="u64">\n'
                 '    <return value="p.x"/>\n'
                 '  </function>\n'
                 '  <main>\n    <let name="p" type="Point"/>\n'
                 '    <set name="p.x" value="3"/>\n'
                 '    <let name="q" type="Point" value="p"/>\n'
                 '    <print value="f(q)"/>\n    <halt/>\n'
                 '  </main>\n'
                 '</program>\n')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_struct_argument_member_access_asks_for_the_whole_value(self):
        source = ('<program>\n'
                  '  ' + self.POINT + '\n'
                  '  <function name="f" params="p:Point" returns="u64">\n'
                  '    <return value="p.x"/>\n'
                  '  </function>\n'
                  '  <main>\n    <let name="a" type="Point"/>\n'
                  '    <print value="f(a.x)"/>\n    <halt/>\n'
                  '  </main>\n'
                  '</program>\n')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertIn("that member is u64, not a whole Point value",
                      diagnostic["message"])
        self.assertEqual(
            diagnostic["hint"],
            "Pass a Point variable, or copy a whole struct value with "
            "<let name=\"q\" type=\"Point\" value=\"p\"/>.")
        fixed = source.replace("f(a.x)", "f(a)")
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_struct_argument_expression_says_a_variable_not_a_number(self):
        diagnostic = self.diagnose('<program>\n'
            '  ' + self.POINT + '\n'
            '  <function name="f" params="p:Point" returns="u64">\n'
            '    <return value="p.x"/>\n'
            '  </function>\n'
            '  <main>\n    <print value="f(1 + 2)"/>\n    <halt/>\n'
            '  </main>\n'
            '</program>\n')
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(
            diagnostic["message"],
            "function 'f' parameter 'p' takes a struct Point value; pass a Point variable")
        self.assertIn("Pass a Point variable, not a number or expression",
                      diagnostic["hint"])
        self.assertIn('<let name="p" type="Point"/>', diagnostic["hint"])
        fixed = ('<program>\n'
                 '  ' + self.POINT + '\n'
                 '  <function name="f" params="p:Point" returns="u64">\n'
                 '    <return value="p.x"/>\n'
                 '  </function>\n'
                 '  <main>\n    <let name="p" type="Point"/>\n'
                 '    <print value="f(p)"/>\n    <halt/>\n'
                 '  </main>\n'
                 '</program>\n')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])


class HaltCapabilityNotes(unittest.TestCase):
    """#624: Linux early/runtime <halt> vs literal-only Ring3/browser/kernel."""

    def test_halt_capability_distinguishes_linux_from_literal_only_targets(self):
        halt = describe()["capabilities"]["halt_code"]
        self.assertEqual(halt["targets"], ["linux", "user"])
        self.assertEqual(halt["range"], "0..255")
        for block in ("if", "else", "while", "repeat", "for", "switch",
                      "function"):
            self.assertIn(block, halt["linux_early_in"])
        self.assertEqual(halt["linux_expression_type"], "u64")
        self.assertIn("v & 0xFF", halt["linux_expression_exit"])
        self.assertEqual(halt["linux_constant_out_of_range"], "compile error")
        self.assertEqual(halt["literals_only_targets"], ["user", "browser"])
        self.assertIn("final top-level", halt["literals_only_position"])

    def test_halt_notes_brief_and_llms_follow_the_capability(self):
        halt = describe()["capabilities"]["halt_code"]
        notes = " ".join(describe()["notes"])
        for expected in (halt["linux_expression_type"],
                         halt["linux_expression_exit"],
                         halt["linux_constant_out_of_range"],
                         "HK101_TAG", "HK211_TARGET"):
            self.assertIn(expected, notes)
        brief_text = render_brief(brief())
        for expected in (halt["linux_expression_exit"],
                         halt["linux_constant_out_of_range"]):
            self.assertIn(expected, brief_text)
        summary = (ROOT / "site" / "llms.txt").read_text(encoding="utf-8")
        halt_line = next(line for line in summary.splitlines()
                         if line.startswith("- `<halt code"))
        for expected in (halt["linux_expression_exit"],
                         halt["linux_constant_out_of_range"],
                         halt["literals_only_position"]):
            self.assertIn(expected, halt_line)

    def test_wording_matches_compiler_boundaries(self):
        nested = ('<program><main><print value="1"/>'
                  '<if test="1 == 1"><halt code="2"/></if>'
                  '<halt/></main></program>')
        runtime = ('<program><main><let name="e" value="44"/>'
                   '<print value="1"/><halt code="e"/></main></program>')
        self.assertTrue(check(nested, target="linux", file="halt.html")["ok"])
        self.assertTrue(check(runtime, target="linux", file="halt.html")["ok"])
        user_nested = check(nested, target="user", file="halt.html")
        self.assertFalse(user_nested["ok"])
        self.assertEqual(user_nested["diagnostics"][0]["code"], "HK101_TAG")
        user_runtime = check(runtime, target="user", file="halt.html")
        self.assertFalse(user_runtime["ok"])
        self.assertEqual(user_runtime["diagnostics"][0]["code"], "HK100_COMPILE")
        kernel_code = check('<kernel><onboot><print value="1"/>'
                            '<halt code="3"/></onboot></kernel>',
                            target="kernel", file="halt.html")
        self.assertFalse(kernel_code["ok"])
        self.assertEqual(kernel_code["diagnostics"][0]["code"], "HK211_TARGET")
        for source in ('<program><main><print value="1"/>'
                       '<halt code="256"/></main></program>',
                       '<program><main><print value="1"/>'
                       '<halt code="200 + 100"/></main></program>'):
            constant = check(source, target="linux", file="halt.html")
            self.assertFalse(constant["ok"])
            self.assertEqual(constant["diagnostics"][0]["code"], "HK100_COMPILE")


if __name__ == "__main__":
    unittest.main()
