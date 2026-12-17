"""M2-UX23 value structs you can return and copy whole.

What this proves
----------------
* ``<function ... returns="Point">`` builds a struct locally and returns it by
  value; the caller owns the copy.
* A whole struct value is copied with ``<let type="Point" value="source"/>``,
  ``<set name="target" value="source"/>`` and
  ``<set name="pts[i]" value="source"/>``, where ``source`` is a ``Point``
  variable, a ``Point`` array element or a call that returns ``Point``.
* The generated C is real C: a host ``gcc`` compiles it with ``-Werror`` and
  the process prints the recorded bytes, including the value-semantics check
  (mutating the copy leaves the original alone).
* The typed IR, the direct x86-64 backends and the browser carry the same
  values: ``tests/test_struct_value_backends.py`` executes the direct Linux ELF
  and the browser HKEX and compares their bytes with the generated C.

What this does NOT prove
------------------------
* No QEMU boot, no Ring3 CPL3 guest and no physical hardware: the browser
  evidence here is the Unicorn CPU oracle with the kernel's two-page layout.
* Structs are still values, not an allocator or a pointer: there is no struct
  literal, no pointer, no comparison and no by-reference parameter.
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
from compiler.ir import ReturnIR, StructType, lower
from compiler.language import struct_code, struct_details

ROOT = Path(__file__).resolve().parents[1]
GCC = shutil.which("gcc")
HOST_EXECUTES_X86_64_LINUX = (sys.platform.startswith("linux")
                             and platform.machine() == "x86_64")

POINT = ('<struct name="Point"><field name="x" type="i64"/>'
         '<field name="y" type="i64"/></struct>')

#: A constructor, a by-value consumer, a whole copy, an array element copy and
#: a struct element read: one program that exercises every new form.
VALUES_PROGRAM = (
    '<program>' + POINT +
    '<function name="make" params="x:i64,y:i64" returns="Point">'
    '<let name="p" type="Point"/>'
    '<set name="p.x" value="x"/><set name="p.y" value="y"/>'
    '<return value="p"/></function>'
    '<function name="sum" params="p:Point" returns="i64">'
    '<return value="p.x + p.y"/></function>'
    '<function name="shifted" params="p:Point,d:i64" returns="Point">'
    '<let name="q" type="Point"/>'
    '<set name="q.x" value="p.x + d"/><set name="q.y" value="p.y + d"/>'
    '<return value="q"/></function>'
    '<main>'
    '<let name="a" type="Point" value="make(i64(3), i64(4))"/>'
    '<print value="sum(a)"/>'
    '<let name="b" type="Point" value="a"/>'
    '<set name="b.x" value="i64(10)"/>'
    '<print value="sum(a)"/>'
    '<print value="sum(b)"/>'
    '<let name="c" type="Point" value="shifted(a, i64(-1))"/>'
    '<print value="c.y"/>'
    '<set name="c" value="b"/>'
    '<print value="c.x"/>'
    '<array name="pts" type="Point" length="3"/>'
    '<set name="pts[1]" value="c"/>'
    '<let name="d" type="Point" value="pts[1]"/>'
    '<print value="d.x"/>'
    '<set name="pts[0]" value="make(i64(9), i64(9))"/>'
    '<print value="pts[0].y"/>'
    '<print>values ok</print>'
    '<halt/></main></program>')

EXPECTED_STDOUT = b"7\n7\n14\n3\n10\n10\n9\nvalues ok\n"


def c_target(source: str, target: str) -> str:
    return compile_html(source, target=target)


def run_generated_c(source: str, work: Path, name: str) -> subprocess.CompletedProcess:
    path = work / f"{name}.c"
    path.write_text(c_target(source, "linux"), encoding="utf-8")
    binary = work / name
    built = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(path), "-o", str(binary)],
        capture_output=True, text=True, timeout=180)
    if built.returncode != 0:
        raise AssertionError((built.stdout[-800:], built.stderr[-800:]))
    return subprocess.run([str(binary)], capture_output=True, timeout=60)


class StructValueCodegenTests(unittest.TestCase):
    """One generated-C program: return, copy, element copy, element read."""

    def test_the_generated_c_prints_the_recorded_bytes(self) -> None:
        if GCC is None:
            self.skipTest("gcc is required to build the generated C")
        if not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("the generated C targets x86-64 Linux")
        with tempfile.TemporaryDirectory() as directory:
            done = run_generated_c(VALUES_PROGRAM, Path(directory), "values")
        self.assertEqual((done.returncode, done.stdout), (0, EXPECTED_STDOUT))
        self.assertEqual(done.stderr, b"")

    def test_value_semantics_survive_the_copy(self) -> None:
        """`b` changes, `a` does not: the copy owns its own slots."""
        if GCC is None or not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("needs gcc on an x86-64 Linux host")
        with tempfile.TemporaryDirectory() as directory:
            done = run_generated_c(VALUES_PROGRAM, Path(directory), "alias")
        printed = done.stdout.decode().splitlines()
        self.assertEqual(printed[0], printed[1], "copying changed the original")
        self.assertEqual(printed[2], "14", "the copy did not keep its own write")

    def test_all_three_c_targets_emit_the_same_struct_forms(self) -> None:
        """Kernel, Linux and Ring3 share one C emitter, so all three carry it."""
        for target in ("linux", "kernel", "user"):
            with self.subTest(target=target):
                source = VALUES_PROGRAM
                if target == "kernel":
                    source = source.replace("<program>", '<kernel arch="x86_64">', 1)
                    source = source.replace("</program>", "</kernel>")
                    source = source.replace("<main>", "<onboot>").replace("</main>", "</onboot>")
                generated = c_target(source, target)
                self.assertIn("struct htmlk_struct_Point htmlk_fn_make(", generated)
                self.assertIn("struct htmlk_struct_Point htmlk_fn_shifted(", generated)
                self.assertIn("int64_t htmlk_fn_sum(struct htmlk_struct_Point", generated)
                # A whole copy is one aggregate copy, not a field loop.
                self.assertIn("htmlk_v_b = htmlk_v_a;", generated)
                self.assertIn("htmlk_v_c = htmlk_v_b;", generated.replace(
                    "htmlk_v_c = htmlk_v_b;", "htmlk_v_c = htmlk_v_b;"))
                self.assertIn("= htmlk_fn_make(", generated)

    def test_a_struct_return_is_a_value_with_its_own_type(self) -> None:
        from compiler.language import parse
        parsed = parse(VALUES_PROGRAM)
        self.assertEqual(struct_details(parsed.functions["make"].return_type), "Point")
        self.assertEqual(struct_details(parsed.functions["sum"].return_type), None)
        self.assertEqual(parsed.functions["sum"].return_type, "i64")
        self.assertEqual(parsed.functions["make"].return_type, struct_code("Point"))


class StructValueDiagnosticTests(unittest.TestCase):
    """Every misuse is one positioned diagnostic with the reason it happened."""

    INVALID = [
        ("a struct return copies a number",
         '<program>' + POINT +
         '<function name="make" params="x:i64" returns="Point">'
         '<return value="x"/></function>'
         '<main><let name="a" type="Point" value="make(i64(1))"/>'
         '<print value="a.x"/><halt/></main></program>',
         r"expected a whole Point value but got i64"),
        ("a copy from a different struct",
         '<program>' + POINT +
         '<struct name="Vec"><field name="x" type="i64"/></struct>'
         '<main><let name="v" type="Vec"/><let name="p" type="Point" value="v"/>'
         '<print>ok</print><halt/></main></program>',
         r"expected a whole Point value but got struct Vec"),
        ("a copy from a field",
         '<program>' + POINT +
         '<main><let name="p" type="Point"/><let name="q" type="Point" value="p.x"/>'
         '<print>ok</print><halt/></main></program>',
         r"expected a whole Point value but got i64"),
        ("a struct value printed as a number",
         '<program>' + POINT +
         '<main><let name="p" type="Point"/><print value="p"/>'
         '<print>ok</print><halt/></main></program>',
         r"a whole struct Point value is not a number"),
        ("a struct value converted to an integer",
         '<program>' + POINT +
         '<main><let name="p" type="Point"/><print value="u64(p)"/>'
         '<print>ok</print><halt/></main></program>',
         r"u64\(\.\.\.\) conversion requires an integer; a whole struct Point"),
        ("a struct value passed to an integer parameter",
         '<program>' + POINT +
         '<function name="twice" params="x:u64" returns="u64">'
         '<return value="x + x"/></function>'
         '<main><let name="p" type="Point"/><print value="twice(p)"/>'
         '<print>ok</print><halt/></main></program>',
         r"function 'twice' parameter 'x' requires u64; a whole struct Point"),
        ("an unknown struct return type",
         '<program>' + POINT +
         '<function name="f" params="" returns="Ghost"><return value="1"/></function>'
         '<main><print value="f()"/><halt/></main></program>',
         r"unknown struct type 'Ghost' in returns="),
        ("an undefined copy source",
         '<program>' + POINT +
         '<main><let name="p" type="Point" value="ghost"/>'
         '<print>ok</print><halt/></main></program>',
         r"undefined variable 'ghost'"),
    ]

    def test_each_misuse_is_one_positioned_diagnostic(self) -> None:
        for label, source, fragment in self.INVALID:
            with self.subTest(label=label):
                with self.assertRaises(CompileError) as caught:
                    compile_html(source, target="linux")
                message = str(caught.exception)
                self.assertRegex(message, r"^line \d+, column \d+: ")
                self.assertRegex(message, fragment)

    def test_a_whole_struct_value_is_never_a_silent_number(self) -> None:
        """The same mistake reads the same way on the IR path."""
        source = ('<program>' + POINT +
                  '<main><let name="p" type="Point"/><print value="p"/>'
                  '<print>ok</print><halt/></main></program>')
        with self.assertRaises(CompileError) as caught:
            compile_html(source, target="linux")
        c_message = str(caught.exception)
        with self.assertRaises(CompileError) as caught:
            lower(source, target="linux")
        self.assertEqual(str(caught.exception), c_message)


class GrammarNoteTests(unittest.TestCase):
    """Issue #242: the published grammar may not contradict itself about structs.

    `describe()` is not documentation by description: `scripts/build_public_
    language_grammar.py` publishes it as htmlk-language.json, and the /live/
    grammar viewer and coding agents read that file as the contract. A note that
    says struct parameters do not exist while the next note documents
    `params="p:Point"` misdirects every reader, so the notes are tested here.
    """

    def notes(self) -> list[str]:
        return diagnostics.describe()["notes"]

    def test_no_note_claims_struct_parameters_or_returns_are_missing(self) -> None:
        for note in self.notes():
            with self.subTest(note=note[:60]):
                self.assertNotIn("parameter or return yet", note)
                self.assertNotIn("no struct literal, whole-struct", note)

    def test_the_value_struct_note_names_what_is_implemented(self) -> None:
        # M2-UX24 adds a second value-struct note (nesting); this one stays the
        # declaration/copy note it was written for.
        value_notes = [note for note in self.notes()
                       if note.startswith("A value struct is declared")]
        self.assertEqual(len(value_notes), 1, value_notes)
        note = value_notes[0]
        self.assertIn('params="p:Point"', note)
        self.assertIn('returns="Point"', note)
        self.assertIn('<set name="q" value="p"/>', note)
        # The one thing that is still missing is stated, not implied.
        self.assertIn("no struct literal, pointer or struct field order yet", note)
        # M2-UX26 replaced the old "no comparison" limit by naming equality.
        self.assertIn("== and != compare two values of one declared struct type",
                      note)

    def test_the_parameter_note_documents_by_value_copies(self) -> None:
        parameter_notes = [note for note in self.notes()
                           if "is a function parameter type" in note]
        self.assertEqual(len(parameter_notes), 1, parameter_notes)
        note = parameter_notes[0]
        self.assertIn("a function return type", note)
        self.assertIn("passed by value", note)
        self.assertIn("never copied into a struct parameter", note)

    def test_the_published_grammar_carries_the_corrected_notes(self) -> None:
        """The generated htmlk-language.json is describe(), byte for byte."""
        import json
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "language.json"
            done = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "build_public_language_grammar.py"),
                 "--out", str(out)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            published = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(published["notes"], self.notes())
        self.assertFalse(any("parameter or return yet" in note
                             for note in published["notes"]))


class StructValueBackendTests(unittest.TestCase):
    """M2-UX28: every backend carries a whole struct value, by name or not at all."""

    def test_the_typed_ir_carries_a_struct_return(self) -> None:
        typed = lower(VALUES_PROGRAM, target="linux")
        make = typed.function("make")
        self.assertIsInstance(make.return_type, StructType)
        self.assertEqual(make.return_type.name, "Point")
        self.assertEqual([(param.name, type(param.type).__name__)
                          for param in make.params],
                         [("x", "Type"), ("y", "Type")])
        returns = [node for node in make.body if isinstance(node, ReturnIR)]
        self.assertEqual(len(returns), 1)
        self.assertIsInstance(returns[0].value.type, StructType)

    def test_the_typed_ir_carries_every_whole_copy(self) -> None:
        cases = {
            "a struct initialiser copy":
                '<let name="a" type="Point"/><let name="b" type="Point" '
                'value="a"/><print value="b.x"/>',
            "a whole-variable assignment":
                '<let name="a" type="Point"/><let name="b" type="Point"/>'
                '<set name="b" value="a"/><print value="b.x"/>',
            "a whole array-element assignment":
                '<let name="a" type="Point"/>'
                '<array name="pts" type="Point" length="2"/>'
                '<set name="pts[0]" value="a"/><print value="a.x"/>',
            "a whole array-element read":
                '<array name="pts" type="Point" length="2"/>'
                '<let name="t" type="Point" value="pts[0]"/><print value="t.x"/>',
        }
        for label, body in cases.items():
            with self.subTest(label=label):
                source = ('<program>' + POINT + '<main>' + body +
                          '<halt/></main></program>')
                typed = lower(source, target="linux")
                blocks = [expr for expr in typed.expressions()
                          if isinstance(expr.type, StructType)]
                self.assertTrue(blocks, "no struct value in the lowered program")

    def test_the_native_cli_accepts_the_same_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "values.html"
            path.write_text(VALUES_PROGRAM, encoding="utf-8")
            done = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "htmlk.py"),
                 "check", "--native", str(path), "--json"],
                cwd=ROOT, capture_output=True, text=True, timeout=120)
        report = __import__("json").loads(done.stdout)
        self.assertTrue(report["ok"], report["diagnostics"])
        self.assertEqual(report["codegen"], "native")
        self.assertGreater(report["native"]["text_bytes"], 0)

    def test_the_browser_exporter_carries_the_same_source(self) -> None:
        from scripts import ir_export
        document = ir_export.export_source(VALUES_PROGRAM)
        self.assertEqual(document["schema_version"], ir_export.SCHEMA_VERSION)
        make = [fn for fn in document["functions"] if fn["name"] == "make"][0]
        self.assertEqual(make["return_type"], "struct:Point")
        self.assertEqual([declaration["name"] for declaration in document["structs"]],
                         ["Point"])

    def test_the_typed_ir_and_the_c_path_agree_on_every_misuse(self) -> None:
        """One front end: the two lowerings word a struct misuse identically."""
        for label, source, fragment in StructValueDiagnosticTests.INVALID:
            with self.subTest(label=label):
                with self.assertRaises(CompileError) as caught_c:
                    compile_html(source, target="linux")
                with self.assertRaises(CompileError) as caught_ir:
                    lower(source, target="linux")
                self.assertEqual(str(caught_c.exception), str(caught_ir.exception))
                self.assertRegex(str(caught_ir.exception), fragment)


if __name__ == "__main__":
    unittest.main()
