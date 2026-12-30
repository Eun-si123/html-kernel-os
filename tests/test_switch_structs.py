"""M2-UX21 expression power: <switch>/<case>/<default> and struct members.

What this proves
----------------
* A ``<switch expr="...">`` with ``<case value="...">`` and one final
  ``<default>`` is lowered while the parser reads it into the ``<if>/<else>``
  statement tree the language already had, so the generated C for ``kernel``,
  ``linux`` and ``user`` is byte-identical to the hand-written nested spelling,
  the typed IR lowers to the same ``IfIR`` chain, and the direct x86-64 backend
  needs no new instruction: no second conditional form exists below the parser.
* The subject is evaluated exactly once: a subject that is not a bare variable
  or literal is bound to one temporary ``<let>`` in front of the chain, so a call
  or arithmetic subject costs one evaluation, as in C and Zig.
* A case value is an integer literal (decimal or ``0x`` hexadecimal), values are
  unique after conversion, at most one ``<default>`` closes the switch, and a
  case never follows it. Every violation is one positioned diagnostic
  (``HK110_SWITCH``) cataloged in ``htmlk explain``.
* A declared ``<struct>`` is usable as a function parameter (a by-value copy,
  exactly as C copies a struct argument) and as the element type of a fixed
  length ``<array>``, whose element fields are read as ``p[i].x`` and written as
  ``<set name="p[i].x" value="..."/>`` through the same index rule and runtime
  bound guard as a scalar array.
* The generated-C path and the typed IR agree on every source of this subset.
  Linux execution compares direct x86-64 output and faults with GCC
  and independent expected results, including struct parameters and arrays.
  (A whole struct value, added later, is the one form the typed IR refuses by
  name; that is recorded in `tests/test_struct_values.py`.)

What this does NOT prove
------------------------
* No QEMU boot, no Ring3 execution and no physical hardware. Host GCC execution
  runs only in the differential tests (skipped where no ``gcc`` exists).
* Struct parameters are copies; there is no pointer or reference in this
  subset. A struct return and a whole-struct copy were added later (M2-UX23,
  `tests/test_struct_values.py`) on the generated-C path only, and the typed IR
  refuses them by name.
"""
from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler.diagnostics import check, describe
from compiler.htmlk import CompileError, compile_html
from compiler.ir import (
    ArrayDeclIR, ArrayFieldIR, ArraySetFieldIR, ArrayType, BoundsRule, IfIR,
    StructType, Type, lower,
)
from compiler.language import parse
from compiler.native_x86 import compile_source
from scripts.htmlk_fmt import format_source

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
EXAMPLE = EXAMPLES / "switch-structs-kernel.html"
CLI = ROOT / "scripts" / "htmlk.py"
GCC = shutil.which("gcc")
HOST_EXECUTES_X86_64_LINUX = (sys.platform.startswith("linux")
                              and platform.machine() == "x86_64")

POINT = ('<struct name="Point"><field name="x" type="i64"/>'
         '<field name="y" type="i64"/></struct>')
SIGNED = ('<struct name="Signed"><field name="a" type="i32"/>'
          '<field name="b" type="i64"/></struct>')

# The example's stdout: the typed IR evaluation recorded here, reproduced by the
# generated C on a real host CPU in CI (test_example_generated_c_matches_the_
# recorded_output) and by the C kernel corpus.
EXAMPLE_OUTPUT = ("Switch and struct members!\n3\n4\n24\n3\n3\n11\n19\nsix\n"
                  "switch and struct PASS\n")


def kernel(body: str, structs: str = POINT) -> str:
    return f'<kernel arch="x86_64">{structs}<onboot>{body}</onboot></kernel>'


def program(body: str, structs: str = POINT) -> str:
    return f'<program>{structs}<main>{body}</main></program>'


def as_linux(source: str) -> str:
    """The same program written as a Linux application, for host execution."""
    return (source.replace('<kernel arch="x86_64">', "<program>")
            .replace("<kernel>", "<program>")
            .replace("</kernel>", "</program>")
            .replace("<onboot>", "<main>")
            .replace("</onboot>", "</main>"))


def build_c(source: str, work: Path, name: str, target: str = "linux") -> Path:
    c_source = work / f"{name}.c"
    c_source.write_text(compile_html(source, target=target), encoding="utf-8")
    binary = work / name
    result = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         "-fsanitize=undefined", "-fno-sanitize-recover=all",
         str(c_source), "-o", str(binary)],
        capture_output=True, text=True, timeout=90, check=False)
    if result.returncode:  # pragma: no cover - needs a broken gcc
        raise AssertionError("gcc rejected the generated C:\n" + result.stderr)
    return binary


def run_c(source: str, work: Path, name: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(build_c(source, work, name))], capture_output=True,
                          timeout=30, check=False)


def cli(*args: str, cwd: Path | None = None):
    return subprocess.run([sys.executable, str(CLI), *map(str, args)],
                          cwd=cwd or ROOT, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=180)


# --------------------------------------------------------------------------
# The switch is one lowered shape, not a second conditional form
# --------------------------------------------------------------------------

HAND_NESTED = '''<program><main><let name="x" value="3"/>
<if test="x == 1"><print>one</print></if>
<elseif test="x == 3"><print>three</print></elseif>
<else><print>other</print></else>
<halt/></main></program>'''

LOWERED_SWITCH = '''<program><main><let name="x" value="3"/>
<switch expr="x">
  <case value="1"><print>one</print></case>
  <case value="3"><print>three</print></case>
  <default><print>other</print></default>
</switch>
<halt/></main></program>'''

NESTED_IF_ELSE = '''<program><main><let name="x" value="3"/>
<if test="x == 1"><print>one</print>
<else><if test="x == 3"><print>three</print>
<else><print>other</print></else></if></else></if>
<halt/></main></program>'''


class SwitchLoweringTests(unittest.TestCase):
    def test_generated_c_matches_the_hand_nested_if_else_spelling(self) -> None:
        for target in ("kernel", "linux", "user"):
            with self.subTest(target=target):
                body = ("<let name=\"x\" value=\"3\"/>"
                        "<switch expr=\"x\">"
                        "<case value=\"1\"><print>one</print></case>"
                        "<case value=\"3\"><print>three</print></case>"
                        "<default><print>other</print></default></switch>")
                nested = ("<let name=\"x\" value=\"3\"/>"
                          "<if test=\"x == 1\"><print>one</print>"
                          "<else><if test=\"x == 3\"><print>three</print>"
                          "<else><print>other</print></else></if></else></if>")
                if target == "user":
                    body += "<print>done</print><halt/>"
                    nested += "<print>done</print><halt/>"
                source = (program(body) if target != "kernel"
                          else kernel(body))
                expected = (program(nested) if target != "kernel"
                            else kernel(nested))
                self.assertEqual(compile_html(source, target=target),
                                 compile_html(expected, target=target))

    def test_the_switch_tree_is_the_same_if_chain_every_backend_sees(self) -> None:
        typed = lower(LOWERED_SWITCH, target="linux")
        statement = typed.entry[1]
        self.assertIsInstance(statement, IfIR)
        self.assertEqual(statement.test.type, Type.BOOL)
        # case 1 -> then, everything else is the nested alternative.
        self.assertEqual(len(statement.alternative), 1)
        inner = statement.alternative[0]
        self.assertIsInstance(inner, IfIR)
        self.assertEqual(len(inner.alternative), 1)
        self.assertEqual(len(inner.body), 1)
        # The default became the final alternative; no <switch> node survives.
        self.assertEqual([type(node).__name__ for node in typed.statements()
                          if type(node).__name__ == "IfIR"].count("IfIR"), 2)

    def test_a_complex_subject_is_evaluated_once_through_one_temporary(self) -> None:
        source = ('<kernel>' + POINT +
                  '<function name="twice" params="v:i64" returns="i64">'
                  '<return value="v * i64(2)"/></function>'
                  '<onboot><switch expr="twice(3) + i64(1)">'
                  '<case value="7"><print>seven</print></case>'
                  '<case value="9"><print>nine</print></case>'
                  '</switch><halt/></onboot></kernel>')
        generated = compile_html(source)
        body = generated.split("void kernel_main(void) {")[1]
        self.assertEqual(body.count("htmlk_fn_twice("), 1)
        self.assertRegex(generated, r"(?:u?int64_t|int32_t) htmlk_v_htmlk_switch_0 = ")
        parsed = parse(source)
        names = [node.attrs.get("name") for node in parsed.statements]
        self.assertIn("htmlk_switch_0", names,
                      "the subject is bound in front of the chain")

    def test_a_later_binding_with_the_temporary_name_never_collides(self) -> None:
        """A <let> written after a complex <switch> may spell htmlk_switch_0."""
        source = program(
            '<let name="p" type="Point"/><set name="p.x" value="1"/>'
            '<switch expr="p.x + 1"><case value="2"><print value="2"/></case>'
            '<default><print value="0"/></default></switch>'
            '<let name="htmlk_switch_0" type="u64" value="7"/>'
            '<print value="htmlk_switch_0"/>')
        report = check(source, target="linux", file="switch.html")
        self.assertTrue(report["ok"], report)
        parsed = parse(source, target="linux")
        self.assertEqual([node.attrs.get("name") for node in parsed.statements
                          if node.tag == "let"],
                         ["p", "htmlk_switch_1", "htmlk_switch_0"])
        generated = compile_html(source, target="linux")
        self.assertRegex(generated,
                         r"(?:u?int64_t|int32_t) htmlk_v_htmlk_switch_1 = ")
        self.assertIn("uint64_t htmlk_v_htmlk_switch_0 = UINT64_C(7);", generated)
        lower(source, target="linux")
        # A name declared before the switch is avoided as before, and a second
        # complex subject continues past every spelled name.
        earlier = program(
            '<let name="p" type="Point"/><set name="p.x" value="1"/>'
            '<let name="htmlk_switch_0" type="u64" value="5"/>'
            '<switch expr="p.x + 1"><case value="2"><print value="2"/></case></switch>'
            '<switch expr="p.x + 2"><case value="3"><print value="3"/></case></switch>'
            '<print value="htmlk_switch_0"/>')
        names = [node.attrs.get("name")
                 for node in parse(earlier, target="linux").statements
                 if node.tag == "let"]
        self.assertEqual(names, ["p", "htmlk_switch_0", "htmlk_switch_1", "htmlk_switch_2"])
        # The kernel target shares the same parser and temporary naming.
        kernel_source = ('<kernel arch="x86_64"><onboot>'
                         '<switch expr="1 + 2"><case value="3"><print>three</print></case></switch>'
                         '<let name="htmlk_switch_0" type="u64" value="7"/>'
                         '<print value="htmlk_switch_0"/><halt/></onboot></kernel>')
        self.assertIn("htmlk_v_htmlk_switch_1", compile_html(kernel_source))

    def test_a_bare_variable_subject_needs_no_temporary(self) -> None:
        generated = compile_html(kernel('<let name="x" value="1"/>'
                                        '<switch expr="x">'
                                        '<case value="1"><print>one</print></case>'
                                        '</switch><halt/>'))
        self.assertNotIn("htmlk_switch_0", generated)
        self.assertIn("if ((htmlk_v_x == UINT64_C(1)))", generated)

    def test_switch_works_inside_functions_loops_and_other_switches(self) -> None:
        source = ('<kernel>' + POINT +
                  '<function name="kind" params="n:u64" returns="u64">'
                  '<switch expr="n">'
                  '<case value="0"><return value="10"/></case>'
                  '<case value="1"><return value="11"/></case>'
                  '<default><return value="19"/></default>'
                  '</switch><return value="0"/></function>'
                  '<onboot><repeat times="2">'
                  '<switch expr="kind(0) + kind(1)">'
                  '<case value="21">'
                  '<switch expr="1"><case value="1"><print>nested</print></case>'
                  '</switch></case>'
                  '</switch></repeat><halt/></onboot></kernel>')
        generated = compile_html(source)
        self.assertEqual(generated.count("htmlk_print"), len(
            re.findall(r"htmlk_print_[ui]64\(", generated)))
        # Both nests are plain C if statements inside the loop body.
        self.assertGreaterEqual(generated.count("if (("), 4)

    def test_user_target_budget_counts_one_branch_of_the_switch(self) -> None:
        body = ('<let name="x" value="2"/><switch expr="x">'
                '<case value="1"><print>one</print></case>'
                '<case value="2"><print>two</print></case>'
                '<default><print>other</print></default></switch>'
                '<print>done</print><halt/>')
        self.assertIn("void htmlk_user_main(void)",
                      compile_html(program(body), target="user"))

    def test_grammar_metadata_exposes_the_three_new_tags(self) -> None:
        tags = describe()["tags"]
        self.assertEqual(tags["switch"]["required_attributes"], ["expr"])
        self.assertEqual(tags["switch"]["attributes"], ["expr"])
        self.assertIn("onboot", tags["switch"]["parents"])
        self.assertEqual(tags["case"]["parents"], ["switch"])
        self.assertEqual(tags["case"]["required_attributes"], ["value"])
        self.assertEqual(tags["default"]["parents"], ["switch"])
        self.assertEqual(tags["default"]["attributes"], [])
        self.assertEqual(describe()["limits"]["switch_cases"], 64)

    def test_formatter_keeps_the_switch_layout_canonical_and_idempotent(self) -> None:
        messy = ('<program><main><let name="x" value="1"/><switch expr="x">'
                 '<case value="1"><print>one</print></case>'
                 '<default><print>other</print></default></switch><halt/>'
                 '</main></program>')
        result = format_source(messy)
        self.assertIn('<switch expr="x">', result.text)
        self.assertIn('<case value="1">', result.text)
        self.assertIn("<default>", result.text)
        self.assertEqual(format_source(result.text).text, result.text)
        self.assertEqual(format_source(EXAMPLE.read_text(encoding="utf-8")).text,
                         EXAMPLE.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# Switch rejections: one positioned code, explained to the reader
# --------------------------------------------------------------------------

# (label, source, message fragment, diagnostic code)
SWITCH_ERRORS = [
    ("empty switch",
     kernel('<switch expr="1"><default><print>x</print></default></switch>'),
     r"a <switch> needs at least one <case>", "HK110_SWITCH"),
    ("duplicate case value",
     kernel('<let name="x" value="1"/><switch expr="x">'
            '<case value="1"><print>a</print></case>'
            '<case value="0x1"><print>b</print></case></switch>'),
     r"duplicate <case> value 0x1 in one <switch>", "HK110_SWITCH"),
    ("default not last",
     kernel('<let name="x" value="1"/><switch expr="x">'
            '<default><print>b</print></default>'
            '<case value="1"><print>a</print></case></switch>'),
     r"<case> cannot follow the final <default>", "HK110_SWITCH"),
    ("two defaults",
     kernel('<let name="x" value="1"/><switch expr="x">'
            '<case value="1"><print>a</print></case>'
            '<default><print>b</print></default>'
            '<default><print>c</print></default></switch>'),
     r"a <switch> may contain at most one <default>", "HK110_SWITCH"),
    ("case value is a name",
     kernel('<let name="x" value="1"/><switch expr="x">'
            '<case value="x"><print>a</print></case></switch>'),
     r"<case> value 'x' must be an integer literal", "HK110_SWITCH"),
    ("case value is an expression",
     kernel('<let name="x" value="1"/><switch expr="x">'
            '<case value="1 + 1"><print>a</print></case></switch>'),
     r"<case> value '1 \+ 1' must be an integer literal", "HK110_SWITCH"),
    ("case outside a switch",
     kernel('<case value="1"><print>a</print></case>'),
     r"<case> is not allowed under <onboot>", "HK101_TAG"),
    ("default outside a switch",
     kernel('<default><print>a</print></default>'),
     r"<default> is not allowed under <onboot>", "HK101_TAG"),
    ("else after a switch",
     kernel('<let name="x" value="1"/><switch expr="x">'
            '<case value="1"><print>a</print></case>'
            '</switch><else><print>b</print></else>'),
     r"an <else> cannot continue a <switch>", "HK108_CHAIN"),
    ("elseif after a switch",
     kernel('<let name="x" value="1"/><switch expr="x">'
            '<case value="1"><print>a</print></case>'
            '</switch><elseif test="x == 2"><print>b</print></elseif>'),
     r"an <elseif> cannot continue a <switch>", "HK108_CHAIN"),
    ("switch without expr",
     kernel('<switch><case value="1"><print>a</print></case></switch>'),
     r"invalid attributes on <switch>; unknown=\[\], missing=\['expr'\]",
     "HK102_ATTRS"),
    ("case without value",
     kernel('<switch expr="1"><case><print>a</print></case></switch>'),
     r"invalid attributes on <case>; unknown=\[\], missing=\['value'\]",
     "HK102_ATTRS"),
    ("a nested switch still needs its own expr",
     kernel('<let name="x" value="1"/><switch expr="x">'
            '<case value="1"><switch><case value="1"><print>a</print></case>'
            '</switch></case></switch>'),
     r"invalid attributes on <switch>; unknown=\[\], missing=\['expr'\]",
     "HK102_ATTRS"),
]


class SwitchRejectionTests(unittest.TestCase):
    def message(self, source: str) -> str:
        with self.assertRaises(CompileError) as caught:
            compile_html(source)
        return str(caught.exception)

    def test_each_invalid_switch_is_one_positioned_diagnostic(self) -> None:
        for label, source, fragment, _code in SWITCH_ERRORS:
            with self.subTest(label=label):
                message = self.message(source)
                self.assertRegex(message, r"^line \d+, column \d+: ")
                self.assertRegex(message, fragment)

    def test_the_typed_ir_rejects_exactly_the_same_sources(self) -> None:
        for label, source, _fragment, _code in SWITCH_ERRORS:
            with self.subTest(label=label):
                self.assertEqual(self.message(source),
                                 self._lower_message(source))

    def _lower_message(self, source: str) -> str:
        with self.assertRaises(CompileError) as caught:
            lower(source, target="linux")
        return str(caught.exception)

    def test_switch_rejections_carry_their_documented_code_and_hint(self) -> None:
        for label, source, _fragment, code in SWITCH_ERRORS:
            with self.subTest(label=label):
                report = check(source, target="linux", file="<switch>")
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], code)
                if code == "HK110_SWITCH":
                    self.assertIn("at most one final <default>", diagnostic["hint"])
                elif code == "HK108_CHAIN":
                    self.assertIn("cannot continue a <switch>", diagnostic["message"])

    def test_switch_case_limit_is_exact(self) -> None:
        cases = "".join(f'<case value="{i}"><print value="{i}"/></case>'
                        for i in range(64))
        accepted = kernel(f'<let name="x" value="1"/><switch expr="x">'
                          f'{cases}</switch><halt/>')
        self.assertIn("void kernel_main(void)", compile_html(accepted))
        over = cases + '<case value="64"><print value="64"/></case>'
        with self.assertRaises(CompileError) as caught:
            compile_html(kernel(f'<let name="x" value="1"/><switch expr="x">'
                                f'{over}</switch><halt/>'))
        self.assertIn("at most 64 <case>", str(caught.exception))

    def test_a_case_value_outside_the_subject_type_is_refused(self) -> None:
        source = kernel('<let name="x" type="u32" value="1"/>'
                        '<switch expr="x">'
                        '<case value="4294967296"><print>a</print></case>'
                        '</switch><halt/>')
        with self.assertRaises(CompileError) as caught:
            compile_html(source)
        self.assertIn("outside u32 range", str(caught.exception))
        report = check(source, target="linux", file="<case-range>")
        self.assertEqual(report["diagnostics"][0]["code"], "HK202_TYPE")

    def test_a_negative_case_matches_a_signed_subject_only(self) -> None:
        signed = kernel('<let name="x" type="i64" value="-1"/>'
                        '<switch expr="x">'
                        '<case value="-1"><print>minus</print></case>'
                        '<default><print>other</print></default>'
                        '</switch><halt/>')
        self.assertIn("if ((htmlk_v_x == (-INT64_C(1))))", compile_html(signed))
        unsigned = kernel('<let name="x" value="1"/><switch expr="x">'
                          '<case value="-1"><print>minus</print></case>'
                          '</switch><halt/>')
        with self.assertRaises(CompileError) as caught:
            compile_html(unsigned)
        self.assertIn("negative literal requires signed", str(caught.exception))


# --------------------------------------------------------------------------
# Struct parameters: a by-value copy, declared and checked like a scalar
# --------------------------------------------------------------------------

PARAM_PROGRAM = ('<kernel>' + POINT +
                 '<function name="area" params="p:Point, scale:i64" returns="i64">'
                 '<set name="p.x" value="p.x * scale"/>'
                 '<return value="p.x * p.y"/></function>'
                 '<function name="shifted" params="p:Point" returns="i64">'
                 '<set name="p.y" value="p.y + i64(1)"/>'
                 '<return value="area(p, 1)"/></function>'
                 '<onboot><let name="q" type="Point"/>'
                 '<set name="q.x" value="3"/><set name="q.y" value="4"/>'
                 '<print value="area(q, 2)"/><print value="q.x"/>'
                 '<print value="q.y"/><print value="shifted(q)"/>'
                 '<print value="q.y"/><halt/></onboot></kernel>')


class StructParameterTests(unittest.TestCase):
    def test_generated_c_declares_the_struct_type_by_value(self) -> None:
        generated = compile_html(PARAM_PROGRAM)
        self.assertIn("int64_t htmlk_fn_area(struct htmlk_struct_Point htmlk_v_p, "
                      "int64_t htmlk_v_scale);", generated)
        self.assertIn("htmlk_fn_area(htmlk_v_q, INT64_C(2))", generated)
        self.assertIn("htmlk_fn_area(htmlk_v_p, INT64_C(1))", generated)

    def test_the_browser_ir_schema_carries_them_since_m2_ux28(self) -> None:
        """M2-UX28: struct parameters, values and struct arrays all export."""
        from scripts.ir_export import export_source
        param = ('<program>' + POINT +
                 '<function name="f" params="p:Point" returns="i64">'
                 '<return value="1"/></function>'
                 '<main><print>ok</print><halt/></main></program>')
        called = ('<program>' + POINT +
                  '<function name="f" params="p:Point" returns="i64">'
                  '<return value="p.x"/></function>'
                  '<main><let name="q" type="Point"/><print value="f(q)"/>'
                  '<halt/></main></program>')
        array = ('<program>' + POINT + '<main>'
                 '<array name="pts" type="Point" length="2"/>'
                 '<set name="pts[0].x" value="1"/><print value="pts[0].x"/>'
                 '<halt/></main></program>')
        for source in (param, called, array):
            document = export_source(source)
            self.assertEqual(document["schema_version"], 2)
            self.assertEqual([declaration["name"] for declaration in document["structs"]],
                             ["Point"])
        # A by-value parameter is a struct-typed binding, and a call that passes
        # it carries the same whole value the direct backends copy.
        document = export_source(called)
        self.assertEqual(document["functions"][0]["params"][0]["type"]["kind"], "struct")
        self.assertEqual(document["entry"][1]["value"]["args"][0]["type"], "struct:Point")
        # A struct array is one element type plus a length; the element's field
        # list is the slot table every access reads.
        document = export_source(array)
        declared = [node for node in document["entry"] if node["kind"] == "array_decl"][0]
        self.assertEqual(declared["binding"]["type"]["length"], 2)
        self.assertEqual(declared["binding"]["type"]["element"]["name"], "Point")

    def test_the_typed_ir_records_a_struct_parameter_type(self) -> None:
        typed = lower(PARAM_PROGRAM, target="kernel")
        area = typed.function("area")
        self.assertEqual([(p.name, type(p.type).__name__) for p in area.params],
                         [("p", "StructType"), ("scale", "Type")])
        self.assertIsInstance(area.params[0].type, StructType)
        self.assertEqual(area.params[0].type.name, "Point")

    def test_a_function_field_write_stays_local_to_the_copy(self) -> None:
        generated = compile_html(PARAM_PROGRAM)
        # The parameter is written through its own slots, never through q.
        functions = generated.split("void kernel_main(void)")[0]
        self.assertNotIn("htmlk_v_q", functions)
        self.assertIn("htmlk_v_p.htmlk_f_x = (uint64_t)(int64_t)", functions)
        self.assertIn("htmlk_v_p.htmlk_f_x = (uint64_t)(int64_t)"
                      "(htmlk_mul_i64(", generated)

    def test_a_struct_parameter_can_be_written_in_nested_control_flow(self) -> None:
        source = ('<kernel>' + POINT +
                  '<function name="pick" params="p:Point, flag:u64" returns="i64">'
                  '<switch expr="flag">'
                  '<case value="1"><set name="p.x" value="p.x + i64(10)"/></case>'
                  '<default><set name="p.y" value="p.y + i64(20)"/></default>'
                  '</switch>'
                  '<return value="p.x + p.y"/></function>'
                  '<onboot><let name="q" type="Point"/>'
                  '<set name="q.x" value="1"/><set name="q.y" value="2"/>'
                  '<print value="pick(q, 1)"/><print value="pick(q, 0)"/>'
                  '<print value="q.x"/><halt/></onboot></kernel>')
        generated = compile_html(source)
        self.assertIn("if ((htmlk_v_flag == UINT64_C(1)))", generated)

    def test_rejections_name_the_contract(self) -> None:
        cases = [
            ("a number argument",
             '<kernel>' + POINT + '<function name="f" params="p:Point" '
             'returns="i64"><return value="p.x"/></function>'
             '<onboot><print value="f(1)"/></onboot></kernel>',
             r"function 'f' parameter 'p' takes a struct Point value; pass a "
             r"Point variable"),
            ("a field argument",
             '<kernel>' + POINT + '<function name="f" params="p:Point" '
             'returns="i64"><return value="p.x"/></function>'
             '<onboot><let name="q" type="Point"/>'
             '<print value="f(q.x)"/></onboot></kernel>',
             r"function 'f' parameter 'p' requires struct Point; that member is "
             r"i64, not a whole Point value"),
            ("another struct type",
             '<kernel>' + POINT + '<struct name="Vec"><field name="x" type="i64"/>'
             '</struct><function name="f" params="p:Point" returns="i64">'
             '<return value="p.x"/></function><onboot><let name="v" type="Vec"/>'
             '<print value="f(v)"/></onboot></kernel>',
             r"function 'f' parameter 'p' requires struct Point; pass a Point "
             r"variable"),
            ("an undeclared parameter struct",
             '<kernel><function name="f" params="p:Missing" returns="u64">'
             '<return value="1"/></function>'
             '<onboot><print value="f(1)"/></onboot></kernel>',
             r"unknown struct type 'Missing' in parameter 'p:Missing'"),
            ("a reserved width spelling",
             '<kernel><function name="f" params="p:i16" returns="u64">'
             '<return value="1"/></function>'
             '<onboot><print value="f(1)"/></onboot></kernel>',
             r"bad typed parameter 'p:i16'"),
        ]
        for label, source, fragment in cases:
            with self.subTest(label=label):
                with self.assertRaises(CompileError) as caught_c:
                    compile_html(source)
                with self.assertRaises(CompileError) as caught_ir:
                    lower(source, target="kernel")
                self.assertRegex(str(caught_c.exception), fragment)
                self.assertEqual(str(caught_c.exception), str(caught_ir.exception))

    def test_two_struct_values_compare_with_equality(self) -> None:
        """M2-UX26 replaced this limit: == and != compare two struct values."""
        compared = kernel('<let name="p" type="Point"/><let name="q" type="Point"/>'
                          '<if test="p == q"><print>same</print></if>'
                          '<if test="p != q"><print>different</print></if><halt/>')
        generated = compile_html(compared)
        self.assertIn("htmlk_struct_eq_Point(htmlk_v_p, htmlk_v_q)", generated)
        self.assertIn("(!htmlk_struct_eq_Point(htmlk_v_p, htmlk_v_q))", generated)
        # The typed IR carries the same comparison as a slot-by-slot test.
        lower(compared, target="kernel")


# --------------------------------------------------------------------------
# Struct arrays: one guarded element field at a time
# --------------------------------------------------------------------------

ARRAY_PROGRAM = ('<kernel>' + POINT +
                 '<onboot><array name="pts" type="Point" length="3"/>'
                 '<set name="pts[1].x" value="7"/>'
                 '<set name="pts[0].y" value="-2"/>'
                 '<let name="i" type="u64" value="1"/>'
                 '<set name="pts[i].y" value="pts[0].y + i64(5)"/>'
                 '<print value="pts[1].x"/><print value="pts[0].y"/>'
                 '<print value="pts[1].y"/><print value="pts[2].x"/>'
                 '<halt/></onboot></kernel>')


class StructArrayTests(unittest.TestCase):
    def test_generated_c_zeroes_and_addresses_every_element_field(self) -> None:
        generated = compile_html(ARRAY_PROGRAM)
        self.assertIn("struct htmlk_struct_Point htmlk_v_pts[3];", generated)
        self.assertIn("htmlk_v_pts[htmlk_array_init_", generated)
        self.assertIn(".htmlk_f_x = 0;", generated)
        self.assertIn(".htmlk_f_y = 0;", generated)
        self.assertIn("htmlk_v_pts[htmlk_checked_index((uint64_t)"
                      "(UINT64_C(1)), UINT64_C(3))].htmlk_f_x = ", generated)
        self.assertIn("htmlk_v_pts[htmlk_checked_index((uint64_t)"
                      "(htmlk_v_i), UINT64_C(3))].htmlk_f_y = ", generated)

    def test_the_typed_ir_records_the_struct_element_and_both_accesses(self) -> None:
        typed = lower(ARRAY_PROGRAM, target="kernel")
        declaration = next(node for node in typed.entry
                           if isinstance(node, ArrayDeclIR))
        self.assertIsInstance(declaration.binding.type, ArrayType)
        self.assertIsInstance(declaration.binding.type.element, StructType)
        self.assertEqual(declaration.binding.type.element.name, "Point")
        writes = [node for node in typed.entry if isinstance(node, ArraySetFieldIR)]
        self.assertEqual([(node.field, node.field_index) for node in writes],
                         [("x", 0), ("y", 1), ("y", 1)])
        self.assertTrue(all(node.index.type is Type.U64 for node in writes))
        reads = [expr for expr in typed.expressions() if isinstance(expr, ArrayFieldIR)]
        self.assertEqual([(node.field, node.field_index) for node in reads],
                         [("y", 1), ("x", 0), ("y", 1), ("y", 1), ("x", 0)])
        self.assertTrue(all(node.bounds in (BoundsRule.STATIC_IN_RANGE,
                                            BoundsRule.RUNTIME_CHECKED)
                            for node in reads))

    def test_an_index_constant_out_of_range_is_static_and_a_variable_is_guarded(
            self) -> None:
        source = kernel('<array name="pts" type="Point" length="3"/>'
                        '<print value="pts[3].x"/><halt/>')
        with self.assertRaises(CompileError) as caught_c:
            compile_html(source)
        with self.assertRaises(CompileError) as caught_ir:
            lower(source, target="kernel")
        self.assertIn("array index 3 out of bounds for length 3",
                      str(caught_c.exception))
        self.assertEqual(str(caught_c.exception), str(caught_ir.exception))
        guarded = compile_html(kernel(
            '<array name="pts" type="Point" length="3"/>'
            '<let name="i" type="u64" value="0"/><print value="pts[i].x"/>'
            '<halt/>'))
        self.assertIn("htmlk_checked_index((uint64_t)(htmlk_v_i), UINT64_C(3))",
                      guarded)

    def test_a_struct_array_works_inside_a_function(self) -> None:
        source = ('<kernel>' + POINT +
                  '<function name="first" params="k:i64" returns="i64">'
                  '<array name="pts" type="Point" length="2"/>'
                  '<set name="pts[0].x" value="k"/>'
                  '<return value="pts[0].x"/></function>'
                  '<onboot><print value="first(5)"/><halt/></onboot></kernel>')
        generated = compile_html(source)
        self.assertIn("struct htmlk_struct_Point htmlk_local_first_", generated)
        self.assertIn("htmlk_local_first_", generated.split("int main")[0])

    def test_rejections_name_the_contract(self) -> None:
        cases = [
            ("a whole element store",
             kernel('<array name="pts" type="Point" length="2"/>'
                    '<store name="pts" index="0" value="1"/><print>x</print>'),
             r"array 'pts' holds struct Point elements; write one field with "
             r"<set name=\"pts\[index\]\.field\">"),
            ("a whole element read",
             kernel('<array name="pts" type="Point" length="2"/>'
                    '<print value="pts[0]"/>'),
             r"a whole struct Point value is not a number"),
            ("an element write of a number",
             kernel('<array name="pts" type="Point" length="2"/>'
                    '<set name="pts[0]" value="1"/><print>x</print>'),
             r"expected a whole Point value but got literal"),
            ("a field of a scalar array",
             kernel('<array name="a" type="u64" length="2"/>'
                    '<print value="a[0].x"/>'),
             r"array 'a' holds u64 elements and no struct fields; read a\[index\]"),
            ("a field write to a scalar array",
             kernel('<array name="a" type="u64" length="2"/>'
                    '<set name="a[0].x" value="1"/><print value="a[0]"/>'),
             r"array 'a' holds u64 elements and no struct fields; store a value "
             r"with <store>"),
            ("a bool index",
             kernel('<array name="pts" type="Point" length="2"/>'
                    '<let name="j" type="bool" value="1 == 1"/>'
                    '<print value="pts[j].x"/>'),
             r"array index must be u32/u64/i32/i64 or an integer literal"),
            ("an unknown field",
             kernel('<array name="pts" type="Point" length="2"/>'
                    '<print value="pts[0].z"/>'),
             r"struct Point has no field 'z'"),
            ("values for a struct array",
             kernel('<array name="pts" type="Point" values="1,2"/><print>x</print>'),
             r"a struct array \(Point\) needs length= and no values="),
            ("an undeclared element type",
             kernel('<array name="pts" type="Missing" length="2"/><print>x</print>'),
             r"unknown array element type 'Missing'"),
            ("a missing index",
             kernel('<array name="pts" type="Point" length="2"/>'
                    '<set name="pts[].x" value="1"/><print>x</print>'),
             r"invalid variable name"),
        ]
        for label, source, fragment in cases:
            with self.subTest(label=label):
                with self.assertRaises(CompileError) as caught_c:
                    compile_html(source)
                with self.assertRaises(CompileError) as caught_ir:
                    lower(source, target="kernel")
                self.assertRegex(str(caught_c.exception), fragment)
                # M2-UX28 carries whole struct values on every path, so both
                # front halves word every misuse identically.
                self.assertEqual(str(caught_c.exception), str(caught_ir.exception))


# --------------------------------------------------------------------------
# Both check paths and the direct Linux executable
# --------------------------------------------------------------------------

class NativeStructTests(unittest.TestCase):
    def test_cli_accepts_struct_parameters_and_arrays_on_both_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.html"
            for source in (PARAM_PROGRAM, ARRAY_PROGRAM):
                path.write_text(as_linux(source), encoding="utf-8")
                for flags in ((), ("--native",)):
                    with self.subTest(source=source, flags=flags):
                        checked = cli("check", str(path), *flags, "--json")
                        self.assertEqual(checked.returncode, 0, checked.stdout)
                        report = json.loads(checked.stdout)
                        self.assertTrue(report["ok"])
                        if flags:
                            self.assertEqual(report["codegen"], "native")
                            self.assertGreater(report["native"]["text_bytes"], 0)

    @unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "needs x86-64 Linux")
    def test_native_checks_and_runs_a_complex_switch_beside_a_spelled_temp_name(self) -> None:
        source = program(
            '<let name="p" type="Point"/><set name="p.x" value="1"/>'
            '<switch expr="p.x + 1"><case value="2"><print value="2"/></case>'
            '<default><print value="0"/></default></switch>'
            '<let name="htmlk_switch_0" type="u64" value="7"/>'
            '<print value="htmlk_switch_0"/>')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.html"
            path.write_text(source, encoding="utf-8")
            for flags in ((), ("--native",)):
                with self.subTest(flags=flags):
                    checked = cli("check", str(path), *flags, "--json")
                    self.assertEqual(checked.returncode, 0,
                                     checked.stdout + checked.stderr)
                    self.assertTrue(json.loads(checked.stdout)["ok"])
            native = cli("run", str(path), "--native")
            self.assertEqual((native.returncode, native.stdout, native.stderr),
                             (0, b"2\n7\n", b""))

    @unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "needs x86-64 Linux")
    def test_native_run_copies_parameters_and_addresses_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.html"
            for source, expected in ((PARAM_PROGRAM, b"24\n3\n4\n15\n4\n"),
                                     (ARRAY_PROGRAM, b"7\n-2\n3\n0\n")):
                with self.subTest(source=source):
                    path.write_text(as_linux(source), encoding="utf-8")
                    result = cli("run", str(path), "--native")
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (0, expected, b""))

    def test_rejects_static_out_of_range_reads_and_writes(self) -> None:
        for statement in ('<print value="pts[2].x"/>',
                          '<set name="pts[2].y" value="1"/>'):
            source = program('<array name="pts" type="Point" length="2"/>'
                             + statement + '<print>done</print><halt/>')
            with self.subTest(statement=statement), self.assertRaisesRegex(
                    CompileError, "array index 2 out of bounds for length 2"):
                compile_source(source)


# --------------------------------------------------------------------------
# Real execution: the example and a differential corpus
# --------------------------------------------------------------------------

def app(functions: str, body: str, structs: str = POINT) -> str:
    """A Linux application with its structs and functions at program level."""
    return f"<program>{structs}{functions}<main>{body}</main></program>"


WIDE = ('<struct name="Wide">' +
        ''.join(f'<field name="f{i}" type="u64"/>' for i in range(8)) +
        '</struct>')

SWITCH_STRUCT_CORPUS: list[tuple[str, str]] = [
    ("branch joins reload the selected path", app(
        '<function name="choose" params="p:Point, i:u64" returns="i64">'
        '<if test="i == 2"><set name="p.x" value="123"/></if>'
        '<return value="p.x"/></function>',
        '<let name="p" type="Point"/><set name="p.x" value="9"/>'
        '<print value="choose(p, 1)"/><print value="choose(p, 2)"/>'
        '<let name="x" value="7"/><let name="n" value="1"/>'
        '<if test="n == 1"><set name="n" value="5"/>'
        '<else><set name="x" value="12"/></else></if><print value="x"/>'
        '<array name="a" type="u64" length="2"/>'
        '<if test="n == 1"><store name="a" index="1" value="17"/></if>'
        '<print value="a[1]"/><halt/>')),
    ("four distinct struct parameters", app(
        '<function name="digits" params="a:Point,b:Point,c:Point,d:Point" returns="i64">'
        '<return value="a.x * 1000 + b.y * 100 + c.x * 10 + d.y"/></function>',
        '<let name="p" type="Point"/><let name="q" type="Point"/>'
        '<let name="r" type="Point"/><let name="s" type="Point"/>'
        '<set name="p.x" value="1"/><set name="q.y" value="2"/>'
        '<set name="r.x" value="3"/><set name="s.y" value="4"/>'
        '<print value="digits(p,q,r,s)"/><halt/>')),
    ("wide copies and last element", app(
        '<function name="mix" params="k:u64, a:Wide, b:Wide, n:u64" returns="u64">'
        '<set name="a.f7" value="a.f7 + k"/>'
        '<set name="b.f0" value="b.f0 + n"/>'
        '<return value="a.f0 + a.f7 + b.f0 + b.f7"/></function>'
        '<function name="read" params="p:Wide" returns="u64">'
        '<return value="p.f0 + p.f7"/></function>',
        '<let name="w" type="Wide"/><set name="w.f0" value="3"/>'
        '<set name="w.f7" value="20"/><array name="v" type="Wide" length="64"/>'
        '<let name="i" type="u32" value="63"/>'
        '<print value="v[i].f7"/>'
        '<set name="v[i].f7" value="mix(1, w, w, read(w))"/>'
        '<set name="v[62].f7" value="7"/><set name="v[63].f0" value="11"/>'
        '<print value="v[63].f7"/><print value="v[i].f0"/>'
        '<print value="v[i - 1].f7"/><print value="w.f0"/><print value="w.f7"/>'
        '<halt/>', WIDE)),
    ("computed scalar loads inside a struct array assignment", app(
        '<function name="lookup" params="i:u64" returns="u64">'
        '<array name="v" type="Triple" length="3"/>'
        '<array name="keys" type="u64" length="2"/>'
        '<array name="values" type="u64" length="2"/>'
        '<store name="keys" index="0" value="2"/>'
        '<store name="keys" index="0" value="1"/>'
        '<store name="values" index="1" value="4"/>'
        '<store name="values" index="1" value="42"/>'
        '<set name="v[keys[i]].c" value="values[i + 1]"/>'
        '<set name="v[2].a" value="9"/>'
        '<return value="v[1].c + v[2].a"/></function>',
        '<print value="lookup(0)"/><halt/>',
        '<struct name="Triple"><field name="a" type="u64"/>'
        '<field name="b" type="u64"/><field name="c" type="u64"/></struct>')),
    ("struct array bounds before stride multiplication", app(
        '',
        '<array name="v" type="Wide" length="1"/>'
        '<print>before</print><let name="i" type="u64" value="2305843009213693952"/>'
        '<set name="v[i].f7" value="42"/><print>after</print><halt/>', WIDE)),
    ("all fields reset when reentering a block", app(
        '',
        '<repeat times="2"><array name="v" type="Signed" length="3"/>'
        '<print value="v[2].b"/><set name="v[2].b" value="-7"/>'
        '<set name="v[2].a" value="2147483647"/>'
        '<print value="v[2].a + 1"/></repeat><halt/>', SIGNED)),
    ("switch on a call with a default", app(
        '<function name="kind" params="n:u64" returns="u64">'
        '<switch expr="n">'
        '<case value="0"><return value="10"/></case>'
        '<case value="1"><return value="11"/></case>'
        '<default><return value="19"/></default></switch>'
        '<return value="0"/></function>',
        '<print value="kind(0)"/><print value="kind(1)"/><print value="kind(7)"/>'
        '<let name="x" value="2"/><switch expr="x * 3">'
        '<case value="5"><print>five</print></case>'
        '<case value="6"><print>six</print></case></switch><halt/>')),
    ("struct parameter copy and struct array fields", app(
        '<function name="area" params="p:Point, k:i64" returns="i64">'
        '<set name="p.x" value="p.x * k"/><return value="p.x * p.y"/></function>',
        '<array name="pts" type="Point" length="3"/>'
        '<set name="pts[0].x" value="3"/><set name="pts[0].y" value="4"/>'
        '<let name="i" type="u64" value="1"/><set name="pts[i].x" value="i64(5)"/>'
        '<let name="p" type="Point"/>'
        '<set name="p.x" value="pts[0].x"/><set name="p.y" value="pts[0].y"/>'
        '<print value="area(p, 2)"/><print value="p.x"/><print value="pts[0].x"/>'
        '<print value="pts[i].x"/>'
        '<repeat times="2"><set name="pts[i].y" value="pts[i].y + i64(3)"/></repeat>'
        '<print value="pts[1].y"/><halt/>')),
    ("signed fields and a negative case", app(
        '',
        '<array name="ms" type="Signed" length="2"/>'
        '<set name="ms[0].a" value="i32(-2147483648)"/>'
        '<set name="ms[1].b" value="-9223372036854775808"/>'
        '<print value="ms[0].a"/><print value="ms[1].b"/>'
        '<switch expr="ms[0].a">'
        '<case value="-2147483648"><print>min</print></case>'
        '<default><print>other</print></default></switch><halt/>', SIGNED)),
    ("struct array bounds fault at run time", app(
        '',
        '<array name="pts" type="Point" length="2"/>'
        '<print>before</print><let name="i" type="u64" value="2"/>'
        '<print value="pts[i].x"/><halt/>')),
]

class CorpusSourceTests(unittest.TestCase):
    def test_every_corpus_source_compiles_for_the_generated_c_target(self) -> None:
        """The corpus is checked here, so a syntax slip fails without gcc."""
        for label, source in SWITCH_STRUCT_CORPUS:
            with self.subTest(label=label):
                self.assertIn("int main(void)", compile_html(source, target="linux"))

    def test_the_recorded_example_output_is_what_the_ir_evaluates(self) -> None:
        from tests.test_typed_ir import _Interpreter, _example_source
        _, _, typed = _example_source(EXAMPLE)
        self.assertEqual(_Interpreter(typed).run(), EXAMPLE_OUTPUT)


@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX and GCC,
                     "needs gcc and x86-64 Linux")
class GeneratedCExecutionTests(unittest.TestCase):
    def test_complex_switch_runs_beside_a_binding_with_the_temporary_name(self) -> None:
        source = program(
            '<let name="p" type="Point"/><set name="p.x" value="1"/>'
            '<switch expr="p.x + 1"><case value="2"><print value="2"/></case>'
            '<default><print value="0"/></default></switch>'
            '<let name="htmlk_switch_0" type="u64" value="7"/>'
            '<print value="htmlk_switch_0"/>')
        with tempfile.TemporaryDirectory() as directory:
            result = run_c(source, Path(directory), "switch_temp_name")
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, b"2\n7\n", b""))

    def test_example_generated_c_matches_the_recorded_output(self) -> None:
        source = as_linux(EXAMPLE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            result = run_c(source, Path(directory), "example")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.stdout.decode(), EXAMPLE_OUTPUT)

    def test_corpus_runs_on_a_real_host_cpu(self) -> None:
        from tests.test_typed_ir import _Fault, _Interpreter
        expected = {
            "branch joins reload the selected path": "9\n123\n7\n0\n",
            "four distinct struct parameters": "1234\n",
            "wide copies and last element": "0\n70\n11\n7\n3\n20\n",
            "computed scalar loads inside a struct array assignment": "51\n",
            "all fields reset when reentering a block": "0\n-2147483648\n" * 2,
            "switch on a call with a default": "10\n11\n19\nsix\n",
            "struct parameter copy and struct array fields":
                "24\n3\n3\n5\n6\n",
            "signed fields and a negative case":
                "-2147483648\n-9223372036854775808\nmin\n",
        }
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for label, source in SWITCH_STRUCT_CORPUS:
                with self.subTest(label=label):
                    result = run_c(source, work, re.sub(r"[^a-z]+", "-", label))
                    native = compile_source(source).write(work / "native")
                    actual = subprocess.run([str(native)], capture_output=True,
                                            timeout=30, check=False)
                    self.assertEqual((actual.returncode, actual.stdout, actual.stderr),
                                     (result.returncode, result.stdout, result.stderr))
                    interpreter = _Interpreter(lower(source, target="linux"))
                    if label.startswith("struct array bounds"):
                        with self.assertRaisesRegex(_Fault, "HTMLK_ARRAY_BOUNDS"):
                            interpreter.run()
                        self.assertEqual(result.returncode, 66)
                        self.assertEqual(result.stdout, b"before\n")
                        self.assertEqual(result.stderr, b"HTMLK_ARRAY_BOUNDS\n")
                        continue
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, b"")
                    self.assertEqual(result.stdout.decode(), expected[label])
                    self.assertEqual(interpreter.run(), expected[label])


@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "needs x86-64 Linux")
class TypedIRExecutionTests(unittest.TestCase):
    def test_recorded_output_is_the_typed_ir_evaluation(self) -> None:
        """The oracle the generated-C run must agree with, on any host."""
        from tests.test_typed_ir import _Interpreter, _example_source
        _, _, typed = _example_source(EXAMPLE)
        self.assertEqual(_Interpreter(typed).run(), EXAMPLE_OUTPUT)


if __name__ == "__main__":
    unittest.main()
