"""Beginner-facing diagnostics: plain-language hints for the first mistakes.

The first-timer audit (reports/htmlk-ux-first-timer-audit-20261230.md) found
that common habits from HTML, C, JavaScript and Python produced either no hint
or a hint about a different problem. These tests pin the repair:

  * `<print value="Hello, world!"/>` teaches `<print>Hello, world!</print>`,
  * `&&`, `||`, `!`, `=`, `===`, trailing `;`, `**` and `//` name the HTMLK
    spelling instead of talking about escaping,
  * Python AST class names (`Compare`) never reach the reader, and the
    unsupported binary operators are named in plain words,
  * `type="int"` says which scalar types exist instead of asking for a struct,
  * an undefined variable suggests the close declared name,
  * a known tag placed under the wrong parent never suggests itself, and
  * empty `<print/>`, a missing `<halt/>` on the user target, and unclosed
    entry points say what is actually missing.

Nothing here relaxes the language: every diagnostic comes from the canonical
compiler and the suggested fixes are checked by the same compiler.
"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.diagnostics import check, describe  # noqa: E402


def program(body: str, *, root: str = "program") -> str:
    if root == "program":
        return f'<program>\n  <main>\n{body}  </main>\n</program>\n'
    return f'<kernel arch="x86_64">\n  <onboot>\n{body}  </onboot>\n</kernel>\n'


class BeginnerDiagnosticsTest(unittest.TestCase):
    def diagnose(self, source: str, *, target: str = "linux") -> dict:
        report = check(source, target=target, file="beginner.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    # 1. <print value="Hello, world!"/>
    def test_print_text_in_value_shows_the_print_element_body(self):
        diagnostic = self.diagnose(program(
            '    <print value="Hello, world!"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK201_EXPR")
        self.assertIn("<print>Hello, world!</print>", diagnostic["hint"])
        self.assertNotIn("&lt;", diagnostic["hint"])
        # The suggested form really prints the text.
        fixed = program('    <print>Hello, world!</print>\n    <halt/>\n')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_bare_word_in_value_suggests_print_text_or_declaration(self):
        diagnostic = self.diagnose(program(
            '    <print value="Hello"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertIn("<print>Hello</print>", diagnostic["hint"])

    # 2. Common operator and syntax habits.
    def test_c_style_logical_operators_name_and_or_not(self):
        cases = [
            ('    <let name="x" value="5"/>\n'
             '    <if test="x &gt; 0 &amp;&amp; x &lt; 10"><print value="x"/></if>\n'
             '    <halt/>\n',
             "&&", "and", 'x &gt; 0 and x &lt; 10'),
            ('    <let name="x" value="5"/>\n'
             '    <if test="x &lt; 0 || x &gt; 3"><print value="x"/></if>\n'
             '    <halt/>\n',
             "||", "or", 'x &lt; 0 or x &gt; 3'),
            ('    <let name="ok" type="bool" value="true"/>\n'
             '    <if test="!ok"><print>no</print></if>\n    <halt/>\n',
             "!", "not", 'not ok'),
        ]
        for body, symbol, word, example in cases:
            with self.subTest(symbol=symbol):
                diagnostic = self.diagnose(program(body))
                self.assertEqual(diagnostic["code"], "HK201_EXPR")
                self.assertIn(f"not C-style {symbol}" if symbol != "!" else "not instead of !",
                              diagnostic["hint"])
                self.assertIn(word, diagnostic["hint"])
                self.assertIn(example, diagnostic["hint"])
                self.assertNotIn("HTML &lt;", diagnostic["hint"])

    def test_assignment_and_equality_habits(self):
        single = self.diagnose(program(
            '    <let name="x" value="3"/>\n'
            '    <if test="x = 3"><print value="x"/></if>\n    <halt/>\n'))
        self.assertEqual(single["code"], "HK201_EXPR")
        self.assertIn("==", single["hint"])
        self.assertIn("<set name=\"x\"", single["hint"])
        triple = self.diagnose(program(
            '    <let name="x" value="3"/>\n'
            '    <if test="x === 3"><print value="x"/></if>\n    <halt/>\n'))
        self.assertEqual(triple["code"], "HK201_EXPR")
        self.assertIn("not ===", triple["hint"])
        self.assertIn("==", triple["hint"])

    def test_trailing_semicolon_says_remove_it(self):
        diagnostic = self.diagnose(program(
            '    <let name="x" value="3;"/>\n    <print value="x"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK201_EXPR")
        self.assertIn("Remove the ;", diagnostic["hint"])
        self.assertIn('value="3"', diagnostic["hint"])

    def test_python_power_and_floor_division_are_named_in_plain_language(self):
        power = self.diagnose(program(
            '    <print value="2 ** 3"/>\n    <halt/>\n'))
        floor = self.diagnose(program(
            '    <print value="7 // 2"/>\n    <halt/>\n'))
        for diagnostic, symbol in ((power, "**"), (floor, "//")):
            self.assertEqual(diagnostic["code"], "HK100_COMPILE")
            self.assertIn(symbol, diagnostic["message"])
            self.assertNotIn("unsupported binary operator", diagnostic["message"])
            self.assertIn(symbol, diagnostic["hint"])
            self.assertNotIn("&lt;", diagnostic["hint"])
        self.assertIn("2**3", power["hint"])
        # The loop alternative named in the ** hint compiles and prints 8.
        alternative = program(
            '    <let name="p" value="1"/>\n'
            '    <repeat times="3"><set name="p" value="p * 2"/></repeat>\n'
            '    <print value="p"/>\n    <halt/>\n')
        self.assertTrue(check(alternative, target="linux", file="p.html")["ok"])

    # 3. Python AST names never reach the reader.
    def test_chained_comparison_drops_the_python_ast_class_name(self):
        diagnostic = self.diagnose(program(
            '    <if test="1 &lt; 2 &amp; 3 &gt; 1"><print>ok</print></if>\n'
            '    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertNotIn("Compare", diagnostic["message"])
        self.assertNotIn("Compare", diagnostic["hint"])
        self.assertIn("chained comparison", diagnostic["message"])
        self.assertIn("and", diagnostic["hint"])
        self.assertIn("test=\"a &lt; b and b &lt; c\"", diagnostic["hint"])

    def test_slice_syntax_names_the_repair_without_ast_names(self):
        diagnostic = self.diagnose(program(
            '    <array name="a" values="1, 2, 3"/>\n'
            '    <print value="a[0:1]"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertNotIn("Slice", diagnostic["message"])
        self.assertIn("a[i]", diagnostic["hint"])

    # 4. Type hints.
    def test_common_type_words_explain_the_builtin_scalar_types(self):
        for word in ("int", "string", "float"):
            with self.subTest(word=word):
                diagnostic = self.diagnose(program(
                    f'    <let name="x" type="{word}" value="3"/>\n'
                    '    <print value="x"/>\n    <halt/>\n'))
                self.assertEqual(diagnostic["code"], "HK202_TYPE")
                self.assertNotIn("declare <struct", diagnostic["message"])
                self.assertIn(word, diagnostic["message"])
                for scalar in ("bool", "i32", "i64", "u32", "u64"):
                    self.assertIn(scalar, diagnostic["message"])
                    self.assertIn(scalar, diagnostic["hint"])
                self.assertNotIn("declare <struct name=\"int\">", diagnostic["hint"])

    def test_unknown_non_builtin_type_still_asks_for_the_declaration(self):
        diagnostic = self.diagnose(program(
            '    <let name="p" type="Point"/>\n    <print value="1"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("unknown struct type 'Point'", diagnostic["message"])
        self.assertIn('<struct name="Point">', diagnostic["hint"])

    def test_name_and_negative_hints_are_specific_to_their_message(self):
        korean = self.diagnose(program(
            '    <let name="점수" value="72"/>\n    <print value="점수"/>\n    <halt/>\n'))
        self.assertEqual(korean["code"], "HK202_TYPE")
        self.assertIn("ASCII", korean["hint"])
        self.assertIn("<print>점수</print>", korean["hint"])
        self.assertNotIn("u32/u64/i32/i64 types", korean["hint"])
        negative = self.diagnose(program(
            '    <let name="a" type="u64" value="-1"/>\n    <print value="a"/>\n    <halt/>\n'))
        self.assertEqual(negative["code"], "HK202_TYPE")
        self.assertIn("unsigned", negative["hint"])
        self.assertIn("i64", negative["hint"])
        self.assertNotIn("ASCII", negative["hint"])

    # 5. Undefined variable typo suggestion.
    def test_undefined_variable_suggests_the_close_declared_name(self):
        diagnostic = self.diagnose(program(
            '    <let name="count" value="3"/>\n'
            '    <print value="cuont"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertIn("undefined variable 'cuont'", diagnostic["message"])
        self.assertIn("Did you mean 'count'?", diagnostic["hint"])

    def test_undefined_variable_in_set_asks_to_declare_first(self):
        diagnostic = self.diagnose(program(
            '    <let name="x" value="1"/>\n'
            '    <set name="total" value="x + 1"/>\n'
            '    <print value="x"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertIn('<let name="total"', diagnostic["hint"])

    # 6. Never suggest the tag that was already written.
    def test_known_tag_under_wrong_parent_never_suggests_itself(self):
        diagnostic = self.diagnose(program(
            '    <let name="x" value="1">\n    <print value="x"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertNotIn("Did you mean <print>?", diagnostic["hint"])
        self.assertIn("/>", diagnostic["hint"])
        self.assertIn("</let>", diagnostic["hint"])

    def test_unknown_tag_typo_still_suggests_the_real_tag(self):
        diagnostic = self.diagnose(program(
            '    <prnit value="1"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK101_TAG")
        self.assertEqual(diagnostic["hint"], "Did you mean <print>?")
        for tag in describe()["tags"]:
            source = program(f'    <{tag} value="1"/>\n    <halt/>\n')
            report = check(source, target="linux", file="t.html")
            for issue in report["diagnostics"]:
                self.assertNotIn(f"Did you mean <{tag}>?", issue["hint"] or "")

    # 7. Empty print, missing halt, unclosed program.
    def test_empty_print_hint_names_both_print_forms(self):
        diagnostic = self.diagnose(program('    <print/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertIn('<print value="x"/>', diagnostic["hint"])
        self.assertIn("<print>Hello</print>", diagnostic["hint"])

    def test_missing_halt_on_user_target_asks_for_halt_not_print(self):
        source = program(
            '    <let name="x" value="3"/>\n    <print value="x"/>\n')
        diagnostic = self.diagnose(source, target="user")
        self.assertEqual(diagnostic["code"], "HK210_USER_TARGET")
        self.assertIn("<halt/>", diagnostic["message"])
        self.assertNotIn("requires a final unconditional", diagnostic["message"])
        self.assertIn("<halt/>", diagnostic["hint"])
        self.assertIn('<print value="x"/><halt/>', diagnostic["hint"])
        # Adding the halt makes the same program valid.
        self.assertTrue(check(source.replace("  </main>", "    <halt/>\n  </main>"),
                              target="user", file="fixed.html")["ok"])

    def test_user_target_with_a_conditional_final_print_keeps_the_catalog_hint(self):
        source = program(
            '    <print value="1"/>\n'
            '    <if test="1 &lt; 2"><print value="7"/></if>\n    <halt/>\n')
        diagnostic = self.diagnose(source, target="user")
        self.assertEqual(diagnostic["code"], "HK210_USER_TARGET")
        self.assertIn("final unconditional top-level <print>", diagnostic["message"])
        self.assertEqual(
            diagnostic["hint"],
            "Ring3 user programs need a final unconditional <print> followed by "
            "<halt/>; at most eight report syscalls.")

    def test_functions_without_main_say_main_is_missing(self):
        diagnostic = self.diagnose(
            '<program>\n'
            '  <function name="double" params="x:u64" returns="u64">\n'
            '    <return value="x * 2"/>\n  </function>\n</program>\n')
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertIn("has no <main>", diagnostic["hint"])
        self.assertIn("<main>...</main>", diagnostic["hint"])

    # Extra common beginner errors from the same audit table.
    def test_literal_only_loop_bounds_explain_while_for_variables(self):
        repeat = self.diagnose(program(
            '    <let name="n" value="3"/>\n'
            '    <repeat times="n"><print>hi</print></repeat>\n    <halt/>\n'))
        self.assertEqual(repeat["code"], "HK100_COMPILE")
        self.assertIn("literal", repeat["hint"])
        self.assertIn("<while", repeat["hint"])
        loop = self.diagnose(program(
            '    <let name="lo" value="0"/>\n    <let name="hi" value="2"/>\n'
            '    <for name="i" from="lo" to="hi"><print value="i"/></for>\n'
            '    <halt/>\n'))
        self.assertEqual(loop["code"], "HK100_COMPILE")
        self.assertIn("literal", loop["hint"])
        self.assertIn("<while", loop["hint"])

    def test_two_roots_say_merge_into_one_program(self):
        diagnostic = self.diagnose(
            '<program><main><print value="1"/><halt/></main></program>\n'
            '<program><main><print value="2"/><halt/></main></program>\n')
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertIn("merge both roots", diagnostic["hint"])

    def test_while_missing_max_on_user_target_says_add_max(self):
        source = program(
            '    <let name="x" value="0"/>\n'
            '    <while test="x &lt; 3">\n'
            '      <set name="x" value="x + 1"/>\n      <print value="x"/>\n'
            '    </while>\n    <halt/>\n')
        diagnostic = self.diagnose(source, target="user")
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertIn('max="64"', diagnostic["hint"])
        self.assertTrue(check(source, target="linux", file="linux.html")["ok"])

    # 8. describe() reports only true alias spellings.
    def test_describe_tag_aliases_exclude_for(self):
        aliases = describe()["tag_aliases"]
        self.assertEqual(aliases, {"elif": "elseif", "main": "onboot",
                                   "program": "kernel"})
        self.assertNotIn("for", aliases)
        schema = describe()
        self.assertEqual(schema["tags"]["for"]["required_attributes"],
                         ["from", "name", "to"])
        self.assertEqual(schema["tags"]["repeat"]["required_attributes"], ["times"])


if __name__ == "__main__":
    unittest.main()
