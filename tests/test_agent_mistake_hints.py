"""Agent-mistake hint repairs from the 2027-01-03 hint-quality audit.

reports/htmlk-agent-mistakes-audit-20270103.md replayed 69 realistic agent and
human mistakes (62 rejected + 7 allowed controls) through the canonical
checker and graded each message + hint pair: 46 Pass, 9 Vague, 1 Missing and
6 Misleading. The 16 non-Pass snippets were fixed in the presentation layer
only (``compiler/hint_rules.py``, ``compiler/diagnostics.py``,
``compiler/modules.py``); message text, codes, the accept/reject set and
``describe()`` stay as they were.

Each class below pins one bundle of repairs:

  * target-aware early ``<halt/>`` and kernel ``<halt code=...>`` hints,
  * wrong-parent hints that name the real move (``<return>``, ``<function>``)
    and the unquoted attribute value that swallowed the next tag,
  * ``<elif>`` / ``<else if>`` / C-style ``<for>`` attribute hints, keeping
    ``Did you mean`` for plain attribute typos,
  * ``<read>`` typos naming ``want=`` and ``truncated=`` with an example,
  * Python ``False``/``True``/``None``/float literals and the u64 maximum,
  * the missing ``@stdlib`` module hint listing the seven shipped modules,
  * raw ``<`` before a letter inside ``<print>``,
  * unchanged Pass anchors so the wording that already worked stays put.

Every repair a hint suggests is compiled here by the same compiler.
"""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, modules  # noqa: E402
from compiler.diagnostics import check, check_with_c  # noqa: E402
from compiler.language import UINT64_MAX  # noqa: E402

STDLIB = ROOT / "examples" / "stdlib"


def program(body: str) -> str:
    return f'<program>\n  <main>\n{body}\n  </main>\n</program>\n'


def kernel(body: str) -> str:
    return (f'<kernel arch="x86_64">\n  <onboot>\n{body}\n'
            '  </onboot>\n</kernel>\n')


def ok(source: str, target: str = "linux", *, file: str | Path = "fixed.html") -> bool:
    return check(source, target=target, file=str(file))["ok"]


class MistakeDiagnosticsBase(unittest.TestCase):
    def diagnose(self, source: str, target: str = "linux") -> dict:
        report = check(source, target=target, file="mistake.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]


class TargetHaltHintsTest(MistakeDiagnosticsBase):
    """S1: the same <halt> error reads differently on kernel, Ring3 and Linux."""

    def test_kernel_halt_code_expression_refuses_code_and_points_to_bare_halt(self):
        diagnostic = self.diagnose(
            kernel('    <let name="c" type="u64" value="3"/>\n'
                   '    <halt code="c"/>'), target="kernel")
        self.assertEqual(diagnostic["code"], "HK211_TARGET")
        self.assertEqual(diagnostic["hint"],
                         "The kernel target has no exit status and refuses "
                         "<halt code=...>: write bare <halt/> at the end of "
                         "<onboot>.")
        # The hint never names <halt code="7"/>, which the kernel also refuses.
        self.assertNotIn('<halt code="7"/>', diagnostic["hint"])
        self.assertTrue(ok(kernel('    <print value="1"/>\n    <halt/>'),
                           target="kernel"))

    def test_kernel_halt_code_literal_keeps_its_target_hint(self):
        diagnostic = self.diagnose(kernel('    <halt code="3"/>'),
                                   target="kernel")
        self.assertEqual(diagnostic["code"], "HK211_TARGET")
        self.assertEqual(diagnostic["message"],
                         "halt code is only valid on the Linux and native "
                         "Ring3 user targets")
        self.assertEqual(diagnostic["hint"],
                         'Use <halt/> on kernel, or <halt code="7"/> (0..255) '
                         "on Linux and --target user.")
        self.assertTrue(ok(kernel('    <print value="1"/>\n    <halt/>'),
                           target="kernel"))

    def test_user_halt_code_expression_names_the_ring3_rule_and_linux_route(self):
        diagnostic = self.diagnose(program(
            '    <let name="c" type="u64" value="3"/>\n'
            '    <print value="1"/>\n    <halt code="c"/>'), target="user")
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(
            diagnostic["hint"],
            'The Ring3 user target takes only a literal <halt code="7"/> '
            "(0..255) as its final top-level statement, with no variable or "
            'expression. For a u64 expression such as <halt code="errors"/> '
            "build with --target linux (exits with the low 8 bits).")
        self.assertTrue(ok(program('    <print value="1"/>\n'
                                   '    <halt code="7"/>'), target="user"))

    def test_user_early_halt_points_to_the_final_top_level_halt(self):
        source = program(
            '    <let name="n" type="u64" value="0"/>\n'
            '    <if test="n == 0">\n      <halt/>\n    </if>\n'
            '    <print value="2"/>\n    <halt/>')
        diagnostic = self.diagnose(source, target="user")
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertEqual(diagnostic["message"], "<halt> is not allowed under <if>")
        self.assertEqual(
            diagnostic["hint"],
            "On the Ring3 user and browser targets <halt> is allowed only once "
            "at the end of <main>, after the last top-level <print>: "
            '<print .../> then <halt/> (or <halt code="N"/>). For early exit '
            "inside blocks or functions build with --target linux.")
        # Without the early halt the same Ring3 program compiles, and the
        # early halt itself is legal on Linux.
        self.assertTrue(ok(program('    <print value="2"/>\n    <halt/>'),
                           target="user"))
        self.assertTrue(ok(source, target="linux"))

    def test_browser_early_halt_matches_the_user_hint(self):
        source = program(
            '    <let name="n" type="u64" value="0"/>\n'
            '    <if test="n == 0">\n      <halt/>\n    </if>\n'
            '    <print value="2"/>\n    <halt/>')
        report, _ = check_with_c(source, target="user", file="mistake.html",
                                 untimed=True)
        self.assertFalse(report["ok"])
        diagnostic = report["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertIn("allowed only once at the end of <main>",
                      diagnostic["hint"])
        self.assertIn("--target linux", diagnostic["hint"])

    def test_kernel_early_halt_points_to_the_end_of_onboot(self):
        diagnostic = self.diagnose(kernel(
            '    <let name="n" type="u64" value="0"/>\n'
            '    <if test="n == 0"><halt/></if>\n'
            '    <print value="1"/>'), target="kernel")
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertEqual(
            diagnostic["hint"],
            "The kernel target has no early <halt>: keep one <halt/> at the end "
            "of <onboot>. Early exit inside blocks is Linux only "
            "(--target linux).")
        self.assertTrue(ok(kernel('    <print value="1"/>\n    <halt/>'),
                           target="kernel"))


class WrongParentHintsTest(MistakeDiagnosticsBase):
    """PR-A: a real tag under the wrong parent names the actual move."""

    def test_return_in_main_points_to_function_or_halt(self):
        diagnostic = self.diagnose(program(
            '    <print value="1"/>\n    <return/>\n    <halt/>'))
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertEqual(diagnostic["message"],
                         "<return> is not allowed under <main>")
        self.assertEqual(
            diagnostic["hint"],
            "<return> belongs only inside <function>. In <main>/<onboot> end "
            "with <halt/>; on Linux <halt/> also exits early inside blocks.")
        self.assertTrue(ok(program('    <print value="1"/>\n    <halt/>')))
        self.assertTrue(ok(
            '<program>\n'
            '  <function name="f" params="" returns="u64">'
            '<return value="1"/></function>\n'
            '  <main>\n    <print value="f()"/>\n    <halt/>\n  </main>\n'
            '</program>\n'))

    def test_function_in_main_points_to_the_document_root(self):
        diagnostic = self.diagnose(program(
            '    <function name="f" params="" returns="u64">'
            '<return value="1"/></function>\n'
            '    <print value="f()"/>\n    <halt/>'))
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertEqual(diagnostic["message"],
                         "<function> is not allowed under <main>")
        self.assertEqual(
            diagnostic["hint"],
            "Declare <function> at the document root beside (not inside) "
            "<main>: move it before or after the whole <main>...</main> block.")
        self.assertTrue(ok(
            '<program>\n'
            '  <function name="f" params="" returns="u64">'
            '<return value="1"/></function>\n'
            '  <main>\n    <print value="f()"/>\n    <halt/>\n  </main>\n'
            '</program>\n'))

    def test_unquoted_attribute_value_is_named_as_the_cause(self):
        diagnostic = self.diagnose(program(
            '    <let name=n value=3/>\n    <print value="n"/>\n    <halt/>'))
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertEqual(diagnostic["message"],
                         "<print> is not allowed under <let>")
        self.assertEqual(
            diagnostic["hint"],
            "An attribute value on this line is unquoted (`name=n`): HTMLK "
            'needs double quotes around every value, as in <let name="n" '
            'value="3"/>. Without them a value runs to the next > and the '
            "following tag is read inside <let>.")
        self.assertTrue(ok(program(
            '    <let name="n" value="3"/>\n    <print value="n"/>\n'
            '    <halt/>')))

    def test_quoted_expression_with_equals_is_not_called_unquoted(self):
        # value="a == b" carries an '=' inside quotes; the unquoted-attribute
        # diagnosis must not fire for a correctly quoted parent tag.
        diagnostic = self.diagnose(program(
            '    <let name="n" value="a == b">\n    <print value="n"/>\n'
            '    </let>\n    <halt/>'))
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertEqual(diagnostic["message"],
                         "<print> is not allowed under <let>")
        self.assertNotIn("unquoted", diagnostic["hint"])
        self.assertIn("</let>", diagnostic["hint"])

    def test_generic_wrong_parent_keeps_its_repair_tokens(self):
        diagnostic = self.diagnose(program(
            '    <let name="x" value="1">\n    <print value="x"/>\n'
            '    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertEqual(diagnostic["message"],
                         "<print> is not allowed under <let>")
        self.assertNotIn("Did you mean <print>?", diagnostic["hint"])
        self.assertIn("/>", diagnostic["hint"])
        self.assertIn("</let>", diagnostic["hint"])


class BranchAndLoopHintsTest(MistakeDiagnosticsBase):
    """PR-A: branch-chain aliases and the C-style <for> header."""

    ELIF_CHAIN = program(
        '    <let name="a" type="u64" value="2"/>\n'
        '    <if test="a == 1">\n      <print value="1"/>\n'
        '    <elif{attributes}>\n      <print value="2"/>\n    </elif>\n'
        '    </if>\n    <halt/>')

    def test_elif_missing_test_lists_the_test_attribute(self):
        diagnostic = self.diagnose(self.ELIF_CHAIN.format(attributes=""))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertEqual(diagnostic["message"],
                         "invalid attributes on <elif>; unknown=[], "
                         "missing=['test']")
        self.assertEqual(
            diagnostic["hint"],
            'Each <elseif test="..."> (alias <elif>) needs one quoted test= '
            'condition, for example <elseif test="x == 2">. Allowed '
            "attributes: test.")
        self.assertNotIn("(none)", diagnostic["hint"])
        self.assertTrue(ok(self.ELIF_CHAIN.format(
            attributes=' test="a == 2"')))

    def test_elif_attribute_typo_still_gets_did_you_mean(self):
        diagnostic = self.diagnose(
            self.ELIF_CHAIN.format(attributes=' tset="a == 2"'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertEqual(diagnostic["message"],
                         "invalid attributes on <elif>; unknown=['tset'], "
                         "missing=['test']")
        self.assertTrue(diagnostic["hint"].startswith("Did you mean 'test'? "))
        self.assertIn("Allowed attributes: test.", diagnostic["hint"])

    def test_else_if_points_to_elseif(self):
        diagnostic = self.diagnose(program(
            '    <let name="a" type="u64" value="2"/>\n'
            '    <if test="a == 1">\n      <print value="1"/>\n'
            '    <else if test="a == 2">\n      <print value="2"/>\n'
            '    </else>\n    </if>\n    <halt/>'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertEqual(diagnostic["message"],
                         "invalid attributes on <else>; unknown=['if', "
                         "'test'], missing=[]")
        self.assertEqual(
            diagnostic["hint"],
            'HTMLK has no <else if>: continue the chain with '
            '<elseif test="..."> (alias <elif>), inside the <if> before </if> '
            "or after </if> at the same level. <else> takes no attributes and "
            "closes the chain.")
        self.assertTrue(ok(program(
            '    <let name="a" type="u64" value="2"/>\n'
            '    <if test="a == 1">\n      <print value="1"/>\n'
            '    </if>\n    <elseif test="a == 2">\n      <print value="2"/>\n'
            '    </elseif>\n    <halt/>')))

    def test_c_style_for_header_shows_the_htmlk_for_form(self):
        diagnostic = self.diagnose(program(
            '    <for (i = 0; i < 10; i++)>\n      <print value="1"/>\n'
            '    </for>\n    <halt/>'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertEqual(
            diagnostic["message"],
            "invalid attributes on <for>; unknown=['(i', '10;', '<', 'i', "
            "'i++)'], missing=['from', 'name', 'to']")
        self.assertEqual(
            diagnostic["hint"],
            'Write <for name="i" from="0" to="9"> with inclusive unsigned '
            "decimal literal bounds: name= is the loop variable and from=/to= "
            'are literals, for example <for name="i" from="0" to="2"> runs '
            'i = 0, 1, 2. C-style "for (i = 0; ...)" headers are not HTMLK.')
        self.assertTrue(ok(program(
            '    <for name="i" from="0" to="9">\n      <print value="i"/>\n'
            '    </for>\n    <halt/>')))

    def test_for_attribute_typo_keeps_did_you_mean(self):
        diagnostic = self.diagnose(program(
            '    <for name="i" fromm="0" to="2">\n      <print value="i"/>\n'
            '    </for>\n    <halt/>'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertEqual(diagnostic["message"],
                         "invalid attributes on <for>; unknown=['fromm'], "
                         "missing=['from']")
        self.assertEqual(
            diagnostic["hint"],
            "Did you mean 'from'? Allowed attributes: from, name, to. Use "
            "documented names and quoted values; value semantics are "
            "target-specific.")
        self.assertNotIn("C-style", diagnostic["hint"])


class ReadAttributeHintsTest(MistakeDiagnosticsBase):
    """PR-C: <read> typos suggest want=/truncated= with a compiling example."""

    READ_TAIL = (
        " <read> takes into= (a declared bytes buffer), count= (a declared u64 "
        'variable), plus either mode="line|word|bytes" (line adds optional '
        "truncated= bool, bytes adds optional want= u64; both accept optional "
        'eof= bool) or arg="k" (copy argv[k]): <read into="buf" count="n" '
        'mode="line" eof="done"/>, <read into="buf" count="n" mode="bytes" '
        'want="w"/> or <read into="buf" count="n" arg="1"/>. into= and count= '
        "are always required, and arg= cannot be combined with mode=, eof=, "
        "want= or truncated=.")

    def read_program(self, attribute: str) -> str:
        return program(
            '    <let name="buf" type="bytes" length="8"/>\n'
            '    <let name="n" type="u64" value="0"/>\n'
            '    <let name="cut" type="bool" value="false"/>\n'
            f'    <read into="buf" count="n" mode="bytes" {attribute}/>\n'
            '    <print value="n"/>\n    <halt/>')

    def test_read_limit_and_max_bytes_typos_name_want(self):
        for name in ("limit", "max_bytes"):
            with self.subTest(attribute=name):
                diagnostic = self.diagnose(
                    self.read_program(f'{name}="4"'))
                self.assertEqual(diagnostic["code"], "HK102_ATTRS")
                self.assertEqual(
                    diagnostic["message"],
                    f"invalid attributes on <read>; unknown=['{name}'], "
                    "missing=[]")
                self.assertEqual(
                    diagnostic["hint"],
                    'To cap the raw bytes mode="bytes" reads, use want="w" '
                    "with a declared u64 variable: "
                    '<read into="buf" count="n" mode="bytes" want="w"/>.' +
                    self.READ_TAIL)
        self.assertTrue(ok(program(
            '    <let name="buf" type="bytes" length="8"/>\n'
            '    <let name="n" type="u64" value="0"/>\n'
            '    <let name="w" type="u64" value="4"/>\n'
            '    <read into="buf" count="n" mode="bytes" want="w"/>\n'
            '    <print value="n"/>\n    <halt/>')))

    def test_read_truncate_typo_suggests_truncated_with_example(self):
        diagnostic = self.diagnose(program(
            '    <let name="buf" type="bytes" length="8"/>\n'
            '    <let name="n" type="u64" value="0"/>\n'
            '    <let name="cut" type="bool" value="false"/>\n'
            '    <read into="buf" count="n" mode="line" truncate="cut"/>\n'
            '    <print value="n"/>\n    <halt/>'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertEqual(diagnostic["message"],
                         "invalid attributes on <read>; unknown=['truncate'], "
                         "missing=[]")
        self.assertEqual(
            diagnostic["hint"],
            "Did you mean 'truncated'? To flag a cut line use "
            'truncated="cut" with a declared bool variable on mode="line": '
            '<read into="buf" count="n" mode="line" truncated="cut"/>.' +
            self.READ_TAIL)
        self.assertTrue(ok(program(
            '    <let name="buf" type="bytes" length="8"/>\n'
            '    <let name="n" type="u64" value="0"/>\n'
            '    <let name="cut" type="bool" value="false"/>\n'
            '    <read into="buf" count="n" mode="line" truncated="cut"/>\n'
            '    <print value="n"/>\n    <halt/>')))

    def test_mode_specific_read_hints_keep_their_wording(self):
        want_on_line = self.diagnose(program(
            '    <let name="buf" type="bytes" length="8"/>\n'
            '    <let name="n" type="u64" value="0"/>\n'
            '    <let name="w" type="u64" value="4"/>\n'
            '    <read into="buf" count="n" mode="line" want="w"/>\n'
            '    <print value="n"/>\n    <halt/>'))
        self.assertEqual(want_on_line["code"], "HK102_ATTRS")
        self.assertEqual(
            want_on_line["hint"],
            'want= limits how many raw bytes mode="bytes" reads: write '
            '<read into="buf" count="n" mode="bytes" want="limit"/> with a '
            "declared u64 variable, or omit want= to read up to the buffer "
            "capacity.")
        truncated_on_bytes = self.diagnose(program(
            '    <let name="buf" type="bytes" length="8"/>\n'
            '    <let name="n" type="u64" value="0"/>\n'
            '    <let name="cut" type="bool" value="false"/>\n'
            '    <read into="buf" count="n" mode="bytes" truncated="cut"/>\n'
            '    <print value="n"/>\n    <halt/>'))
        self.assertEqual(truncated_on_bytes["code"], "HK102_ATTRS")
        self.assertEqual(
            truncated_on_bytes["hint"],
            'truncated= flags an over-capacity line on mode="line": write '
            '<read into="buf" count="n" mode="line" truncated="cut"/> with a '
            "declared bool variable; the rest of the line is discarded instead "
            "of exit 67.")


class LiteralHintsTest(MistakeDiagnosticsBase):
    """PR-D: Python literal habits and the u64 maximum."""

    BOOL_MESSAGE = ("only integer literals and lowercase true/false are values; "
                    "text goes in <print>...</print> and there is no float or "
                    "None literal")
    BOOL_HINT = ("Only integer literals and lowercase true/false are values: "
                 'write <let name="done" type="bool" value="false"/> (not '
                 "False/True), put text inside <print>...</print>, and note "
                 "HTMLK has no float or None literal.")

    def test_python_capitalized_bool_and_none_and_float_are_plain_language(self):
        for literal in ("False", "True", "None", "1.5"):
            with self.subTest(literal=literal):
                diagnostic = self.diagnose(program(
                    '    <let name="done" type="bool" value="'
                    f'{literal}"/>\n    <print value="1"/>\n    <halt/>'))
                self.assertEqual(diagnostic["code"], "HK100_COMPILE")
                self.assertEqual(diagnostic["message"], self.BOOL_MESSAGE)
                self.assertEqual(diagnostic["hint"], self.BOOL_HINT)
                self.assertNotIn("this expression form is not supported",
                                 diagnostic["message"])
        self.assertTrue(ok(program(
            '    <let name="done" type="bool" value="false"/>\n'
            '    <print value="1"/>\n    <halt/>')))

    def test_u64_overflow_names_the_maximum_and_drops_conversion_advice(self):
        diagnostic = self.diagnose(program(
            '    <let name="x" type="u64" value="18446744073709551616"/>\n'
            '    <print value="x"/>\n    <halt/>'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertEqual(diagnostic["message"],
                         "integer literal outside u64 range")
        self.assertEqual(
            diagnostic["hint"],
            "A literal fits the declared type when it is "
            f"0..{UINT64_MAX} for u64 (2^64 - 1); i64 tops out at "
            "9223372036854775807. Write a value at or below that maximum — an "
            "explicit u64(...)/i64(...) conversion cannot widen an "
            "out-of-range literal; for a negative number declare i64/i32.")
        self.assertIn("fits the declared type", diagnostic["hint"])
        self.assertEqual(UINT64_MAX, 18446744073709551615)
        self.assertTrue(ok(program(
            '    <let name="x" type="u64" value="18446744073709551615"/>\n'
            '    <print value="x"/>\n    <halt/>')))
        # The conversion the old hint offered cannot widen the literal.
        converted = self.diagnose(program(
            '    <let name="x" type="u64" value="u64(18446744073709551616)"/>\n'
            '    <print value="x"/>\n    <halt/>'))
        self.assertEqual(converted["code"], "HK202_TYPE")
        self.assertEqual(converted["message"],
                         "integer literal outside u64 range")


class StdlibModuleListHintsTest(MistakeDiagnosticsBase):
    """PR-E: a missing @stdlib module hint lists the seven shipped modules."""

    SHIPPED = ("array", "bits", "bits64", "fmt", "math", "numeric", "text")

    def test_missing_stdlib_module_lists_the_seven_shipped_modules(self):
        source = ('<program>\n'
                  '  <import path="@stdlib/format.html"/>\n'
                  '  <main>\n    <halt/>\n  </main>\n'
                  '</program>\n')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.html"
            path.write_text(source, encoding="utf-8")
            report = check(source, target="linux", file=str(path))
        self.assertFalse(report["ok"])
        diagnostic = report["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK232_PATH")
        self.assertEqual(diagnostic["message"],
                         "standard-library module '@stdlib/format.html' does "
                         "not exist")
        shipped = ", ".join(f"@stdlib/{name}.html" for name in self.SHIPPED)
        self.assertEqual(
            diagnostic["hint"],
            f"Name a shipped module in examples/stdlib: {shipped}.")

    def test_stdlib_modules_constant_matches_the_shipped_library_files(self):
        self.assertEqual(modules.STDLIB_MODULES, self.SHIPPED)
        library_stems = sorted(
            path.stem for path in STDLIB.glob("*.html")
            if "<program" not in path.read_text(encoding="utf-8"))
        self.assertEqual(sorted(modules.STDLIB_MODULES), library_stems)

    def test_every_listed_stdlib_module_imports_on_linux(self):
        for name in self.SHIPPED:
            with self.subTest(module=name):
                source = ('<program>\n'
                          f'  <import path="@stdlib/{name}.html"/>\n'
                          '  <main>\n    <print value="1"/>\n    <halt/>\n'
                          '  </main>\n</program>\n')
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "app.html"
                    path.write_text(source, encoding="utf-8")
                    report = check(source, target="linux", file=str(path))
                self.assertTrue(report["ok"], report["diagnostics"])


class PrintRawLessThanHintTest(MistakeDiagnosticsBase):
    """S7: raw '<' before a letter inside <print> explains the tag trap."""

    def test_print_raw_lt_before_a_letter_explains_escaping(self):
        diagnostic = self.diagnose(program(
            '    <print>a<b</print>\n    <halt/>'))
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(diagnostic["message"],
                         "<b<> is not allowed under <print>")
        self.assertEqual(
            diagnostic["hint"],
            "Raw '<' followed by a letter inside <print> starts a tag. Write "
            "&lt; instead (<print>a &lt;b</print>) or put a space after '<' "
            "(<print>a < b</print>).")
        self.assertTrue(ok(program('    <print>a &lt;b</print>\n    <halt/>')))
        self.assertTrue(ok(program('    <print>a < b</print>\n    <halt/>')))


class UnchangedPassHintAnchorsTest(MistakeDiagnosticsBase):
    """The 46 hints that already passed keep their wording."""

    def test_anchors_stay_verbatim(self):
        anchors = [
            (program('    <print value="1"/>\n    <halt/>'), "user",
             None, None, None),
            (program('    <let name="a" type="u64" value="2"/>\n'
                     '    <if test="a &gt; 0 &amp;&amp; a &lt; 10">'
                     '<print value="a"/></if>\n    <halt/>'), "linux",
             "HK201_EXPR", None, "Write conditions with and, not C-style &&"),
            (program('    <let name="n" value="3"/>\n    <print value="n"/>\n'
                     '    <halt/>'), "linux", None, None, None),
            (program('    <let name="n" value="3"/>\n'
                     '    <if test="n"><print value="n"/></if>\n    <halt/>'),
             "linux", "HK202_TYPE", "expected boolean expression, got number",
             'test="n != 0"'),
            (program('    <prnit value="1"/>\n    <halt/>'), "linux",
             "HK101_TAG", "<prnit> is not allowed under <main>",
             "Did you mean <print>?"),
            (program('    <print vlaue="1"/>\n    <halt/>'), "linux",
             "HK102_ATTRS", "invalid attributes on <print>; unknown=['vlaue'], "
             "missing=[]", "Did you mean 'value'?"),
            (program('    <let name="x" value="3"/>\n'
                     '    <print value="7 // 2"/>\n    <halt/>'), "linux",
             "HK100_COMPILE", "operator '//' (floor division) is not "
             "supported: use / for integer division",
             "HTMLK has no // operator"),
        ]
        for source, target, code, message, fragment in anchors:
            with self.subTest(fragment=fragment or code or "allowed"):
                report = check(source, target=target, file="anchor.html")
                if code is None:
                    self.assertTrue(report["ok"], report["diagnostics"])
                    continue
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], code)
                if message is not None:
                    self.assertEqual(diagnostic["message"], message)
                if fragment is not None:
                    self.assertIn(fragment, diagnostic["hint"])

    def test_read_want_eq_count_and_switch_cap_hints_unchanged(self):
        same = self.diagnose(program(
            '    <let name="buf" type="bytes" length="8"/>\n'
            '    <let name="n" type="u64" value="0"/>\n'
            '    <read into="buf" count="n" mode="bytes" want="n"/>\n'
            '    <print value="n"/>\n    <halt/>'))
        self.assertEqual(same["code"], "HK102_ATTRS")
        self.assertEqual(same["message"],
                         "<read> want= and count= cannot name the same "
                         "variable 'n'; declare two u64 variables")
        self.assertIn("want= and count= need two different declared u64 "
                      "variables", same["hint"])
        cases = "".join(
            f'        <case value="{i}"><set name="r" value="{i}"/></case>\n'
            for i in range(65))
        switch = self.diagnose(
            kernel('    <let name="r" type="u64" value="0"/>\n'
                   '    <switch expr="r">\n' + cases + '    </switch>\n'
                   '    <halt/>'), target="kernel")
        self.assertEqual(switch["code"], "HK110_SWITCH")
        self.assertEqual(
            switch["message"],
            "a <switch> supports at most 64 <case> elements, which also "
            "bounds the lowered branch depth")
        self.assertIn("at most 64 <case> elements on kernel/Ring3 and 4096 on "
                      "Linux", switch["hint"])

    def test_stdlib_path_shape_hints_unchanged(self):
        source = ('<program>\n'
                  '  <import path="@stdlib/fmt"/>\n'
                  '  <main>\n    <halt/>\n  </main>\n'
                  '</program>\n')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.html"
            path.write_text(source, encoding="utf-8")
            report = check(source, target="linux", file=str(path))
        self.assertFalse(report["ok"])
        diagnostic = report["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK232_PATH")
        self.assertIn("only @stdlib/<name>.html", diagnostic["message"])
        self.assertEqual(
            diagnostic["hint"],
            "Import a shipped module as @stdlib/<name>.html (for example "
            "@stdlib/math.html): no other @ prefix, no '..', no subdirectory "
            "and no other extension.")


if __name__ == "__main__":
    unittest.main()
