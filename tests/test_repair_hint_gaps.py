"""PR-M4: repair hints for the remaining common human and agent mistakes.

Four `compiler/diagnostics.py` hint gaps stay closed here. Each rejection keeps
its existing message text and code (harnesses key on them); only the hint
becomes specific, and every repair the hint names is compiled by this file
against the canonical compiler:

  * a misspelled struct field (`p.xx` -> `Did you mean 'x'?`, nested
    `o.tl.xx` -> `Did you mean 'tl.x'?`; a far name gets no suggestion),
  * a function call with the wrong arity, now naming the declared parameters
    and whether to add or remove arguments,
  * a value-returning `<function>` whose last top-level statement is not a
    `<return value="..."/>`, now naming the return type and an example,
  * a bool/comparison passed to a numeric parameter, and two different
    integer widths mixed without an explicit conversion.

`compiler/diagnostics.py` is also published in the browser compiler bundle
under the 128 KiB per-file bound, so the hints are deliberately compact and
`describe()` itself is untouched.

Regression (`StructFieldMessageNotATypo`): the PR-M4 field-typo regex is only
used when its `has no field '...'; it declares ...` shape matches, so the two
other messages that contain the substring `has no field` — `... has no fields`
(a path through an integer field) and `has no field order` (a struct `<`
comparison) — return their own `HK202_TYPE` diagnostic and hint instead of
crashing `check()` with `AttributeError` on a `None` regex match.
"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.diagnostics import check  # noqa: E402

POINT = ('<struct name="Point"><field name="x" type="u64"/>'
         '<field name="y" type="u64"/></struct>')
NESTED = ('<struct name="Inner"><field name="x" type="u64"/></struct>'
          '<struct name="Outer"><field name="tl" type="Inner"/>'
          '<field name="n" type="u64"/></struct>')


def program(declarations: str, body: str) -> str:
    return f'<program>{declarations}<main>{body}<halt/></main></program>\n'


def function(name: str, params: str, returns: str, body: str) -> str:
    return (f'<function name="{name}" params="{params}" returns="{returns}">'
            f'{body}</function>')


class StructFieldTypoHints(unittest.TestCase):
    """Gap 1: a misspelled struct field names the field it meant."""

    def diagnose(self, source: str) -> dict:
        report = check(source, target="linux", file="field.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def test_flat_field_typo_suggests_the_declared_field(self):
        source = program(POINT, '<let name="p" type="Point"/>'
                                '<print value="p.xx"/>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertEqual(diagnostic["message"],
                         "struct Point has no field 'xx'; it declares x, y")
        self.assertEqual(
            diagnostic["hint"],
            "Did you mean 'x'? Read or write one member path that ends at an "
            "integer field (p.x, p.inner.x, p[index].inner.x).")
        self.assertTrue(check(source.replace("p.xx", "p.x"), target="linux",
                              file="fixed.html")["ok"])

    def test_set_field_typo_suggests_the_second_field(self):
        source = program(POINT, '<let name="p" type="Point"/>'
                                '<set name="p.yy" value="1"/>'
                                '<print value="p.x"/>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["message"],
                         "struct Point has no field 'yy'; it declares x, y")
        self.assertTrue(diagnostic["hint"].startswith("Did you mean 'y'? "))
        fixed = source.replace("p.yy", "p.y").replace(
            '<print value="p.x"/>', '<print value="p.y"/>')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_nested_field_typo_suggests_the_full_leaf_path(self):
        source = program(NESTED, '<let name="o" type="Outer"/>'
                                 '<print value="o.tl.xx"/>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["message"],
                         "struct Outer has no field 'tl.xx'; it declares tl.x, n")
        self.assertTrue(diagnostic["hint"].startswith("Did you mean 'tl.x'? "))
        self.assertTrue(check(source.replace("o.tl.xx", "o.tl.x"), target="linux",
                              file="fixed.html")["ok"])

    def test_far_field_names_get_no_bogus_suggestion(self):
        # Negative: only a close spelling gets "Did you mean"; a far name keeps
        # the plain member-path advice.
        plain = ("Read or write one member path that ends at an integer field "
                 "(p.x, p.inner.x, p[index].inner.x).")
        for source in (
                program(POINT, '<let name="p" type="Point"/>'
                               '<print value="p.zz"/>'),
                program(NESTED, '<let name="o" type="Outer"/>'
                                '<print value="o.tl.qq"/>'),
                program(NESTED, '<let name="o" type="Outer"/>'
                                '<print value="o.tl.n.x"/>')):
            with self.subTest(source=source):
                diagnostic = self.diagnose(source)
                self.assertEqual(diagnostic["code"], "HK202_TYPE")
                self.assertNotIn("Did you mean", diagnostic["hint"])
                self.assertEqual(diagnostic["hint"], plain)


class FunctionArityHints(unittest.TestCase):
    """Gap 2: a wrong call arity shows the expected parameters vs actual."""

    def diagnose(self, source: str) -> dict:
        report = check(source, target="linux", file="arity.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def test_too_few_arguments_names_the_declared_parameters(self):
        source = ('<program>'
                  + function("add", "a:u64,b:u64", "u64",
                             '<return value="a + b"/>')
                  + '<main><print value="add(1)"/><halt/></main></program>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(diagnostic["message"],
                         "function 'add' expects 2 arguments; got 1")
        self.assertEqual(
            diagnostic["hint"],
            "'add' expects 2 parameters (a:u64,b:u64); got 1. "
            "Pass one argument per parameter.")
        self.assertTrue(check(source.replace("add(1)", "add(1, 2)"),
                              target="linux", file="fixed.html")["ok"])

    def test_too_many_arguments_says_to_remove_extras(self):
        source = ('<program>'
                  + function("add", "a:u64,b:u64", "u64",
                             '<return value="a + b"/>')
                  + '<main><print value="add(1, 2, 3)"/><halt/></main></program>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["message"],
                         "function 'add' expects 2 arguments; got 3")
        self.assertEqual(
            diagnostic["hint"],
            "'add' expects 2 parameters (a:u64,b:u64); got 3. "
            "Remove the extra argument(s).")
        self.assertTrue(check(source.replace("add(1, 2, 3)", "add(1, 2)"),
                              target="linux", file="fixed.html")["ok"])

    def test_single_and_zero_parameter_functions_read_naturally(self):
        one = ('<program>' + function("f", "a:u64", "u64", '<return value="a"/>')
               + '<main><print value="f()"/><halt/></main></program>')
        diagnostic = self.diagnose(one)
        self.assertEqual(
            diagnostic["hint"],
            "'f' expects 1 parameter (a:u64); got 0. "
            "Pass one argument per parameter.")
        self.assertTrue(check(one.replace("f()", "f(1)"), target="linux",
                              file="fixed.html")["ok"])
        zero = ('<program>' + function("g", "", "u64", '<return value="1"/>')
                + '<main><print value="g(1)"/><halt/></main></program>')
        diagnostic = self.diagnose(zero)
        self.assertEqual(
            diagnostic["hint"],
            "'g' expects 0 parameters; got 1. Remove the extra argument(s).")
        self.assertTrue(check(zero.replace("g(1)", "g()"), target="linux",
                              file="fixed.html")["ok"])

    def test_struct_parameter_call_lists_both_declared_parameters(self):
        source = ('<program>' + POINT
                  + function("f", "p:Point,n:u64", "u64", '<return value="n"/>')
                  + '<main><let name="p" type="Point"/>'
                    '<print value="f(p)"/><halt/></main></program>')
        diagnostic = self.diagnose(source)
        self.assertEqual(
            diagnostic["hint"],
            "'f' expects 2 parameters (p:Point,n:u64); got 1. "
            "Pass one argument per parameter.")
        fixed = source.replace("f(p)", "f(p, 1)")
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_matching_arity_gets_no_arity_hint(self):
        # Negative: the same function called with the right count compiles.
        source = ('<program>'
                  + function("add", "a:u64,b:u64", "u64",
                             '<return value="a + b"/>')
                  + '<main><print value="add(1, 2)"/><halt/></main></program>')
        self.assertTrue(check(source, target="linux", file="ok.html")["ok"])


class MissingReturnHints(unittest.TestCase):
    """Gap 3: a value-returning <function> without a final top-level return."""

    def diagnose(self, source: str) -> dict:
        report = check(source, target="linux", file="return.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def test_numeric_function_names_the_return_example(self):
        source = ('<program>'
                  + function("f", "x:u64", "u64",
                             '<let name="y" value="x"/>')
                  + '<main><print value="f(1)"/><halt/></main></program>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(
            diagnostic["message"],
            '<function> must end with a top-level <return value="..."/>')
        self.assertEqual(
            diagnostic["hint"],
            "'f' returns u64: add <return value=\"0\"/> as the last top-level "
            "statement.")
        fixed = source.replace('</function>', '<return value="0"/></function>')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_bool_function_suggests_a_bool_literal(self):
        source = ('<program>'
                  + function("f", "x:u64", "bool",
                             '<let name="y" value="x"/>')
                  + '<main><print value="1"/><halt/></main></program>')
        diagnostic = self.diagnose(source)
        self.assertEqual(
            diagnostic["hint"],
            "'f' returns bool: add <return value=\"true\"/> as the last "
            "top-level statement.")
        fixed = source.replace('</function>',
                               '<return value="true"/></function>')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_struct_function_suggests_a_struct_value(self):
        source = ('<program>' + POINT
                  + function("f", "x:u64", "Point", '<let name="q" type="Point"/>')
                  + '<main><print value="f(1)"/><halt/></main></program>')
        # The function is refused before the <main> print type is checked.
        diagnostic = self.diagnose(source)
        self.assertEqual(
            diagnostic["hint"],
            "'f' returns Point: add <return value=\"p\"/> (Point p) as the "
            "last top-level statement.")
        fixed = ('<program>' + POINT
                 + function("f", "x:u64", "Point",
                            '<let name="p" type="Point"/>'
                            '<set name="p.x" value="x"/>'
                            '<return value="p"/>')
                 + '<main><let name="q" type="Point" value="f(1)"/>'
                   '<print value="q.x"/><halt/></main></program>')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_conditional_return_alone_still_needs_the_final_return(self):
        source = ('<program>'
                  + function("f", "x:u64", "u64",
                             '<if test="x &gt; 1"><return value="x"/></if>')
                  + '<main><print value="f(1)"/><halt/></main></program>')
        diagnostic = self.diagnose(source)
        self.assertTrue(diagnostic["hint"].startswith("'f' returns u64: "))
        fixed = source.replace('</function>',
                               '<return value="0"/></function>')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_void_function_needs_no_return(self):
        # Negative: a returns="void" function compiles without a <return/>.
        source = ('<program>'
                  + function("f", "x:u64", "void", '<let name="y" value="x"/>')
                  + '<main><call value="f(1)"/><print value="1"/>'
                    '<halt/></main></program>')
        self.assertTrue(check(source, target="linux", file="void.html")["ok"])


class TypeMismatchHints(unittest.TestCase):
    """Gap 4: bool-to-number arguments and mixed integer widths."""

    def diagnose(self, source: str) -> dict:
        report = check(source, target="linux", file="types.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def test_bool_argument_to_numeric_parameter_explains_condition(self):
        source = ('<program>' + function("f", "a:u64", "u64",
                                         '<return value="a"/>')
                  + '<main><let name="t" type="bool" value="true"/>'
                    '<print value="f(t)"/><halt/></main></program>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(diagnostic["message"], "function arguments must be u64")
        self.assertEqual(
            diagnostic["hint"],
            "A bool or comparison is a condition, not a number, but this "
            'parameter is u64. Pass a u64 value, or declare it params="b:bool".')
        fixed = ('<program>' + function("f", "b:bool", "u64",
                                         '<return value="1"/>')
                 + '<main><let name="t" type="bool" value="true"/>'
                   '<print value="f(t)"/><halt/></main></program>')
        self.assertTrue(check(fixed, target="linux", file="fixed.html")["ok"])

    def test_comparison_argument_to_u32_parameter_gets_the_same_repair(self):
        source = ('<program>' + function("f", "a:u32", "u32",
                                         '<return value="a"/>')
                  + '<main><print value="f(1 &gt; 2)"/><halt/></main></program>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["message"], "function arguments must be u32")
        self.assertIn("condition, not a number", diagnostic["hint"])
        self.assertIn("u32", diagnostic["hint"])
        self.assertIn('params="b:bool"', diagnostic["hint"])

    def test_mixed_integer_widths_name_both_conversions(self):
        source = program("", '<let name="x" type="u32" value="1"/>'
                             '<let name="y" value="2"/>'
                             '<print value="x + y"/>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(diagnostic["message"],
                         "cannot mix u32 and u64 without an explicit conversion")
        self.assertEqual(
            diagnostic["hint"],
            "Use one type: convert one operand (u32(y) or u64(x)), or declare "
            "both the same type.")
        self.assertTrue(check(program("", '<let name="x" type="u32" value="1"/>'
                                          '<let name="y" value="2"/>'
                                          '<print value="x + u32(y)"/>'),
                              target="linux", file="fixed.html")["ok"])
        self.assertTrue(check(program("", '<let name="x" type="u32" value="1"/>'
                                          '<let name="y" type="u32" value="2"/>'
                                          '<print value="x + y"/>'),
                              target="linux", file="fixed2.html")["ok"])

    def test_same_width_and_literal_operands_still_compile(self):
        # Negative: one type everywhere needs no conversion, and an integer
        # literal adapts to the other operand's width.
        self.assertTrue(check(program("", '<let name="x" type="u32" value="1"/>'
                                          '<print value="x + 2"/>'),
                              target="linux", file="literal.html")["ok"])


class StructFieldMessageNotATypo(unittest.TestCase):
    """Regression: 'has no field' also matches two non-typo struct messages.

    `p.x.y` (a path through an integer field) ends in `has no fields` and a
    struct `<` refusal says `has no field order`. Neither names a field in the
    `has no field 'xx'; it declares ...` shape, so the typo-suggestion regex
    must not crash `check()` with AttributeError on a None match.
    """

    WALK = program(POINT, '<let name="p" type="Point"/>'
                          '<print value="p.x.y"/>')
    ORDER = program(POINT, '<let name="a" type="Point"/>'
                           '<let name="b" type="Point"/>'
                           '<print value="a &lt; b"/>')

    def diagnose(self, source: str, target: str = "linux") -> dict:
        report = check(source, target=target, file="struct.html")
        self.assertFalse(report["ok"])
        return report["diagnostics"][0]

    def test_member_path_through_integer_field_returns_type_diagnostic(self):
        for target in ("linux", "user"):
            with self.subTest(target=target):
                diagnostic = self.diagnose(self.WALK, target)
                self.assertEqual(diagnostic["code"], "HK202_TYPE")
                self.assertEqual(
                    diagnostic["message"],
                    "field 'x' of struct Point is u64, not a struct; "
                    "p.x has no fields")
                self.assertEqual(
                    diagnostic["hint"],
                    "Stop the path at the integer field: only a member whose "
                    "type is another declared <struct> has fields of its own.")
                self.assertNotIn("Did you mean", diagnostic["hint"])

    def test_set_member_path_through_integer_field_also_returns_cleanly(self):
        source = program(POINT, '<let name="p" type="Point"/>'
                                '<set name="p.x.y" value="1"/>'
                                '<print value="p.x"/>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("not a struct;", diagnostic["message"])
        self.assertIn("has no fields", diagnostic["message"])
        self.assertIn("Stop the path at the integer field", diagnostic["hint"])

    def test_struct_order_comparison_returns_type_diagnostic_with_hint(self):
        for target in ("linux", "user"):
            with self.subTest(target=target):
                diagnostic = self.diagnose(self.ORDER, target)
                self.assertEqual(diagnostic["code"], "HK202_TYPE")
                self.assertIn("has no field order", diagnostic["message"])
                self.assertEqual(
                    diagnostic["hint"],
                    "Compare one field (a.x < b.x); a whole struct allows only "
                    "== and !=.")
                self.assertNotIn("Did you mean", diagnostic["hint"])

    def test_field_typo_suggestion_still_works_after_the_guard(self):
        # Positive control: the one message shape the regex does own keeps
        # its exact hint and still compiles once the field name is fixed.
        source = program(POINT, '<let name="p" type="Point"/>'
                                '<print value="p.xx"/>')
        diagnostic = self.diagnose(source)
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertEqual(diagnostic["message"],
                         "struct Point has no field 'xx'; it declares x, y")
        self.assertEqual(
            diagnostic["hint"],
            "Did you mean 'x'? Read or write one member path that ends at an "
            "integer field (p.x, p.inner.x, p[index].inner.x).")
        self.assertTrue(check(source.replace("p.xx", "p.x"), target="linux",
                              file="fixed.html")["ok"])


if __name__ == "__main__":
    unittest.main()
