"""Regression tests for the 2027-01-02 frontend audit fixes (F1, F2, F3, F5, F7, F8).

What this proves
----------------
* F1: an <elseif> chain is capped at 4,096 clauses (the Linux <switch> case
  ceiling) while parsing, so a 10,000-clause source is refused in well under a
  second with the same located HK301_BOUNDS diagnostic on both compile_html
  and ir.lower; 4,096 clauses still parse and 4,097 is refused. Inner, alias
  (<elif>) and separate chains are counted per chain.
* F2: a duplicate variable declaration inside a function body uses the same
  message on the C path and the typed IR ("is already declared in this scope").
* F3: indexing or <store>-ing a declared scalar/struct says the variable is
  not an array, while an undeclared name still says "undefined array ...".
* F5: <array values=""> and values="1,,2" name the empty list/item instead of
  reporting a wrong item count.
* F7: an entity-encoded name (htmlk_switch_&#48;) cannot collide with the
  <switch> expression temporary.
* F8: -(-1) folds to +1; -(-9223372036854775808) is refused on i64 and
  accepted on u64; -(-(-1)) is -1.
* Hint classification: the F3 "is not an array" messages report HK202_TYPE,
  the F5 empty/gapped values messages report HK301_BOUNDS, and an undeclared
  array name keeps HK100_COMPILE with an <array name="..."/> hint (plus a
  Did-you-mean for a near declared array name).
* #562 follow-up hint UX: an indexed <set name="x[0]"> target gets a write
  hint instead of a read hint, a close array-name typo suggests replacing the
  misspelled name (never re-declaring the existing array), and the array
  candidate scan accepts single quotes/spacing around '=', ignores HTML
  comments, and only offers arrays visible at the diagnostic's position
  (same or enclosing block, declared earlier).
* #569 follow-up declaration candidates: undefined-variable/function typo
  suggestions accept quoted and spaced name=/params= attributes and ignore
  declarations inside HTML comments.

What this does NOT prove
------------------------
No generated C is compiled or executed here: these tests drive the Python
frontend only (parse, C emission, typed IR lowering, diagnostics).
"""
from __future__ import annotations

import time
import unittest

from compiler import parser_core
from compiler.diagnostics import check, check_with_c, diagnostic_from
from compiler.htmlk import compile_html
from compiler.hint_rules import _declared_names, _function_names
from compiler.ir import lower
from compiler.language import (MAX_ELSEIF_CLAUSES, CompileError, parse)
from compiler.numeric_types import MAX_LINUX_SWITCH_CASES


def elseif_chain_program(count: int, *, inner: bool = False, tag: str = "elseif") -> str:
    """Linux program whose only branch is a ``count``-clause <elseif> chain."""
    head = ('<program><main><let name="x" value="0"/>'
            '<if test="x == 0"><print>zero</print>')
    clauses = "".join(f'<{tag} test="x == {i}"><print value="x"/></{tag}>'
                      for i in range(1, count))
    if inner:
        return head + clauses + '</if><print>end</print></main></program>'
    return head + '</if>' + clauses + '<print>end</print></main></program>'


def both_errors(test: unittest.TestCase, source: str, target: str = "linux") -> tuple[str, str]:
    """The exact CompileError text from compile_html and ir.lower."""
    messages = []
    for run in (lambda: compile_html(source, target=target),
                lambda: lower(source, target=target)):
        with test.assertRaises(CompileError) as caught:
            run()
        messages.append(str(caught.exception))
    return messages[0], messages[1]


class ElseifChainCapTests(unittest.TestCase):
    def test_cap_is_the_linux_switch_case_ceiling(self):
        self.assertEqual(MAX_ELSEIF_CLAUSES, 4096)
        self.assertEqual(MAX_ELSEIF_CLAUSES, MAX_LINUX_SWITCH_CASES)

    def test_4096_clauses_parse_and_4097_is_refused_located(self):
        parse(elseif_chain_program(4_096), target="linux")
        with self.assertRaises(CompileError) as caught:
            parse(elseif_chain_program(4_097), target="linux")
        message = str(caught.exception)
        self.assertIn("line 1, column ", message)
        self.assertIn("an <elseif> chain supports at most 4096 clauses", message)
        diagnostic = diagnostic_from(caught.exception)
        self.assertEqual(diagnostic.code, "HK301_BOUNDS")
        self.assertTrue(diagnostic.hint and "elseif" in diagnostic.hint)

    def test_10000_clauses_reject_fast_and_identically_on_both_frontends(self):
        source = elseif_chain_program(10_000)
        timings = []
        for name, run in (("compile_html", lambda: compile_html(source, target="linux")),
                          ("ir.lower", lambda: lower(source, target="linux"))):
            started = time.perf_counter()
            with self.assertRaises(CompileError) as caught:
                run()
            timings.append((name, time.perf_counter() - started, str(caught.exception)))
        for name, elapsed, _text in timings:
            self.assertLess(elapsed, 1.0, f"{name}: {elapsed:.2f}s")
        self.assertEqual(timings[0][2], timings[1][2])
        self.assertIn("at most 4096 clauses", timings[0][2])
        result, _emitted = check_with_c(source, target="linux", file="t.html")
        self.assertFalse(result["ok"])
        self.assertEqual([item["code"] for item in result["diagnostics"]],
                         ["HK301_BOUNDS"])

    def test_inner_alias_and_separate_chains_count_independently(self):
        old = parser_core.MAX_ELSEIF_CLAUSES
        parser_core.MAX_ELSEIF_CLAUSES = 4
        try:
            # Same 4-clause chain written inside <if> is accepted.
            parse(elseif_chain_program(4, inner=True), target="linux")
            for source in (
                    elseif_chain_program(5, inner=True),
                    elseif_chain_program(5, tag="elif")):
                with self.subTest(source=source[:60]):
                    with self.assertRaisesRegex(CompileError, "at most 4 clauses"):
                        parse(source, target="linux")
            # Two separate 3-clause chains do not pool their clause counts.
            parse('<program><main><let name="x" value="0"/>'
                  '<if test="x == 0"><print>a</print></if>'
                  '<elseif test="x == 1"><print>b</print></elseif>'
                  '<elseif test="x == 2"><print>c</print></elseif>'
                  '<if test="x == 3"><print>d</print></if>'
                  '<elseif test="x == 4"><print>e</print></elseif>'
                  '<print>end</print></main></program>', target="linux")
        finally:
            parser_core.MAX_ELSEIF_CLAUSES = old


class DuplicateDeclarationMessageTests(unittest.TestCase):
    def test_function_body_duplicate_matches_c_and_ir(self):
        source = ('<program><function name="f" params="x:u64" returns="u64">'
                  '<let name="a" value="1"/><let name="a" value="2"/>'
                  '<return value="x"/></function>'
                  '<main><print value="f(1)"/><halt/></main></program>')
        c_message, ir_message = both_errors(self, source)
        self.assertEqual(c_message, ir_message)
        self.assertIn("variable 'a' is already declared in this scope", c_message)


class NotAnArrayMessageTests(unittest.TestCase):
    def assert_both(self, source: str, fragment: str, absent: str = "undefined array"):
        c_message, ir_message = both_errors(self, source)
        self.assertEqual(c_message, ir_message)
        self.assertIn(fragment, c_message)
        self.assertNotIn(absent, c_message)

    def test_scalar_read_and_store_say_not_an_array(self):
        self.assert_both(
            '<program><main><let name="x" value="1"/><print value="x[0]"/>'
            '<print value="1"/><halt/></main></program>',
            "variable 'x' is not an array")
        self.assert_both(
            '<program><main><let name="x" value="1"/>'
            '<store name="x" index="0" value="1"/><print value="1"/>'
            '<halt/></main></program>',
            "variable 'x' is not an array; <store>")

    def test_struct_and_function_local_store_say_not_an_array(self):
        self.assert_both(
            '<program><struct name="P"><field name="a" type="u64"/></struct>'
            '<main><let name="p" type="P"/><print value="p[0]"/>'
            '<print value="1"/><halt/></main></program>',
            "variable 'p' is not an array")
        self.assert_both(
            '<program><function name="f" params="" returns="void">'
            '<let name="x" value="1"/><store name="x" index="0" value="1"/>'
            '</function><main><call value="f()"/><print value="1"/><halt/>'
            '</main></program>',
            "variable 'x' is not an array; <store>")

    def test_undeclared_names_still_say_undefined_array(self):
        for source, name in (
                ('<program><main><print value="y[0]"/><print value="1"/>'
                 '<halt/></main></program>', "y"),
                ('<program><main><store name="y" index="0" value="1"/>'
                 '<print value="1"/><halt/></main></program>', "y")):
            with self.subTest(name=name):
                c_message, ir_message = both_errors(self, source)
                self.assertEqual(c_message, ir_message)
                self.assertIn(f"undefined array '{name}'; declare <array> first",
                              c_message)

    def test_bytes_byte_copied_to_struct_matches_c_wording(self):
        source = ('<program><struct name="P"><field name="a" type="u64"/></struct>'
                  '<main><let name="s" type="bytes" length="8"/>'
                  '<let name="p" type="P" value="s[0]"/><print value="1"/>'
                  '<halt/></main></program>')
        c_message, ir_message = both_errors(self, source)
        self.assertEqual(c_message, ir_message)
        self.assertIn("expected a whole P value but got u64", c_message)

    def test_not_an_array_diagnostics_carry_type_code_and_repair_hint(self):
        scalar = ('<program><main><let name="x" value="1"/>')
        cases = (
            (scalar + '<print value="x[0]"/><print value="1"/><halt/></main></program>',
             "HK202_TYPE", "read x[i]", "<array name=\"x\""),
            (scalar + '<store name="x" index="0" value="1"/><print value="1"/>'
             '<halt/></main></program>',
             "HK202_TYPE", "<set name=\"x\"", "<store"),
        )
        for source, code, first, second in cases:
            with self.subTest(first=first):
                result = check(source, target="linux", file="fixture.html")
                self.assertFalse(result["ok"])
                diagnostic = result["diagnostics"][0]
                self.assertEqual(diagnostic["code"], code)
                self.assertIn(first, diagnostic["hint"])
                self.assertIn(second, diagnostic["hint"])

    def test_indexed_set_gives_a_write_hint_not_a_read_hint(self):
        scalar = ('<program><main><let name="x" value="1"/>'
                  '<set name="x[0]" value="2"/><print value="x"/>'
                  '<halt/></main></program>')
        diagnostic = check(scalar, target="linux", file="fixture.html")["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("cannot assign x[i]", diagnostic["hint"])
        self.assertIn('<set name="x" value="..."/>', diagnostic["hint"])
        self.assertIn('<store name="x" index="i" value="..."/>', diagnostic["hint"])
        self.assertIn("replace its declaration with <array name=\"x\"",
                      diagnostic["hint"])
        self.assertNotIn("cannot be read", diagnostic["hint"])
        struct = ('<program><struct name="Point"><field name="x" type="u64"/></struct>'
                  '<main><let name="p" type="Point"/>'
                  '<set name="p[0].x" value="1"/><print value="p.x"/>'
                  '</main></program>')
        diagnostic = check(struct, target="linux", file="fixture.html")["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("indexed target p[0].x", diagnostic["hint"])
        self.assertIn('<set name="p.x" value="..."/>', diagnostic["hint"])
        self.assertIn("replace the declaration with an <array", diagnostic["hint"])
        self.assertNotIn("cannot be read", diagnostic["hint"])
        nested = ('<program><struct name="In"><field name="y" type="u64"/></struct>'
                  '<struct name="P"><field name="inner" type="In"/></struct>'
                  '<main><let name="p" type="P"/>'
                  '<set name="p[0].inner.y" value="1"/>'
                  '<print value="p.inner.y"/></main></program>')
        diagnostic = check(nested, target="linux", file="fixture.html")["diagnostics"][0]
        self.assertIn('<set name="p.inner.y" value="..."/>', diagnostic["hint"])
        self.assertNotIn("cannot be read", diagnostic["hint"])

    def test_indexed_struct_field_read_keeps_the_read_hint(self):
        read = ('<program><struct name="P"><field name="x" type="u64"/></struct>'
                '<main><let name="p" type="P"/><print value="p[0].x"/>'
                '<print value="1"/><halt/></main></program>')
        hint = check(read, target="linux", file="fixture.html")["diagnostics"][0]["hint"]
        self.assertIn("cannot be read", hint)
        # A read inside the value= of a <set> is still a read, not a bad target.
        value_read = ('<program><struct name="P"><field name="x" type="u64"/></struct>'
                      '<main><let name="p" type="P"/><let name="a" value="1"/>'
                      '<set name="a" value="p[0].x"/><print value="a"/>'
                      '<halt/></main></program>')
        hint = check(value_read, target="linux", file="fixture.html")["diagnostics"][0]["hint"]
        self.assertIn("cannot be read", hint)
        self.assertNotIn("cannot assign", hint)
        # Even with a valid indexed struct-array LHS, a failing value= read is a read.
        masked = ('<program><struct name="P"><field name="v" type="u64"/></struct>'
                  '<main><array name="rows" type="P" length="2"/>'
                  '<let name="x" value="1"/>'
                  '<set name="rows[0].v" value="x[0].v"/>'
                  '<print value="1"/><halt/></main></program>')
        diagnostic = check(masked, target="linux", file="fixture.html")["diagnostics"][0]
        self.assertIn("variable 'x' is not an array", diagnostic["message"])
        self.assertIn("cannot be read", diagnostic["hint"])
        self.assertNotIn("indexed target", diagnostic["hint"])

    def test_undefined_array_gets_a_declaration_hint_and_typo_suggestion(self):
        source = ('<program><main><print value="y[0]"/><print value="1"/>'
                  '<halt/></main></program>')
        diagnostic = check(source, target="linux", file="fixture.html")["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertIn("<array name=\"y\" values=\"1,2,3\"/>", diagnostic["hint"])
        typo = ('<program><main><array name="vals" values="1,2"/>'
                '<print value="val[0]"/><halt/></main></program>')
        hint = check(typo, target="linux", file="fixture.html")["diagnostics"][0]["hint"]
        self.assertTrue(hint.startswith("Did you mean 'vals'? "), hint)
        self.assertIn("Replace 'val' with the declared array 'vals'", hint)
        self.assertIn("vals[0]", hint)
        self.assertNotIn("Declare it", hint)
        self.assertNotIn('<array name="vals"', hint)
        fixed = typo.replace('value="val[0]"', 'value="vals[0]"')
        self.assertTrue(check(fixed, target="linux", file="fixture.html")["ok"])

    def test_array_candidates_accept_single_quotes_and_spacing_but_not_comments(self):
        for declaration in ("<array name='items' values='1,2,3'/>",
                            '<array name = "items" values="1,2,3"/>',
                            "<array name = 'items' values = '1,2,3'/>"):
            with self.subTest(declaration=declaration):
                source = ('<program><main>' + declaration
                          + '<print value="item[0]"/><halt/></main></program>')
                hint = check(source, target="linux", file="fixture.html")["diagnostics"][0]["hint"]
                self.assertIn("Did you mean 'items'?", hint)
                self.assertNotIn("Declare it", hint)
        for source in (
                '<program><main><!-- <array name="items" values="1,2,3"/> -->'
                '<print value="item[0]"/><halt/></main></program>',
                '<program><main><print value="item[0]"/>'
                '<!-- example: <array name="items" values="1,2,3"/> -->'
                '<halt/></main></program>'):
            with self.subTest(source=source[:70]):
                hint = check(source, target="linux", file="fixture.html")["diagnostics"][0]["hint"]
                self.assertNotIn("Did you mean", hint)
                self.assertIn('<array name="item"', hint)

    def test_array_candidates_respect_function_and_block_scope(self):
        hidden = (
            '<program><function name="make" params="" returns="u64">'
            '<array name="items" values="1,2,3"/><return value="items[0]"/>'
            '</function><main><print value="item[0]"/><halt/></main></program>',
            '<program><main><if test="1 == 1">'
            '  <array name="items" values="1,2,3"/>'
            '  <print value="items[0]"/></if>'
            '<print value="item[0]"/><halt/></main></program>',
            '<program><main><if test="1 == 1">'
            '  <print value="item[0]"/></if>'
            '<array name="items" values="1,2,3"/>'
            '<print value="items[0]"/><halt/></main></program>',
            '<program><main><if test="1 == 1">'
            '  <array name="items" values="1,2,3"/>'
            '  <print value="items[0]"/><else><print value="item[0]"/></else>'
            '</if><print value="1"/></main></program>',
            '<program><main><if test="1 == 1"><print value="1"/>'
            '<elseif test="1 == 2"><array name="items" values="1,2,3"/>'
            '<print value="items[0]"/></elseif>'
            '<else><print value="item[0]"/></else></if></main></program>',
            '<program><main><if test="1 == 1">'
            '  <array name="items" values="1,2,3"/>'
            '  <print value="items[0]"/>'
            '  <if test="1 == 0"/>'
            '  <else><print value="item[0]"/></else>'
            '</if></main></program>',
        )
        for source in hidden:
            with self.subTest(source=source[:70]):
                hint = check(source, target="linux", file="fixture.html")["diagnostics"][0]["hint"]
                self.assertNotIn("Did you mean", hint)
                self.assertIn('<array name="item"', hint)
        visible = ('<program><main><array name="items" values="1,2,3"/>'
                   '<if test="1 == 1"><print value="item[0]"/></if>'
                   '<halt/></main></program>')
        hint = check(visible, target="linux", file="fixture.html")["diagnostics"][0]["hint"]
        self.assertIn("Did you mean 'items'?", hint)

    def test_variable_candidates_accept_quotes_spacing_and_skip_comments(self):
        for declaration in ("<let name='count' value='3'/>",
                            '<let name = "count" value="3"/>',
                            "<let name = 'count' value = '3'/>"):
            with self.subTest(declaration=declaration):
                source = ('<program><main>' + declaration
                          + '<print value="cuont"/><halt/></main></program>')
                diagnostic = check(source, target="linux",
                                   file="fixture.html")["diagnostics"][0]
                self.assertEqual(diagnostic["message"], "undefined variable 'cuont'")
                self.assertIn("Did you mean 'count'?", diagnostic["hint"])
        for source in (
                '<program><main><!-- <let name="count" value="3"/> -->'
                '<print value="cuont"/><halt/></main></program>',
                '<program><main><print value="cuont"/>'
                '<!-- <let name="count" value="3"/> --><halt/></main></program>'):
            with self.subTest(source=source[:60]):
                diagnostic = check(source, target="linux",
                                   file="fixture.html")["diagnostics"][0]
                self.assertNotIn("Did you mean", diagnostic["hint"])
                self.assertIn('<let name="cuont"', diagnostic["hint"])

    def test_function_and_param_candidates_accept_quotes_spacing_and_skip_comments(self):
        for declaration in (
                "<function name='double' params='x:u64' returns='u64'>"
                "<return value='x'/></function>",
                '<function name = "double" params = "x:u64" returns="u64">'
                '<return value="x"/></function>',
                "<function name = 'double' params = 'x:u64' returns = 'u64'>"
                "<return value = 'x'/></function>"):
            with self.subTest(declaration=declaration[:60]):
                source = ('<program>' + declaration
                          + '<main><print value="doubel(2)"/><halt/></main></program>')
                diagnostic = check(source, target="linux",
                                   file="fixture.html")["diagnostics"][0]
                self.assertEqual(diagnostic["message"], "undefined function 'doubel'")
                self.assertIn("Did you mean 'double'?", diagnostic["hint"])
        for params in ("params='count:u64'", 'params = "count:u64"',
                       "params = 'count:u64'"):
            with self.subTest(params=params):
                source = ('<program><function name="f" ' + params + ' returns="u64">'
                          '<return value="coun"/></function><main><print value="1"/>'
                          '<halt/></main></program>')
                diagnostic = check(source, target="linux",
                                   file="fixture.html")["diagnostics"][0]
                self.assertEqual(diagnostic["message"], "undefined variable 'coun'")
                self.assertIn("Did you mean 'count'?", diagnostic["hint"])
        commented_fn = ('<program><!-- <function name="double" params="x:u64" '
                        'returns="u64"><return value="x"/></function> -->'
                        '<main><print value="doubel(2)"/><halt/></main></program>')
        hint = check(commented_fn, target="linux",
                     file="fixture.html")["diagnostics"][0]["hint"]
        self.assertNotIn("Did you mean", hint)
        self.assertIn('<function name="doubel"', hint)
        commented_let = ('<program><function name="f" params="flag:u64" returns="u64">'
                         '<!-- <let name="count" value="1"/> -->'
                         '<return value="coun"/></function><main><print value="1"/>'
                         '<halt/></main></program>')
        hint = check(commented_let, target="linux",
                     file="fixture.html")["diagnostics"][0]["hint"]
        self.assertNotIn("Did you mean", hint)
        self.assertIn('<let name="coun"', hint)

    def test_declaration_scan_uses_parsed_tags_not_raw_regex(self):
        # Comment markers inside quoted attribute values are not comments.
        self.assertEqual(
            _declared_names('<program><main><print value="<!--"/>'
                            '<let name="real" value="1"/>'
                            '<print value="-->"/></main></program>'),
            ["real"])
        # Attribute-like text inside another attribute value is not a declaration.
        self.assertEqual(
            _declared_names('<program><main><let name="real" value="1"/>'
                            '<print title="<let name=\'fake\'/>"/></main></program>'),
            ["real"])
        # Parsed tag and attribute names are case-insensitive.
        self.assertEqual(
            _declared_names('<PROGRAM><MAIN><LET NAME="count" VALUE="1"/>'
                            '</MAIN></PROGRAM>'), ["count"])
        self.assertEqual(_declared_names('<!-- <let name="count"/> -->'), [])
        self.assertEqual(
            _function_names("<function name='double' params='x:u64'/>"), ["double"])
        self.assertEqual(
            _declared_names("<function name='double' params='x:u64'/>"), ["x"])


class EmptyArrayValuesTests(unittest.TestCase):
    def test_empty_and_gapped_values_name_the_real_problem(self):
        cases = (
            ('<array name="a" values=""/>', "array values is empty"),
            ('<array name="a" values="   "/>', "array values is empty"),
            ('<array name="a" values="1,,2"/>', "array values has an empty item"),
            ('<array name="a" values="1,2,"/>', "array values has an empty item"),
            ('<array name="a" values=",1"/>', "array values has an empty item"),
        )
        for declaration, fragment in cases:
            with self.subTest(declaration=declaration):
                source = ('<program><main>' + declaration
                          + '<print value="a[0]"/><halt/></main></program>')
                c_message, ir_message = both_errors(self, source)
                self.assertEqual(c_message, ir_message)
                self.assertIn(fragment, c_message)
                self.assertNotIn("this list has 1", c_message)
                self.assertNotIn("this list has 3", c_message)

    def test_non_integer_token_keeps_the_list_limit_message(self):
        source = ('<program><main><array name="a" values="1, 2.5"/>'
                  '<print value="a[0]"/><halt/></main></program>')
        with self.assertRaisesRegex(
                CompileError,
                r"array values require 1\.\.65536 decimal integer literals "
                r"\(this list has 2\)"):
            compile_html(source, target="linux")

    def test_empty_and_gapped_values_diagnostics_carry_bounds_code_and_hint(self):
        cases = (
            ('<array name="a" values=""/>', 'values="1,2,3"', 'type="u64" length="3"'),
            ('<array name="a" values="1,,2"/>', 'values="1,2,3"', "doubled commas"),
        )
        for declaration, first, second in cases:
            with self.subTest(declaration=declaration):
                source = ('<program><main>' + declaration
                          + '<print value="a[0]"/><halt/></main></program>')
                result = check(source, target="linux", file="fixture.html")
                self.assertFalse(result["ok"])
                diagnostic = result["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
                self.assertIn(first, diagnostic["hint"])
                self.assertIn(second, diagnostic["hint"])


class EntityEncodedSwitchNameTests(unittest.TestCase):
    def test_entity_encoded_name_cannot_collide_with_the_switch_temporary(self):
        for spelling in ("htmlk_switch_0", "htmlk_switch_&#48;"):
            with self.subTest(spelling=spelling):
                source = ('<program><main><let name="x" value="1"/>'
                          '<switch expr="x + 1"><case value="2">'
                          '<print value="1"/></case></switch>'
                          f'<let name="{spelling}" value="5"/>'
                          '<print value="x"/><halt/></main></program>')
                code = compile_html(source, target="linux")
                lower(source, target="linux")
                self.assertIn("htmlk_v_htmlk_switch_1 =", code)
                self.assertIn("htmlk_v_htmlk_switch_0 =", code)


class FoldedUnaryMinusLiteralTests(unittest.TestCase):
    def compile_and_lower(self, source: str) -> str:
        code = compile_html(source, target="linux")
        lower(source, target="linux")
        return code

    @staticmethod
    def let_source(value: str, typ: str | None = None) -> str:
        declared = f' type="{typ}"' if typ else ""
        return (f'<program><main><let name="y"{declared} value="{value}"/>'
                '<print value="y"/><halt/></main></program>')

    def test_double_negation_folds_to_the_positive_literal(self):
        self.assertIn("int64_t htmlk_v_y = INT64_C(1);",
                      self.compile_and_lower(self.let_source("-(-1)", "i64")))
        self.assertIn("uint64_t htmlk_v_y = UINT64_C(1);",
                      self.compile_and_lower(self.let_source("-(-1)", "u64")))
        self.assertIn("uint64_t htmlk_v_y = UINT64_C(1);",
                      self.compile_and_lower(self.let_source("-(-1)")))
        self.assertIn("int64_t htmlk_v_y = (-INT64_C(1));",
                      self.compile_and_lower(self.let_source("-(-(-1))", "i64")))
        self.assertIn("int64_t htmlk_v_y = (-INT64_C(1));",
                      self.compile_and_lower(self.let_source("-(- -1)", "i64")))

    def test_double_negated_int64_min_fits_u64_and_is_refused_on_i64(self):
        message = "integer literal 9223372036854775808 outside i64 range"
        c_message, ir_message = both_errors(
            self, self.let_source("-(-9223372036854775808)", "i64"))
        self.assertEqual(c_message, ir_message)
        self.assertIn(message, c_message)
        self.assertIn("uint64_t htmlk_v_y = UINT64_C(9223372036854775808);",
                      self.compile_and_lower(
                          self.let_source("-(-9223372036854775808)", "u64")))
        # An untyped negative literal is i64, so its double negation defaults to
        # the unsigned literal kind and prints the positive value.
        self.compile_and_lower(
            '<program><main><print value="-(-9223372036854775808)"/>'
            '<halt/></main></program>')

    def test_double_negated_value_outside_target_range_is_refused(self):
        c_message, ir_message = both_errors(
            self, self.let_source("-(-2147483648)", "i32"))
        self.assertEqual(c_message, ir_message)
        self.assertIn("integer literal 2147483648 outside i32 range", c_message)
        c_message, ir_message = both_errors(
            self, self.let_source("-(-(-1))", "u64"))
        self.assertEqual(c_message, ir_message)
        self.assertIn("negative literal requires signed", c_message)


if __name__ == "__main__":
    unittest.main()
