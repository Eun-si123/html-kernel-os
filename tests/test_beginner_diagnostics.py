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

from compiler.diagnostics import brief, check, describe, render_brief  # noqa: E402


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
            "<halt/>; the browser /live/ guest (no user timer) also allows at "
            "most eight reports.")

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

    def test_while_missing_max_on_kernel_target_says_add_max(self):
        # Owner decision 2026-12-31: only ring0 Kernel (and the untimed browser
        # guest) still needs max=; Linux and timed Ring3 loops run until false.
        source = program(
            '    <let name="x" value="0"/>\n'
            '    <while test="x &lt; 3">\n'
            '      <set name="x" value="x + 1"/>\n      <print value="x"/>\n'
            '    </while>\n    <print value="x"/>\n    <halt/>\n')
        diagnostic = self.diagnose(source.replace("    <halt/>\n", ""), target="kernel")
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertIn('max="64"', diagnostic["hint"])
        self.assertTrue(check(source, target="linux", file="linux.html")["ok"])
        self.assertTrue(check(source, target="user", file="user.html")["ok"])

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


class UX4ConfusionDiagnosticsTest(unittest.TestCase):
    """Confusions found by the M2-UX4 evaluation run (2026-12-30).

    Each hint names the repair, and every hinted repair is compiled here so
    the advice cannot drift from the compiler.
    """

    def diagnose(self, source: str, *, target: str = "linux") -> dict:
        report = check(source, target=target, file="confusion.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def test_print_text_or_number_inside_function_has_a_move_or_bytes_hint(self):
        source = ('<program>\n'
                  '  <function name="square" params="x:u64" returns="u64">\n'
                  '    <print value="x"/>\n'
                  '    <return value="x * x"/>\n'
                  '  </function>\n'
                  '  <main><print value="square(9)"/></main>\n'
                  '</program>\n')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertIn("inside a <function>", diagnostic["message"])
        self.assertIn("<main>", diagnostic["hint"])
        self.assertIn('<print value="buf" length="n"/>', diagnostic["hint"])
        # The hinted repair (move the print to <main>) compiles.
        moved = source.replace('    <print value="x"/>\n', "")
        self.assertTrue(check(moved, target="linux", file="fixed.html")["ok"])
        # Bytes output inside a function stays supported, as the hint says.
        bytes_print = ('<program><function name="f" params="s:bytes" returns="u64">'
                       '<print value="s" length="1"/><return value="1"/></function>'
                       '<main><let name="s" type="bytes" length="4" text="hi"/>'
                       '<print value="f(s)"/></main></program>')
        self.assertTrue(check(bytes_print, target="linux", file="bytes.html")["ok"])

    def test_describe_and_brief_state_the_function_print_boundary(self):
        schema = describe()
        notes = " ".join(schema["notes"])
        self.assertIn('Inside <function>, only bytes <print value="buf" length="n"/> '
                      'is allowed', notes)
        self.assertEqual(schema["capabilities"]["print"]["inside_function_forms"],
                         ["bytes"])
        text = render_brief(brief())
        self.assertIn("Inside <function>, only bytes", text)
        self.assertIn("<main>/<onboot>", text)

    def test_over_deep_struct_field_write_is_a_depth_error_not_a_bad_name(self):
        decls = ('<struct name="A"><field name="v" type="u64"/></struct>'
                 '<struct name="B"><field name="p" type="A"/></struct>'
                 '<struct name="C"><field name="p" type="B"/></struct>'
                 '<struct name="D"><field name="p" type="C"/></struct>'
                 '<struct name="E"><field name="p" type="D"/></struct>')
        source = (f'<program>{decls}<main><let name="p" type="E"/>'
                  '<set name="p.p.p.p.p.v" value="7"/>'
                  '<print value="1"/></main></program>')
        # Kernel/Ring3 keep 4 levels; Linux allows 32 (owner decision 2026-12-31).
        diagnostic = self.diagnose(source, target="user")
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertEqual(diagnostic["message"],
                         "p.p.p.p.p.v nests deeper than 4 struct levels")
        self.assertNotIn("invalid variable name", diagnostic["message"])
        self.assertIn("Flatten one level", diagnostic["hint"])
        self.assertNotIn("Korean", diagnostic["hint"])
        # The same target at the legal 4-level depth still compiles.
        legal_decls = ('<struct name="A"><field name="p" type="B"/></struct>'
                       '<struct name="B"><field name="p" type="C"/></struct>'
                       '<struct name="C"><field name="p" type="D"/></struct>'
                       '<struct name="D"><field name="v" type="u64"/></struct>')
        legal = (f'<program>{legal_decls}<main><let name="p" type="A"/>'
                 '<set name="p.p.p.p.v" value="7"/>'
                 '<print value="p.p.p.p.v"/></main></program>')
        self.assertTrue(check(legal, target="linux", file="legal.html")["ok"])
        self.assertTrue(check(source, target="linux", file="deep.html")["ok"])

    def test_implicit_statements_mixed_with_function_say_wrap_in_main(self):
        source = ('<program>\n'
                  '  <print>start</print>\n'
                  '  <function name="one" params="" returns="u64">\n'
                  '    <return value="1"/>\n'
                  '  </function>\n'
                  '</program>\n')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(diagnostic["message"],
                         "implicit program statements cannot mix with <main> or <function>")
        self.assertIn("<main>", diagnostic["hint"])
        self.assertIn("<function>", diagnostic["hint"])
        fixed = ('<program>\n'
                 '  <function name="one" params="" returns="u64">\n'
                 '    <return value="1"/>\n'
                 '  </function>\n'
                 '  <main>\n    <print>start</print>\n  </main>\n'
                 '</program>\n')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_struct_array_parameter_hint_names_numeric_arrays_or_one_struct(self):
        source = ('<program>\n'
                  '  <struct name="Point">'
                  '<field name="x" type="i64"/><field name="y" type="i64"/></struct>\n'
                  '  <function name="sum_x" params="pts:Point[],n:u64" returns="i64">\n'
                  '    <return value="n"/>\n'
                  '  </function>\n'
                  '  <main><print value="sum_x(1, 1)"/></main>\n'
                  '</program>\n')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("bad typed parameter 'pts:Point[]'", diagnostic["message"])
        self.assertIn("numeric array", diagnostic["hint"])
        self.assertIn('params="p:Point"', diagnostic["hint"])
        self.assertNotIn("ASCII", diagnostic["hint"])
        # The hinted numeric-array parameter compiles on Linux.
        fixed = ('<program><function name="sum" params="pts:u64[],n:u64" returns="u64">'
                 '<return value="pts[0] + n"/></function>'
                 '<main><array name="a" type="u64" values="3, 4"/>'
                 '<print value="sum(a, 1)"/></main></program>')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_missing_parameter_type_hint_lists_the_real_types(self):
        source = ('<program><function name="f" params="x" returns="u64">'
                  '<return value="1"/></function>'
                  '<main><print value="f(1)"/></main></program>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("bad typed parameter 'x'", diagnostic["message"])
        self.assertIn("name:type", diagnostic["hint"])
        for type_name in ("u32", "u64", "i32", "i64", "bool"):
            self.assertIn(type_name, diagnostic["hint"])
        self.assertNotIn("ASCII", diagnostic["hint"])


class AttributeTypoDiagnosticsTest(unittest.TestCase):
    """PR-M3: a misspelled attribute name names the attribute it meant.

    The suggestion is prepended to the existing `Allowed attributes: ...`
    sentence, so callers that assert the list still match, and a name that is
    far from every allowed attribute keeps the hint byte-for-byte as before.
    """

    def diagnose(self, source: str) -> dict:
        report = check(source, target="linux", file="attrs.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def test_let_attribute_typo_suggests_value(self):
        diagnostic = self.diagnose(program(
            '    <let name="x" valu="1"/>\n    <print value="x"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertEqual(diagnostic["message"],
                         "invalid attributes on <let>; unknown=['valu'], missing=[]")
        self.assertTrue(diagnostic["hint"].startswith("Did you mean 'value'? "))
        self.assertIn("Allowed attributes: count, length, name, text, type, value.",
                      diagnostic["hint"])
        fixed = program(
            '    <let name="x" value="1"/>\n    <print value="x"/>\n    <halt/>\n')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_print_attribute_typo_suggests_value(self):
        diagnostic = self.diagnose(program(
            '    <let name="x" value="1"/>\n    <print valu="x"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertEqual(
            diagnostic["hint"],
            "Did you mean 'value'? Allowed attributes: length, newline, offset, "
            "stream, value. Use documented names and quoted values; value semantics "
            "are target-specific.")

    def test_far_attribute_name_keeps_the_plain_allowed_list(self):
        diagnostic = self.diagnose(program(
            '    <let name="x" zzzz="1"/>\n    <print value="x"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertEqual(diagnostic["message"],
                         "invalid attributes on <let>; unknown=['zzzz'], missing=[]")
        self.assertEqual(
            diagnostic["hint"],
            "Allowed attributes: count, length, name, text, type, value. Use "
            "documented names and quoted values; value semantics are target-specific.")
        self.assertNotIn("Did you mean", diagnostic["hint"])

    def test_non_attribute_word_like_colour_is_not_forced_into_a_suggestion(self):
        diagnostic = self.diagnose(program(
            '    <print value="42" colour="red"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertNotIn("Did you mean", diagnostic["hint"])
        self.assertTrue(diagnostic["hint"].startswith("Allowed attributes: "))

    def test_missing_attribute_without_unknown_keeps_the_plain_list(self):
        # unknown=[] has no misspelling to suggest, so the hint stays as it was.
        diagnostic = self.diagnose(program(
            '    <let value="1"/>\n    <print value="1"/>\n    <halt/>\n'))
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertEqual(diagnostic["message"],
                         "invalid attributes on <let>; unknown=[], missing=['name']")
        self.assertEqual(
            diagnostic["hint"],
            "Allowed attributes: count, length, name, text, type, value. Use "
            "documented names and quoted values; value semantics are target-specific.")
        # The kernel <while> missing max= keeps its dedicated hint too.
        report = check(program(
            '    <let name="x" value="1"/>\n    <while test="x &lt; 2">'
            '<set name="x" value="x + 1"/></while>\n    <halt/>\n'),
            target="kernel", file="kernel.html")
        missing = report["diagnostics"][0]
        self.assertEqual(missing["code"], "HK102_ATTRS")
        self.assertNotIn("Did you mean", missing["hint"])
        self.assertIn('max="64"', missing["hint"])


if __name__ == "__main__":
    unittest.main()
    unittest.main()
