"""M2-UX25 — a whole nested struct member is one value.

What this proves
----------------
* ``r.tl`` (a member whose type is another declared ``<struct>``) is a value of
  that declared type wherever such a value belongs: ``<let name="q"
  type="Point" value="r.tl"/>``, ``<set name="q" value="r.tl"/>``,
  ``<set name="pts[i]" value="r.tl"/>``, a struct parameter and ``<return>``.
* A whole nested member is also a **copy target**: ``<set name="r.tl"
  value="p"/>`` and ``<set name="rs[i].br" value="p"/>`` write every slot under
  that member, from a struct variable, an array element, a whole-returning call
  or another whole nested member.
* The generated C is real C: a host ``gcc -Werror`` builds it and the process
  prints the recorded bytes. A member is never a C sub-object — the compiler
  emits one ``static inline`` gather (slots -> value) and one scatter (value ->
  slots) helper per nested member, so the layout stays the flattened 8-byte slot
  table every backend already reads, and value semantics hold in both
  directions.
* Copying a nested member still refuses every misuse with one positioned
  diagnostic, and the typed IR / direct machine-code path refuses a whole nested
  value by name (``HK213_STRUCT_VALUE``) instead of lowering it differently.

What this does NOT prove
------------------------
* No QEMU boot, no CPL3 guest and no physical hardware: the whole-value feature
  is generated-C only on the machine-code side, and that gap is what the
  refusal tests here record.
* No struct literal, pointer, comparison or by-reference parameter; a nested
  member is copied by value, never aliased.
"""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler import diagnostics
from compiler.htmlk import CompileError, compile_html
from compiler.ir import lower
from compiler.language import (gather_name, nested_member_leaves, parse,
                               scatter_name)

ROOT = Path(__file__).resolve().parents[1]
GCC = shutil.which("gcc")
HOST_EXECUTES_X86_64_LINUX = (sys.platform.startswith("linux")
                             and platform.machine() == "x86_64")

POINT = ('<struct name="Point"><field name="x" type="i64"/>'
         '<field name="y" type="i64"/></struct>')
DECLARATIONS = (
    '<struct name="Rect"><field name="tl" type="Point"/>'
    '<field name="br" type="Point"/></struct>' + POINT +
    # Two Rect members: eight slots after expansion, the documented maximum,
    # and a nested member reached two levels deep (bx.lo.tl).
    '<struct name="Box"><field name="lo" type="Rect"/>'
    '<field name="hi" type="Rect"/></struct>')
FUNCTIONS = (
    '<function name="sum" params="p:Point" returns="i64">'
    '<return value="p.x + p.y"/></function>'
    '<function name="make" params="x:i64,y:i64" returns="Point">'
    '<let name="p" type="Point"/><set name="p.x" value="x"/>'
    '<set name="p.y" value="y"/><return value="p"/></function>'
    '<function name="echo_tl" params="r:Rect" returns="Point">'
    '<return value="r.tl"/></function>'
    # A whole nested member written and read inside a function body, on the
    # function's own by-value copy.
    '<function name="flatten" params="r:Rect" returns="Point">'
    '<let name="q" type="Point"/><set name="q" value="r.tl"/>'
    '<set name="r.br" value="q"/><return value="r.br"/></function>')

#: One program that exercises every new form: a read into a variable, a read
#: passed to a function, a write from a struct, a write from a call, a write from
#: an array element, a read of an array element member, a copy target under a
#: checked index, a member two levels deep, a struct return of a nested member,
#: and value semantics in both directions.
VALUES_PROGRAM = (
    '<program>' + DECLARATIONS + FUNCTIONS +
    '<main>'
    '<let name="r" type="Rect"/>'
    '<set name="r.tl.x" value="i64(2)"/><set name="r.tl.y" value="i64(3)"/>'
    '<set name="r.br.x" value="i64(8)"/><set name="r.br.y" value="i64(9)"/>'
    # A whole nested member read into a variable and passed to a function.
    '<let name="a" type="Point" value="r.tl"/>'
    '<print value="sum(a)"/>'
    '<print value="sum(r.br)"/>'
    # A whole nested member written from another nested member.
    '<set name="r.tl" value="r.br"/>'
    '<print value="sum(r.tl)"/>'
    # The copy owns its own slots: writing `a` never changes `r.tl`.
    '<set name="a.x" value="i64(100)"/>'
    '<print value="sum(a)"/>'
    '<print value="sum(r.tl)"/>'
    # A whole nested member written from a call that returns the struct.
    '<let name="b" type="Point" value="make(i64(4), i64(-6))"/>'
    '<set name="r.br" value="b"/>'
    '<print value="r.br.y"/>'
    # Struct arrays: a checked index writes and reads one whole nested member.
    '<array name="rs" type="Rect" length="3"/>'
    '<let name="i" type="u64" value="1"/>'
    '<set name="rs[i].tl" value="r.br"/>'
    '<print value="rs[i].tl.y"/>'
    '<let name="c" type="Point" value="rs[i].tl"/>'
    '<print value="c.x"/>'
    '<set name="rs[0].br" value="c"/>'
    '<print value="rs[0].br.x"/>'
    # Two levels deep, and a struct return of a nested member.
    '<let name="bx" type="Box"/>'
    '<set name="bx.lo.tl" value="c"/>'
    '<print value="bx.lo.tl.x"/>'
    '<print value="sum(bx.hi.br)"/>'
    # A function that returns its own whole nested member by value.
    '<let name="e" type="Point" value="echo_tl(r)"/>'
    '<print value="sum(e)"/>'
    # A nested member of one checked array element, read straight into a call.
    '<print value="sum(rs[i].tl)"/>'
    '<array name="pts" type="Point" length="2"/>'
    '<set name="pts[1]" value="r.tl"/>'
    '<print value="pts[1].y"/>'
    '<let name="f" type="Point" value="flatten(r)"/>'
    '<print value="sum(f)"/>'
    '<print>nested values ok</print>'
    '<halt/></main></program>')

EXPECTED_STDOUT = (b"5\n"        # sum(a) = 2 + 3
                   b"17\n"       # sum(r.br) = 8 + 9
                   b"17\n"       # r.tl <- r.br
                   b"103\n"      # a.x <- 100, a.y still 3
                   b"17\n"       # r.tl untouched by the write to a
                   b"-6\n"       # r.br <- make(4, -6)
                   b"-6\n"       # rs[1].tl <- r.br
                   b"4\n"        # c <- rs[1].tl
                   b"4\n"        # rs[0].br <- c
                   b"4\n"        # bx.lo.tl.x
                   b"0\n"        # bx.hi.br is still zero
                   b"17\n"       # echo_tl(r) returns r.tl by value
                   b"-2\n"       # sum(rs[1].tl) = 4 + -6
                   b"9\n"        # pts[1] <- r.tl
                   b"17\n"       # flatten(r) writes r.br on its own copy
                   b"nested values ok\n")


def c_source(target: str) -> str:
    source = VALUES_PROGRAM
    if target == "kernel":
        source = source.replace("<program>", '<kernel arch="x86_64">', 1)
        source = source.replace("</program>", "</kernel>")
        source = source.replace("<main>", "<onboot>").replace("</main>",
                                                              "</onboot>")
    return compile_html(source, target=target)


def run_generated_c(work: Path, name: str = "nested-values") -> subprocess.CompletedProcess:
    path = work / f"{name}.c"
    path.write_text(c_source("linux"), encoding="utf-8")
    binary = work / name
    built = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(path), "-o", str(binary)],
        capture_output=True, text=True, timeout=180)
    if built.returncode != 0:
        raise AssertionError((built.stdout[-800:], built.stderr[-800:]))
    return subprocess.run([str(binary)], capture_output=True, timeout=60)


class NestedValueLayoutTests(unittest.TestCase):
    """The declaration side: a nested member is its slots, never a sub-object."""

    def test_a_nested_member_is_its_own_slots_in_declaration_order(self) -> None:
        program = parse(VALUES_PROGRAM)
        rect = program.structs["Rect"]
        self.assertEqual(nested_member_leaves(rect, "tl"),
                         (("x", "i64"), ("y", "i64")))
        self.assertEqual(nested_member_leaves(rect, "br"),
                         (("x", "i64"), ("y", "i64")))
        box = program.structs["Box"]
        # lo.tl is two levels deep: the helper still names its four leaves.
        self.assertEqual(nested_member_leaves(box, "lo.tl"),
                         (("x", "i64"), ("y", "i64")))
        self.assertEqual(gather_name("Rect", "tl"), "htmlk_gather_Rect_tl")
        self.assertEqual(scatter_name("Box", "lo.tl"),
                         "htmlk_scatter_Box_lo__tl")

    def test_the_generated_c_gathers_and_scatters_by_slot_name(self) -> None:
        generated = c_source("linux")
        self.assertIn("static inline struct htmlk_struct_Point "
                      "htmlk_gather_Rect_tl(const struct htmlk_struct_Rect *source) {",
                      generated)
        self.assertIn("value.htmlk_f_x = source->htmlk_f_tl__x;", generated)
        self.assertIn("static inline void htmlk_scatter_Box_lo__tl("
                      "struct htmlk_struct_Box *target, "
                      "struct htmlk_struct_Point value) {", generated)
        # A read is one call on the parent lvalue, and a write is one call that
        # scatters the value into the member's slots.
        self.assertIn(
            'htmlk_v_a = htmlk_gather_Rect_tl(&(htmlk_v_r));'.replace(
                "htmlk_v_a = ", "struct htmlk_struct_Point htmlk_v_a = "),
            generated)
        self.assertIn("htmlk_scatter_Rect_tl(&(htmlk_v_r), "
                      "htmlk_gather_Rect_br(&(htmlk_v_r)));", generated)

    def test_a_checked_index_appears_once_per_nested_copy(self) -> None:
        """One index expression, one evaluation: the parent is written once."""
        generated = c_source("linux")
        set_line = next(line for line in generated.splitlines()
                        if "htmlk_scatter_Rect_tl(&(htmlk_v_rs[" in line)
        self.assertEqual(set_line.count("htmlk_checked_index"), 1)
        read_line = next(line for line in generated.splitlines()
                         if "htmlk_v_c = htmlk_gather_Rect_tl(&(htmlk_v_rs[" in line)
        self.assertEqual(read_line.count("htmlk_checked_index"), 1)

    def test_the_nested_member_helpers_stay_inline_and_unused_are_inert(self) -> None:
        """A struct that declares a nested member nobody copies still compiles.

        The helpers are ``static inline`` precisely so an unused one cannot
        break ``-Werror``.
        """
        generated = compile_html(
            '<program>' + DECLARATIONS +
            '<main><let name="r" type="Rect"/><print value="r.tl.x"/>'
            '<halt/></main></program>', target="linux")
        self.assertIn("htmlk_gather_Rect_tl", generated)
        if GCC is None or not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("needs gcc on an x86-64 Linux host")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unused.c"
            path.write_text(generated, encoding="utf-8")
            built = subprocess.run(
                [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(path), "-o", str(Path(directory) / "unused")],
                capture_output=True, text=True, timeout=180)
        self.assertEqual(built.returncode, 0, built.stderr[-800:])

    def test_a_member_three_levels_deep_is_its_own_pair_of_helpers(self) -> None:
        chain = ('<struct name="D"><field name="w" type="i64"/></struct>'
                 '<struct name="C"><field name="d" type="D"/></struct>'
                 '<struct name="B"><field name="c" type="C"/></struct>'
                 '<struct name="A"><field name="b" type="B"/></struct>')
        source = ('<program>' + chain + '<main><let name="a" type="A"/>'
                  '<let name="p" type="D"/><set name="p.w" value="i64(77)"/>'
                  '<set name="a.b.c.d" value="p"/>'
                  '<let name="q" type="D" value="a.b.c.d"/>'
                  '<print value="q.w"/><halt/></main></program>')
        generated = compile_html(source, target="linux")
        self.assertIn("htmlk_scatter_A_b__c__d(&(htmlk_v_a), htmlk_v_p);", generated)
        self.assertIn("htmlk_gather_A_b__c__d(&(htmlk_v_a))", generated)
        if GCC is None or not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("needs gcc on an x86-64 Linux host")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "deep.c"
            path.write_text(generated, encoding="utf-8")
            binary = Path(directory) / "deep"
            built = subprocess.run(
                [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(path), "-o", str(binary)],
                capture_output=True, text=True, timeout=180)
            self.assertEqual(built.returncode, 0, built.stderr[-800:])
            done = subprocess.run([str(binary)], capture_output=True, timeout=60)
        self.assertEqual(done.stdout, b"77\n")

    def test_a_nested_copy_inside_a_block_uses_the_block_binding(self) -> None:
        source = ('<program>' + DECLARATIONS +
                  '<main><let name="r" type="Rect"/><let name="n" type="u64" '
                  'value="0"/><if test="n &lt; 1">'
                  '<let name="inner" type="Point"/>'
                  '<set name="inner.y" value="i64(-5)"/>'
                  '<set name="r.tl" value="inner"/>'
                  '<print value="r.tl.y"/></if><halt/></main></program>')
        generated = compile_html(source, target="linux")
        self.assertIn("htmlk_scatter_Rect_tl(&(htmlk_v_r), htmlk_block_", generated)
        if GCC is None or not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("needs gcc on an x86-64 Linux host")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "block.c"
            path.write_text(generated, encoding="utf-8")
            binary = Path(directory) / "block"
            built = subprocess.run(
                [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(path), "-o", str(binary)],
                capture_output=True, text=True, timeout=180)
            self.assertEqual(built.returncode, 0, built.stderr[-800:])
            done = subprocess.run([str(binary)], capture_output=True, timeout=60)
        self.assertEqual(done.stdout, b"-5\n")

    def test_all_three_c_targets_emit_the_same_nested_forms(self) -> None:
        # The Ring3 target bounds output to 8 reports, so the same forms are
        # checked there with a small program.
        small = ('<program>' + DECLARATIONS + FUNCTIONS + '<main>'
                 '<let name="r" type="Rect"/><let name="p" type="Point" '
                 'value="r.tl"/><set name="r.br" value="p"/><print value="sum(r.br)"/>'
                 '<halt/></main></program>')
        for target in ("linux", "kernel"):
            with self.subTest(target=target):
                generated = c_source(target)
                self.assertIn("htmlk_gather_Rect_tl", generated)
                self.assertIn("htmlk_scatter_Box_lo__tl", generated)
        generated = compile_html(small, target="user")
        self.assertIn("htmlk_gather_Rect_tl", generated)
        self.assertIn("htmlk_scatter_Rect_br", generated)

    def test_the_kernel_and_ring3_c_compile_as_freestanding_objects(self) -> None:
        """Kernel and Ring3 have no host executor here, so the C is compiled."""
        if GCC is None:
            self.skipTest("gcc is required to compile the generated C")
        small = ('<program>' + DECLARATIONS + FUNCTIONS + '<main>'
                 '<let name="r" type="Rect"/><let name="p" type="Point" '
                 'value="r.tl"/><set name="r.br" value="p"/>'
                 '<set name="r.tl.x" value="i64(-101)"/>'
                 '<print value="sum(r.br)"/><halt/></main></program>')
        sources = {
            "kernel": c_source("kernel"),
            "user": compile_html(small, target="user"),
        }
        with tempfile.TemporaryDirectory() as directory:
            for name, generated in sources.items():
                with self.subTest(target=name):
                    path = Path(directory) / f"{name}.c"
                    path.write_text(generated, encoding="utf-8")
                    built = subprocess.run(
                        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                         "-ffreestanding", "-fno-stack-protector", "-mno-red-zone",
                         "-c", str(path), "-o", str(Path(directory) / f"{name}.o")],
                        capture_output=True, text=True, timeout=180)
                    self.assertEqual(built.returncode, 0, built.stderr[-800:])


class NestedValueExecutionTests(unittest.TestCase):
    """The generated C is real C and prints the recorded bytes."""

    def test_the_generated_c_prints_the_recorded_bytes(self) -> None:
        if GCC is None:
            self.skipTest("gcc is required to build the generated C")
        if not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("the generated C targets x86-64 Linux")
        with tempfile.TemporaryDirectory() as directory:
            done = run_generated_c(Path(directory))
        self.assertEqual((done.returncode, done.stdout), (0, EXPECTED_STDOUT))
        self.assertEqual(done.stderr, b"")

    def test_value_semantics_hold_in_both_directions(self) -> None:
        """`a` and `r.tl` own their slots: a write to one never reaches the other."""
        if GCC is None or not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("needs gcc on an x86-64 Linux host")
        with tempfile.TemporaryDirectory() as directory:
            done = run_generated_c(Path(directory), "alias")
        printed = done.stdout.decode().splitlines()
        # sum(a) after `a.x = 100` and sum(r.tl) right after it.
        self.assertEqual(printed[3], "103")
        self.assertEqual(printed[4], "17")


class NestedValueDiagnosticTests(unittest.TestCase):
    """Every misuse is one positioned diagnostic with the reason it happened."""

    INVALID = [
        ("a number written into a whole nested member",
         '<let name="r" type="Rect"/><set name="r.tl" value="i64(1)"/>'
         '<print value="r.tl.x"/>',
         r"expected a whole Point value but got i64; copy a Point variable, a call "
         r"that returns Point, a Point array element or a whole Point member"),
        ("another struct written into a whole nested member",
         '<let name="r" type="Rect"/><let name="v" type="Vec"/>'
         '<set name="r.tl" value="v"/><print value="r.tl.x"/>',
         r"expected a whole Point value but got struct Vec; copy a Point value, "
         r"never a Vec one"),
        ("a whole nested member copied into a different struct",
         '<let name="r" type="Rect"/><let name="v" type="Vec" value="r.tl"/>'
         '<print value="v.z"/>',
         r"expected a whole Vec value but got struct Point"),
        ("a whole nested member read as a number",
         '<let name="r" type="Rect"/><print value="r.tl"/>',
         r"a whole struct Point value is not a number"),
        ("a whole nested member in arithmetic",
         '<let name="r" type="Rect"/><print value="r.tl + 1"/>',
         r"a whole struct Point value is not a number"),
        ("a whole nested member into a scalar variable",
         '<let name="r" type="Rect"/><let name="n" value="r.tl"/><print value="n"/>',
         r"a whole struct Point value is not a number"),
        ("a field passed as a whole struct argument",
         '<let name="r" type="Rect"/><print value="sum(r.tl.x)"/>',
         r"function 'sum' parameter 'p' requires struct Point; that member is "
         r"i64, not a whole Point value"),
        ("a whole nested member of the wrong type as an argument",
         '<let name="r" type="Rect"/><print value="area(r.tl)"/>',
         r"function 'area' parameter 'v' requires struct Vec; that member is "
         r"Point, not a whole Vec value"),
        ("an unknown member under a nested member",
         '<let name="r" type="Rect"/><set name="r.tz" value="i64(1)"/>'
         '<print value="r.tl.x"/>',
         r"struct Rect has no field 'tz'; it declares tl.x, tl.y, br.x, br.y"),
        ("a leaf used as a nested member target",
         '<let name="r" type="Rect"/><let name="p" type="Point"/>'
         '<set name="r.tl.x" value="p"/><print value="r.tl.x"/>',
         r"a whole struct Point value is not a number"),
    ]

    DECLARATIONS = DECLARATIONS + FUNCTIONS + (
        '<struct name="Vec"><field name="z" type="i64"/></struct>'
        '<function name="area" params="v:Vec" returns="i64">'
        '<return value="v.z"/></function>')

    def test_each_misuse_is_one_positioned_diagnostic(self) -> None:
        for label, body, fragment in self.INVALID:
            with self.subTest(label=label):
                source = ('<program>' + self.DECLARATIONS + '<main>' + body +
                          '<halt/></main></program>')
                with self.assertRaises(CompileError) as caught:
                    compile_html(source, target="linux")
                message = str(caught.exception)
                self.assertRegex(message, r"^line \d+, column \d+: ")
                self.assertRegex(message, fragment)

    def test_two_nested_members_that_would_share_a_helper_are_refused(self) -> None:
        """The helper name is part of the declaration, so the collision is too.

        A struct name ending in ``_`` and a field starting with ``_`` would join
        to one generated helper name; the declaration is refused instead of
        failing inside the generated C, far from the source.
        """
        source = ('<program>'
                  '<struct name="A"><field name="_b" type="H"/></struct>'
                  '<struct name="A_"><field name="b" type="H"/></struct>'
                  '<struct name="H"><field name="v" type="i64"/></struct>'
                  '<main><let name="a" type="A"/><print value="a._b.v"/>'
                  '<halt/></main></program>')
        with self.assertRaises(CompileError) as caught:
            compile_html(source, target="linux")
        message = str(caught.exception)
        self.assertRegex(message, r"^line \d+, column \d+: ")
        self.assertIn("nested members A._b and A_.b would share the generated "
                      "helper name 'htmlk_gather_A__b'", message)
        code, hint = diagnostics.hint_for(message)
        self.assertEqual(code, "HK202_TYPE")
        self.assertIn("Rename one struct or field", hint)

    def test_the_typed_ir_refuses_every_accepted_form_by_name(self) -> None:
        """HK213 is the one named gap; it is never a silently different copy."""
        forms = {
            "a read into a variable":
                '<let name="r" type="Rect"/><let name="p" type="Point" '
                'value="r.tl"/><print value="p.x"/>',
            "a write into a nested member":
                '<let name="r" type="Rect"/><set name="r.tl" value="r.br"/>'
                '<print value="r.tl.x"/>',
            "a nested array element target":
                '<array name="rs" type="Rect" length="2"/>'
                '<set name="rs[0].br" value="rs[1].tl"/>'
                '<print value="rs[0].br.x"/>',
            "a nested member argument":
                '<let name="r" type="Rect"/><print value="sum(r.tl)"/>',
        }
        for label, body in forms.items():
            with self.subTest(label=label):
                source = ('<program>' + DECLARATIONS + FUNCTIONS + '<main>' +
                          body + '<halt/></main></program>')
                with self.assertRaises(CompileError) as caught:
                    lower(source, target="linux")
                message = str(caught.exception)
                self.assertRegex(message, r"^line \d+, column \d+: ")
                self.assertIn("whole struct values", message)

    def test_the_refusal_maps_to_hk213_with_a_hint(self) -> None:
        code, hint = diagnostics.hint_for(
            "whole struct values (a struct return, a whole-struct copy or a "
            "whole nested member such as r.tl) are generated-C only: the typed "
            "IR and the direct machine-code backends do not carry them yet")
        self.assertEqual(code, "HK213_STRUCT_VALUE")
        self.assertIn("--native", hint)


class NestedValueGrammarTests(unittest.TestCase):
    """The published agent sheet states the new copy shape, not just the leaves."""

    def test_the_nesting_note_names_the_whole_member_forms(self) -> None:
        notes = [note for note in diagnostics.describe()["notes"]
                 if note.startswith("A value struct nests by value")]
        self.assertEqual(len(notes), 1, notes)
        note = notes[0]
        self.assertIn('<let name="q" type="Point" value="r.tl"/>', note)
        self.assertIn('<set name="r.tl" value="p"/>', note)

    def test_the_struct_parameter_note_lists_the_nested_source(self) -> None:
        notes = [note for note in diagnostics.describe()["notes"]
                 if "is a function parameter type" in note]
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("a whole nested Point member such as r.tl", notes[0])


if __name__ == "__main__":
    unittest.main()
