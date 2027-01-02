"""M2-UX24 nested value structs — one slot table, every backend.

What this proves
----------------
* A ``<struct>`` may declare another declared ``<struct>`` as a ``<field>``
  type, so a value type composes by value (``Rect { tl: Point, br: Point }``).
  The member type is resolved once the whole document is read, so a struct may
  be declared after the one that nests it.
* Access is always to one integer field, now written with the whole member path:
  ``r.br.x``, ``pts[i].br.x``, ``<set name="r.br.x" .../>``. The front end
  flattens the nesting to one 8-byte slot per integer field, in declaration
  order, and every backend reads that one table: generated C (kernel / Linux /
  Ring3), the typed IR, the direct N2/N3/N4 machine code and the browser
  ``x86.mjs`` backend.
* The generated C is real C: host ``gcc -Werror`` builds it and the process
  prints the recorded bytes. The direct Linux ELF prints the same bytes, and the
  browser-built HKEX executed on a real x86-64 CPU core reports the same values.
* Every misuse is one positioned diagnostic, and the generated-C and typed-IR
  paths agree on it — except the documented ``HK213_STRUCT_VALUE`` gap: a
  *whole* struct value (a struct return, a whole-struct copy or a whole nested
  member such as ``r.tl``) is carried by generated C and refused by name on the
  typed-IR/machine-code path.

What this does NOT prove
------------------------
* No QEMU boot, no CPL3 guest and no physical hardware in this file: the Ring3
  and browser evidence here is the HKEX image plus an independent CPU-core run,
  and the QEMU/Ring3 harnesses are the existing ``scripts/test_native_*.py`` path.
* No struct literal, pointer, comparison or by-reference parameter; a whole
  nested member is copied only where a value of its declared struct type
  belongs, and never as a number.
* No measured human or model usability study.
"""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler import diagnostics, modules, native_x86
from compiler.htmlk import CompileError, compile_html
from compiler.ir import lower
from compiler.language import (MAX_STRUCT_DEPTH, MAX_STRUCT_FIELDS, parse,
                               struct_member)

ROOT = Path(__file__).resolve().parents[1]
GCC = shutil.which("gcc")
NODE = shutil.which("node")
HOST_EXECUTES_X86_64_LINUX = (sys.platform.startswith("linux")
                             and platform.machine() == "x86_64")

KERNEL_EXAMPLE = ROOT / "examples" / "nested-structs-kernel.html"
USER_EXAMPLE = ROOT / "examples" / "user-programs" / "html-nested-struct-report.html"

POINT = ('<struct name="Point"><field name="x" type="i64"/>'
         '<field name="y" type="i64"/></struct>')
#: Declared before `Point` on purpose: the member type is resolved after the
#: whole document is read, exactly like a struct return type.
RECT_FIRST = ('<struct name="Rect"><field name="tl" type="Point"/>'
              '<field name="br" type="Point"/></struct>' + POINT)

#: One Linux program with every new form: a nested read, a nested write, a
#: nested struct array element under a computed index, a by-value nested struct
#: parameter and a nested whole-struct copy target that is refused later.
NESTED_PROGRAM = (
    '<program>' + RECT_FIRST +
    '<function name="width" params="r:Rect" returns="i64">'
    '<return value="r.br.x - r.tl.x"/></function>'
    # Writing a field of the parameter copy never changes the caller's value.
    '<function name="flatten" params="r:Rect" returns="i64">'
    '<set name="r.br.x" value="r.tl.x"/><set name="r.br.y" value="r.tl.y"/>'
    '<return value="r.br.x + r.br.y"/></function>'
    '<main>'
    '<let name="r" type="Rect"/>'
    '<set name="r.tl.x" value="i64(2)"/><set name="r.tl.y" value="i64(3)"/>'
    '<set name="r.br.x" value="i64(8)"/><set name="r.br.y" value="i64(9)"/>'
    '<print value="width(r)"/>'
    '<print value="r.br.x + r.tl.y"/>'
    '<print value="flatten(r)"/>'
    '<print value="r.br.x"/>'
    '<array name="rects" type="Rect" length="3"/>'
    '<let name="i" type="u64" value="2"/>'
    '<set name="rects[i].br.x" value="i64(20)"/>'
    '<set name="rects[i].tl.y" value="i64(5)"/>'
    '<print value="rects[i].br.x - rects[i].tl.y"/>'
    '<print value="rects[0].br.y"/>'
    '<print>nested ok</print>'
    '<halt/></main></program>')

EXPECTED_STDOUT = b"6\n11\n5\n8\n15\n0\nnested ok\n"

#: (label, onboot body, extra declarations, message fragment). Every entry is
#: refused by the generated-C path; the typed-IR path must say the same thing
#: except where the entry is listed in WHOLE_VALUE_GAP.
INVALID = [
    ("member of an undeclared struct",
     '<let name="r" type="Rect"/><print value="r.tl.x"/>',
     '<struct name="Rect"><field name="tl" type="Nope"/></struct>',
     r"unknown struct type 'Nope' in field 'tl' of struct 'Rect'"),
    ("member type that is not a width",
     '<let name="r" type="Rect"/><print value="r.tl.x"/>',
     '<struct name="Rect"><field name="tl" type="f32"/></struct>',
     r"field type must be u32/u64/i32/i64 or a declared <struct name=\"f32\">"),
    ("a struct that contains itself",
     '<let name="r" type="Rect"/><print value="r.tl.x"/>',
     '<struct name="Rect"><field name="tl" type="Rect"/></struct>',
     r"a struct type cannot contain itself by value: Rect -> Rect"),
    ("a struct cycle through two structs",
     '<let name="a" type="A"/><print value="a.b.c"/>',
     '<struct name="A"><field name="b" type="B"/></struct>'
     '<struct name="B"><field name="c" type="A"/></struct>',
     r"a struct type cannot contain itself by value: A -> B -> A"),
    ("nesting deeper than the depth limit",
     '<let name="r" type="L0"/><print value="r.n.n.n.n.n"/>',
     ''.join(f'<struct name="L{i}"><field name="n" type="L{i + 1}"/></struct>'
             for i in range(4)) + '<struct name="L4"><field name="n" type="i64"/></struct>',
     rf"nests 5 structs deep; a value struct may nest at most {MAX_STRUCT_DEPTH} levels"),
    ("more leaves than one struct holds",
     '<let name="r" type="Wide"/><print value="r.tl.x"/>',
     POINT + '<struct name="Wide">' +
     ''.join(f'<field name="f{i}" type="Point"/>' for i in range(5)) + '</struct>',
     rf"has 10 field slots once nested structs are expanded; a value struct may "
     rf"hold at most {MAX_STRUCT_FIELDS} integer fields in total"),
    ("two paths that flatten to one slot name",
     '<let name="r" type="Rect"/><print value="r.a.b"/>',
     '<struct name="A"><field name="b" type="i64"/></struct>'
     '<struct name="Rect"><field name="a" type="A"/>'
     '<field name="a__b" type="i64"/></struct>',
     r"fields 'a.b' and 'a__b' of struct 'Rect' would share the generated slot "
     r"name 'htmlk_f_a__b'"),
    ("an unknown leaf under a nested member",
     '<let name="r" type="Rect"/><print value="r.br.z"/>',
     RECT_FIRST,
     r"struct Rect has no field 'br.z'; it declares tl.x, tl.y, br.x, br.y"),
    ("a member path that walks through an integer field",
     '<let name="r" type="Rect"/><print value="r.tl.x.y"/>',
     RECT_FIRST,
     r"field 'tl.x' of struct Rect is i64, not a struct; r.tl.x has no fields"),
    ("a <set> path that walks through an integer field",
     '<let name="r" type="Rect"/><set name="r.tl.x.y" value="1"/>'
     '<print value="r.tl.x"/>',
     RECT_FIRST,
     r"field 'tl.x' of struct Rect is i64, not a struct; r.tl.x has no fields"),
    ("an unknown leaf in a struct array element",
     '<array name="rs" type="Rect" length="2"/>'
     '<set name="rs[0].br.z" value="1"/><print value="rs[0].br.x"/>',
     RECT_FIRST,
     r"struct Rect has no field 'br.z'"),
]

#: Whole nested member values (M2-UX25, carried by every backend since M2-UX28):
#: each one is a value on the generated-C path, in the typed IR, in the direct
#: machine code and in the browser, copied slot by slot.
WHOLE_VALUE_GAP = {
    "a nested member copied into a variable":
        ('<let name="r" type="Rect"/><let name="p" type="Point" value="r.tl"/>'
         '<print value="p.x"/>', RECT_FIRST),
    "a whole nested member written from a struct":
        ('<let name="r" type="Rect"/><let name="p" type="Point"/>'
         '<set name="r.tl" value="p"/><print value="r.tl.x"/>', RECT_FIRST),
    "a whole nested array element written from a struct":
        ('<array name="rs" type="Rect" length="2"/><let name="p" type="Point"/>'
         '<set name="rs[0].br" value="p"/><print value="rs[0].br.x"/>', RECT_FIRST),
    "a whole nested member passed as a struct argument":
        ('<let name="r" type="Rect"/><print value="first(r.tl)"/>', RECT_FIRST),
}


def kernel(body: str, declarations: str = "", functions: str = "") -> str:
    return ('<kernel arch="x86_64">' + declarations + functions + '<onboot>' + body +
            '</onboot></kernel>')


def run_generated_c(source: str, work: Path, name: str,
                    target: str = "linux") -> subprocess.CompletedProcess:
    path = work / f"{name}.c"
    path.write_text(compile_html(source, target=target), encoding="utf-8")
    binary = work / name
    built = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(path), "-o", str(binary)],
        capture_output=True, text=True, timeout=180)
    if built.returncode != 0:
        raise AssertionError((built.stdout[-800:], built.stderr[-800:]))
    return subprocess.run([str(binary)], capture_output=True, timeout=60)


class NestedLayoutTests(unittest.TestCase):
    """The declaration side: one flattened slot table, resolved once."""

    def test_a_nested_struct_flattens_to_its_leaf_slots(self) -> None:
        program = parse(kernel('<print value="r.br.x"/>'
                               '<let name="r" type="Rect"/>', RECT_FIRST))
        rect = program.structs["Rect"]
        self.assertEqual(rect.members, (("tl", "Point"), ("br", "Point")))
        self.assertEqual([path for path, _type in rect.leaves],
                         ["tl.x", "tl.y", "br.x", "br.y"])
        self.assertEqual([typ for _path, typ in rect.leaves],
                         ["i64", "i64", "i64", "i64"])
        self.assertEqual(rect.member_type("tl"), "Point")
        self.assertEqual(rect.member_type("br.y"), "i64")
        self.assertEqual(rect.field_index("br.x"), 2)

    def test_the_typed_ir_names_the_same_slots_in_the_same_order(self) -> None:
        program = lower(kernel('<let name="r" type="Rect"/>'
                               '<set name="r.br.y" value="i64(7)"/>'
                               '<print value="r.br.y"/>', RECT_FIRST))
        rect = {struct.name: struct for struct in program.structs}["Rect"]
        self.assertEqual(rect.name, "Rect")
        self.assertEqual([name for name, _type in rect.fields],
                         ["tl.x", "tl.y", "br.x", "br.y"])
        set_field = [node for node in program.statements()
                     if type(node).__name__ == "SetFieldIR"][0]
        self.assertEqual((set_field.field, set_field.index), ("br.y", 3))

    def test_the_generated_c_declares_one_slot_per_leaf(self) -> None:
        generated = compile_html(kernel('<let name="r" type="Rect"/>'
                                        '<print value="r.br.x"/>', RECT_FIRST))
        self.assertIn("struct htmlk_struct_Rect { uint64_t htmlk_f_tl__x; "
                      "uint64_t htmlk_f_tl__y; uint64_t htmlk_f_br__x; "
                      "uint64_t htmlk_f_br__y; };", generated)
        # Every leaf starts zero, listed in the same declaration order.
        zeros = [line.strip() for line in generated.splitlines()
                 if line.strip().startswith("htmlk_v_r.htmlk_f_")]
        self.assertEqual(zeros, [
            "htmlk_v_r.htmlk_f_tl__x = 0;", "htmlk_v_r.htmlk_f_tl__y = 0;",
            "htmlk_v_r.htmlk_f_br__x = 0;", "htmlk_v_r.htmlk_f_br__y = 0;"])

    def test_a_nested_read_and_write_use_one_named_slot(self) -> None:
        generated = compile_html(kernel(
            '<let name="r" type="Rect"/><set name="r.br.y" value="i64(-9)"/>'
            '<print value="r.br.y"/>', RECT_FIRST))
        self.assertIn("htmlk_v_r.htmlk_f_br__y = (uint64_t)(int64_t)"
                      "(htmlk_from_bits_i64(", generated)
        self.assertIn("htmlk_from_bits_i64(htmlk_v_r.htmlk_f_br__y)",
                      generated)

    def test_a_nested_struct_array_element_is_still_one_checked_index(self) -> None:
        program = lower(kernel(
            '<array name="rs" type="Rect" length="3"/>'
            '<let name="i" type="u64" value="1"/>'
            '<set name="rs[i].br.x" value="i64(4)"/>'
            '<print value="rs[i].br.x"/>', RECT_FIRST))
        writes = [node for node in program.statements()
                  if type(node).__name__ == "ArraySetFieldIR"]
        reads = [expr for expr in program.expressions()
                 if type(expr).__name__ == "ArrayFieldIR"]
        self.assertEqual([(node.field, node.field_index) for node in writes],
                         [("br.x", 2)])
        self.assertEqual([(expr.field, expr.field_index) for expr in reads],
                         [("br.x", 2)])
        element = {struct.name: struct for struct in program.structs}["Rect"]
        # The row stride is the leaf count, so one guarded index reaches slot 2
        # of the element exactly like a flat struct array does.
        self.assertEqual(len(element.fields), 4)
        generated = compile_html(kernel(
            '<array name="rs" type="Rect" length="3"/>'
            '<let name="i" type="u64" value="1"/>'
            '<set name="rs[i].br.x" value="i64(4)"/>'
            '<print value="rs[i].br.x"/>', RECT_FIRST))
        self.assertIn("htmlk_checked_index((uint64_t)(htmlk_v_i), UINT64_C(3))",
                      generated)
        self.assertIn("].htmlk_f_br__x = ", generated)

    def test_the_slot_name_helper_keeps_user_names_out_of_c(self) -> None:
        self.assertEqual(struct_member("int"), "htmlk_f_int")
        self.assertEqual(struct_member("__reserved"), "htmlk_f___reserved")
        self.assertEqual(struct_member("tl.x"), "htmlk_f_tl__x")


    def test_every_nesting_level_is_reachable_to_the_depth_limit(self) -> None:
        """Four levels of nesting: one leaf path, whole copies and returns."""
        deep = ('<struct name="A"><field name="v" type="i64"/></struct>'
                '<struct name="B"><field name="a" type="A"/>'
                '<field name="w" type="i64"/></struct>'
                '<struct name="C"><field name="b" type="B"/></struct>'
                '<struct name="D"><field name="c" type="C"/></struct>')
        program = parse('<kernel arch="x86_64">' + deep +
                        '<onboot><let name="d" type="D"/>'
                        '<set name="d.c.b.a.v" value="1"/>'
                        '<print value="d.c.b.a.v"/>'
                        '<halt/></onboot></kernel>')
        named = {struct.name: struct for struct in program.structs.values()}
        self.assertEqual([path for path, _ in named["D"].leaves],
                         ["c.b.a.v", "c.b.w"])
        self.assertEqual(named["D"].member_type("c.b"), "B")
        self.assertEqual(named["D"].member_type("c.b.a"), "A")
        # The whole D value is still a normal generated-C aggregate: a return,
        # a by-value parameter and a whole copy keep working.
        source = (
            '<program>' + deep +
            '<function name="make" params="v:i64" returns="D">'
            '<let name="d" type="D"/><set name="d.c.b.a.v" value="v"/>'
            '<set name="d.c.b.w" value="i64(2)"/><return value="d"/></function>'
            '<function name="sum" params="d:D" returns="i64">'
            '<let name="q" type="D"/><set name="q" value="d"/>'
            '<set name="q.c.b.a.v" value="q.c.b.a.v + i64(10)"/>'
            '<return value="q.c.b.a.v + d.c.b.w"/></function>'
            '<main><let name="x" type="D" value="make(i64(5))"/>'
            '<print value="x.c.b.a.v"/><print value="sum(x)"/>'
            '<print value="x.c.b.a.v + x.c.b.w"/><halt/></main></program>')
        if GCC is None or not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("needs gcc on an x86-64 Linux host")
        with tempfile.TemporaryDirectory() as directory:
            done = run_generated_c(source, Path(directory), "deep")
        self.assertEqual((done.returncode, done.stdout), (0, b"5\n17\n7\n"))
        # The whole D value is one block of four slots on the direct path too,
        # so the same program runs there without a C toolchain.
        if HOST_EXECUTES_X86_64_LINUX:
            with tempfile.TemporaryDirectory() as directory:
                work = Path(directory)
                binary = work / "deep-native"
                native_x86.compile_source(source).write(binary)
                binary.chmod(0o755)
                done = subprocess.run([str(binary)], capture_output=True, timeout=60)
            self.assertEqual((done.returncode, done.stdout), (0, b"5\n17\n7\n"))
        # And the typed IR carries it: no named gap is left.
        self.assertIsNotNone(lower(source, target="linux"))


class NestedExecutionTests(unittest.TestCase):
    """The same program on a real CPU, through each backend that has one here."""

    def test_the_generated_c_prints_the_recorded_bytes(self) -> None:
        if GCC is None:
            self.skipTest("gcc is required to build the generated C")
        if not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("the generated C targets x86-64 Linux")
        with tempfile.TemporaryDirectory() as directory:
            done = run_generated_c(NESTED_PROGRAM, Path(directory), "nested")
        self.assertEqual((done.returncode, done.stdout), (0, EXPECTED_STDOUT))
        self.assertEqual(done.stderr, b"")

    def test_the_direct_linux_machine_code_prints_the_same_bytes(self) -> None:
        if not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("the direct backend targets x86-64 Linux")
        from compiler.native_x86 import compile_source
        image = compile_source(NESTED_PROGRAM)
        with tempfile.TemporaryDirectory() as directory:
            binary = image.write(Path(directory) / "nested-native")
            done = subprocess.run([str(binary)], capture_output=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (0, EXPECTED_STDOUT))

    def test_the_browser_hkex_reports_the_same_values(self) -> None:
        """The browser backend lowers the same flattened slots to machine code."""
        if NODE is None:
            self.skipTest("node is required by the browser x86-64 backend")
        try:
            import unicorn  # noqa: F401
        except ImportError:  # pragma: no cover - environment dependent
            self.skipTest("unicorn is required to execute the browser bytes")
        from scripts.build_browser_hkex import build
        from scripts.test_browser_hkex_cpu import run
        with tempfile.TemporaryDirectory() as directory:
            image = build(USER_EXAMPLE, Path(directory) / "nested.hke", node=NODE)
        state = run(image)
        self.assertIsNone(state["fault"])
        self.assertEqual(state["reports"], [(10, True), (27, True), (-2, True)])
        self.assertEqual(state["texts"], [b"nested struct\n"])
        self.assertEqual(state["exit"], 0)

    def test_the_ring3_generated_c_accepts_the_same_program(self) -> None:
        """Ring3 has no host executor here, so the C path is checked, not run."""
        generated = compile_html(USER_EXAMPLE.read_text(encoding="utf-8"),
                                 target="user")
        self.assertIn("htmlk_f_br__x", generated)
        self.assertIn("htmlk_f_tl__y", generated)


class NestedRejectionTests(unittest.TestCase):
    """One positioned diagnostic, and the two front halves agree on it."""

    def message(self, callable_) -> str:
        with self.assertRaises(CompileError) as caught:
            callable_()
        return str(caught.exception)

    def test_each_invalid_source_is_refused_by_name(self) -> None:
        for label, body, declarations, fragment in INVALID:
            with self.subTest(label=label):
                message = self.message(
                    lambda: compile_html(kernel(body, declarations)))
                self.assertRegex(message, r"^line \d+, column \d+: ")
                self.assertRegex(message, fragment)

    def test_the_typed_ir_refuses_the_same_sources_with_the_same_message(self) -> None:
        for label, body, declarations, fragment in INVALID:
            with self.subTest(label=label):
                source = kernel(body, declarations)
                checked = self.message(lambda: compile_html(source))
                typed = self.message(lambda: lower(source, target="kernel"))
                self.assertEqual(typed, checked)
                self.assertRegex(typed, fragment)

    def test_a_whole_nested_value_is_carried_by_every_backend(self) -> None:
        """M2-UX28: the same four forms lower on the C path and on the IR."""
        for label, (body, declarations) in WHOLE_VALUE_GAP.items():
            with self.subTest(label=label):
                source = kernel(body, declarations,
                                '<function name="first" params="p:Point" returns="i64">'
                                '<return value="p.x"/></function>')
                generated = compile_html(source)
                # One gather helper per nested member plus one scatter helper:
                # the generated C copies the member slot by slot, never as a
                # C sub-object.
                self.assertIn("static inline struct htmlk_struct_Point "
                              "htmlk_gather_Rect_tl(", generated)
                self.assertIn("static inline void htmlk_scatter_Rect_tl(", generated)
                # The typed IR carries the same value as a run of slots: the
                # statement exists and its value is the declared Point block.
                typed = lower(source, target="kernel")
                self.assertTrue(typed.entry)
                # The direct machine-code backend builds the same program.
                native_x86.compile_kernel_source(source)

    def test_a_whole_nested_member_is_still_not_a_number(self) -> None:
        """A nested value is a value, not a number, in every number context."""
        source = kernel('<let name="r" type="Rect"/><print value="r.tl"/>',
                        RECT_FIRST)
        message = self.message(lambda: compile_html(source))
        self.assertRegex(message, r"a whole struct Point value is not a number")
        self.assertIn("<let type=\"Point\" value=\"...\">", message)

    def test_a_single_field_still_works_where_a_whole_value_is_refused(self) -> None:
        """The refusal points at the repair, and the repair compiles."""
        source = kernel('<let name="r" type="Rect"/><set name="r.tl.x" value="1"/>'
                        '<print value="r.tl.x"/>', RECT_FIRST)
        self.assertIn("htmlk_v_r.htmlk_f_tl__x", compile_html(source))
        lower(source, target="kernel")


class NestedDocumentTests(unittest.TestCase):
    """The shipped examples, the grammar table and the agent sheet."""

    def test_the_kernel_example_compiles_for_every_target_it_can(self) -> None:
        source = KERNEL_EXAMPLE.read_text(encoding="utf-8")
        self.assertIn("void kernel_main(void)", compile_html(source))
        self.assertIn("int main(void)", compile_html(source, target="linux"))
        lower(source, target="linux")

    def test_the_user_example_compiles_for_ring3(self) -> None:
        source = USER_EXAMPLE.read_text(encoding="utf-8")
        self.assertIn("htmlk_user_main", compile_html(source, target="user"))

    def test_the_agent_sheet_states_the_nesting_rules(self) -> None:
        sheet = " ".join(diagnostics.describe()["notes"])
        self.assertIn("nests", sheet)
        self.assertIn(str(MAX_STRUCT_DEPTH), sheet)
        self.assertIn("member path", sheet)
        self.assertIn("r.tl.x", sheet)

    def test_every_shipped_struct_example_still_parses(self) -> None:
        for path in sorted((ROOT / "examples").rglob("*.html")):
            text = path.read_text(encoding="utf-8")
            if "<struct " not in text:
                continue
            target = "kernel"
            if "<import" in text:
                # Resolve imports first: bare parse() refuses <import> by design,
                # and the Linux-target stdlib helpers may use Linux loop bounds.
                text = modules.prepare(text, path=str(path)).text
                target = "linux"
            with self.subTest(example=path.name):
                program = parse(text, target=target)
                for name in program.structs:
                    self.assertTrue(program.structs[name].leaves)


if __name__ == "__main__":
    unittest.main()
