"""M2-UX28 — a whole struct value on every backend, executed and compared.

What this proves
----------------
* The typed IR carries a whole struct value as one block of 8-byte slots: a
  struct return, a by-value struct parameter, a whole copy of a variable, one
  struct array element and a whole nested member such as ``r.tl``.
* The direct x86-64 backends (Linux ELF, relocatable kernel object, Ring3 HKEX)
  lower that block with one private convention: a struct argument is the
  address of the caller's slots, and a struct return writes through ``R11``
  into the caller's block. No C compiler is involved.
* The browser backend (``site/live/x86.mjs``) lowers the *same* exported IR, so
  the browser-built HKEX runs the same program with the same values.
* The generated C stays the oracle: where ``gcc`` exists the same source is
  compiled and executed and must print the recorded bytes.

What this does NOT prove
------------------------
* No QEMU boot, no CPL3 guest and no physical hardware. The browser evidence is
  the Unicorn CPU oracle with the kernel's two-page layout.
* No performance claim: the copy is one load and one store per slot and this
  module measures nothing.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import (  # noqa: E402
    ArrayLoadIR, CallIR, FieldIR, LetIR, SetFieldIR, StoreIR, StructType, VarIR,
    lower,
)
from scripts import ir_export  # noqa: E402

GCC = shutil.which("gcc")
HOST_EXECUTES_X86_64_LINUX = (sys.platform.startswith("linux")
                             and platform.machine() == "x86_64")

POINT = ('<struct name="Point"><field name="x" type="i64"/>'
         '<field name="y" type="i64"/></struct>')
RECT = ('<struct name="Rect"><field name="tl" type="Point"/>'
        '<field name="br" type="Point"/></struct>')

FUNCTIONS = (
    '<function name="make" params="x:i64,y:i64" returns="Point">'
    '<let name="p" type="Point"/><set name="p.x" value="x"/>'
    '<set name="p.y" value="y"/><return value="p"/></function>'
    '<function name="sum2" params="p:Point" returns="i64">'
    '<return value="p.x + p.y"/></function>'
    '<function name="shift1" params="p:Point,d:i64" returns="Point">'
    '<let name="q" type="Point"/><set name="q.x" value="p.x + d"/>'
    '<set name="q.y" value="p.y + d"/><return value="q"/></function>')

#: One program with every whole-value form, sized for the Ring3 report budget
#: (7 numeric reports plus one text report) so the very same source is valid for
#: all four targets.
VALUES_PROGRAM = (
    '<program>' + POINT + RECT + FUNCTIONS + '<main>'
    '<let name="a" type="Point" value="make(i64(3), i64(4))"/>'
    '<print value="sum2(a)"/>'
    '<let name="b" type="Point" value="shift1(a, i64(1))"/>'
    '<print value="sum2(b)"/>'
    '<set name="b.x" value="i64(10)"/>'
    '<print value="sum2(a)"/>'
    '<let name="r" type="Rect"/>'
    '<set name="r.br" value="b"/>'
    '<print value="sum2(r.br)"/>'
    '<array name="pts" type="Point" length="2"/>'
    '<set name="pts[1]" value="a"/>'
    '<let name="c" type="Point" value="pts[1]"/>'
    '<if test="c == a"><print value="1"/></if>'
    '<set name="r.tl" value="make(i64(-2), i64(-3))"/>'
    '<print value="sum2(r.tl)"/>'
    '<print>struct values</print><halt/></main></program>')

#: Recorded from an independent reading of the program, not from an emitter:
#: sum2(a)=7, sum2(shift1(a,1))=(4,5)=9, the copy's write left `a` at 7,
#: b=(10,5) so sum2(r.br)=15, c == a, sum2(-2 + -3) = -5.
EXPECTED_STDOUT = b"7\n9\n7\n15\n1\n-5\nstruct values\n"


def as_target(source: str, target: str) -> str:
    """The same program in the root form one target requires."""
    if target != "kernel":
        return source
    return (source.replace("<program>", '<kernel arch="x86_64">', 1)
            .replace("</program>", "</kernel>")
            .replace("<main>", "<onboot>").replace("</main>", "</onboot>"))


def run_native(source: str, work: Path, name: str = "program") -> subprocess.CompletedProcess:
    binary = work / name
    native_x86.compile_source(source).write(binary)
    binary.chmod(0o755)
    return subprocess.run([str(binary)], capture_output=True, timeout=60)


def run_generated_c(source: str, work: Path, name: str = "program") -> subprocess.CompletedProcess:
    path = work / f"{name}.c"
    path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / f"{name}-c"
    built = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(path), "-o", str(binary)],
        capture_output=True, text=True, timeout=180)
    if built.returncode != 0:
        raise AssertionError((built.stdout[-800:], built.stderr[-800:]))
    return subprocess.run([str(binary)], capture_output=True, timeout=60)


def node_binary() -> str | None:
    candidate = os.environ.get("HTMLK_NODE") or "node"
    return shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)


def browser_reports(state: dict) -> bytes:
    """Render a Unicorn run exactly as the Linux process would print it."""
    rendered = "".join(f"{value}\n" for value, _signed in state["reports"])
    rendered += "".join(payload.decode("latin-1") for payload in state["texts"])
    return rendered.encode("latin-1")


class TypedIrShapeTests(unittest.TestCase):
    """One aggregate shape in the IR: a slot block, never a scalar."""

    def test_a_struct_value_is_a_block_everywhere(self) -> None:
        typed = lower(VALUES_PROGRAM, target="linux")
        blocks = [expr for expr in typed.expressions()
                  if isinstance(expr.type, StructType)]
        kinds = {type(expr).__name__ for expr in blocks}
        self.assertEqual(kinds, {"CallIR", "VarIR", "FieldIR", "ArrayLoadIR"},
                         sorted(kinds))
        self.assertEqual([function.return_type.name if isinstance(
            function.return_type, StructType) else function.return_type.value
            for function in typed.functions], ["Point", "i64", "Point"])

    def test_a_whole_copy_is_one_statement_with_a_block_value(self) -> None:
        copies = [node for node in lower(VALUES_PROGRAM, target="linux").entry
                  if isinstance(node, LetIR) and isinstance(node.value.type, StructType)]
        self.assertEqual([node.binding.name for node in copies], ["a", "b", "c"])
        member = [node for node in lower(VALUES_PROGRAM, target="linux").entry
                  if isinstance(node, SetFieldIR) and node.field == "tl"]
        self.assertEqual(len(member), 1)
        self.assertEqual(member[0].index, 0)
        self.assertIsInstance(member[0].value.type, StructType)
        store = [node for node in lower(VALUES_PROGRAM, target="linux").entry
                 if isinstance(node, StoreIR)]
        self.assertEqual(len(store), 1)
        self.assertIsInstance(store[0].value.type, StructType)

    def test_a_struct_argument_is_a_place_not_a_scalar_conversion(self) -> None:
        typed = lower(VALUES_PROGRAM, target="linux")
        calls = [expr for expr in typed.expressions()
                 if isinstance(expr, CallIR) and expr.name == "sum2"]
        self.assertTrue(calls)
        for call in calls:
            self.assertIsInstance(call.args[0].type, StructType)
            self.assertIsInstance(call.args[0], (VarIR, FieldIR, ArrayLoadIR))

    def test_a_struct_returning_call_nested_in_a_call_binds_one_local(self) -> None:
        """`sum2(make(...))` runs the inner call once, through one hidden <let>."""
        source = ('<program>' + POINT + FUNCTIONS +
                  '<main><print value="sum2(make(i64(1), i64(2)))"/>'
                  '<print>ok</print><halt/></main></program>')
        entry = lower(source, target="linux").entry
        hidden = [node for node in entry
                  if isinstance(node, LetIR) and isinstance(node.value, CallIR)]
        self.assertEqual([node.binding.name for node in hidden], ["htmlk_value_0"])
        self.assertEqual(hidden[0].binding.kind, "local")


class NativeExecutionTests(unittest.TestCase):
    """The direct machine code really runs and prints the recorded bytes."""

    def test_the_direct_linux_elf_prints_the_recorded_bytes(self) -> None:
        if not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("the direct backend targets x86-64 Linux")
        with tempfile.TemporaryDirectory() as directory:
            done = run_native(VALUES_PROGRAM, Path(directory))
        self.assertEqual((done.returncode, done.stdout), (0, EXPECTED_STDOUT))
        self.assertEqual(done.stderr, b"")

    def test_the_generated_c_prints_the_same_bytes(self) -> None:
        if GCC is None or not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("needs gcc on an x86-64 Linux host")
        with tempfile.TemporaryDirectory() as directory:
            done = run_generated_c(VALUES_PROGRAM, Path(directory))
        self.assertEqual((done.returncode, done.stdout), (0, EXPECTED_STDOUT))

    def test_the_same_source_builds_for_kernel_and_ring3(self) -> None:
        for target in ("kernel", "user"):
            with self.subTest(target=target):
                source = as_target(VALUES_PROGRAM, target)
                if target == "kernel":
                    image = native_x86.compile_kernel_source(source)
                    self.assertIn("kernel_main",
                                  [symbol.name for symbol in image.symbols])
                    self.assertTrue(image.text)
                else:
                    image = native_x86.compile_user_source(source)
                    self.assertEqual(image.image[:4], b"HKEX")

    def test_two_builds_of_one_source_are_byte_identical(self) -> None:
        first = native_x86.compile_source(VALUES_PROGRAM).data
        second = native_x86.compile_source(VALUES_PROGRAM).data
        self.assertEqual(first, second)

    def test_a_value_struct_still_fits_the_ring3_page(self) -> None:
        """The aggregate convention costs the four caller-saved slots it needs."""
        image = native_x86.compile_user_source(as_target(VALUES_PROGRAM, "user"))
        self.assertLessEqual(len(image.image), 4096)
        self.assertLessEqual(len(image.code), 4096 - 32)


class BrowserExecutionTests(unittest.TestCase):
    """The browser backend lowers the same IR; Unicorn runs the same bytes."""

    def setUp(self) -> None:
        if node_binary() is None:
            self.skipTest("Node.js is required for the browser backend")
        try:
            import unicorn  # noqa: F401
        except ImportError:
            self.skipTest("unicorn is not installed")

    def build(self, source: str, work: Path) -> bytes:
        from scripts.build_browser_hkex import build
        path = work / "program.html"
        path.write_text(source, encoding="utf-8")
        image = work / "program.hke"
        build(path, image)
        return image.read_bytes()

    def run_image(self, image: bytes) -> dict:
        from test_browser_hkex_cpu import run  # scripts/ is on sys.path in that helper
        return run(image)

    def test_the_browser_prints_the_same_bytes_as_the_direct_elf(self) -> None:
        sys.path.insert(0, str(ROOT / "scripts"))
        with tempfile.TemporaryDirectory() as directory:
            image = self.build(VALUES_PROGRAM, Path(directory))
        state = self.run_image(image)
        self.assertIsNone(state["fault"])
        self.assertEqual(state["exit"], 0)
        self.assertEqual(browser_reports(state), EXPECTED_STDOUT)

    def test_the_exported_document_names_the_struct_slots(self) -> None:
        document = ir_export.export_source(VALUES_PROGRAM)
        self.assertEqual([declaration["name"] for declaration in document["structs"]],
                         ["Point", "Rect"])
        rect = [declaration for declaration in document["structs"]
                if declaration["name"] == "Rect"][0]
        self.assertEqual([field["name"] for field in rect["fields"]],
                         ["tl.x", "tl.y", "br.x", "br.y"])
        kinds = {node["kind"] for node in document["entry"]}
        self.assertIn("store", kinds)
        self.assertIn("set_field", kinds)
        returns = [node for node in document["entry"]
                   if node["kind"] == "print_value"
                   and node["value"]["kind"] == "call"]
        self.assertTrue(returns)
        self.assertEqual(returns[0]["value"]["args"][0]["type"], "struct:Point")

    def test_the_browser_refuses_a_struct_value_of_an_unknown_type(self) -> None:
        """A struct place whose type names no declared struct fails closed."""
        document = ir_export.export_source(VALUES_PROGRAM)
        call = [node for node in document["entry"]
                if node["kind"] == "print_value" and node["value"]["kind"] == "call"][0]
        call["value"]["args"][0]["type"] = "struct:Ghost"
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            ir_path = work / "program.ir.json"
            out_path = work / "program.hke"
            ir_path.write_text(ir_export.to_json(document), encoding="utf-8")
            done = subprocess.run(
                [node_binary(), str(ROOT / "scripts" / "build_browser_hkex.mjs"),
                 "--ir", str(ir_path), "--out", str(out_path)],
                cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertNotEqual(done.returncode, 0, "an undeclared struct type was accepted")
        self.assertIn("HKX", done.stdout + done.stderr)

    def test_a_struct_array_element_outside_its_length_faults(self) -> None:
        """The one bounds guard per row is the same guard a scalar element has."""
        source = ('<program>' + POINT +
                  '<main><array name="pts" type="Point" length="2"/>'
                  '<let name="i" type="u64" value="u64(5)"/>'
                  '<let name="p" type="Point" value="pts[i]"/>'
                  '<print value="p.x"/><print>ok</print><halt/></main></program>')
        sys.path.insert(0, str(ROOT / "scripts"))
        with tempfile.TemporaryDirectory() as directory:
            image = self.build(source, Path(directory))
        state = self.run_image(image)
        self.assertIsNotNone(state["fault"], state)


class CliContractTests(unittest.TestCase):
    """`htmlk check --native` and the browser exporter agree with the C path."""

    def test_check_native_reports_no_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "values.html"
            path.write_text(VALUES_PROGRAM, encoding="utf-8")
            done = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "htmlk.py"),
                 "check", "--native", str(path), "--json"],
                cwd=ROOT, capture_output=True, text=True, timeout=120)
        report = json.loads(done.stdout)
        self.assertTrue(report["ok"], report["diagnostics"])
        self.assertEqual(report["codegen"], "native")

    def test_every_target_checks_the_same_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            for target in ("linux", "kernel", "user"):
                with self.subTest(target=target):
                    path = Path(directory) / f"values-{target}.html"
                    path.write_text(as_target(VALUES_PROGRAM, target), encoding="utf-8")
                    done = subprocess.run(
                        [sys.executable, str(ROOT / "scripts" / "htmlk.py"),
                         "check", "--native", "--target", target, str(path), "--json"],
                        cwd=ROOT, capture_output=True, text=True, timeout=120)
                    report = json.loads(done.stdout)
                    self.assertTrue(report["ok"], report["diagnostics"])


if __name__ == "__main__":
    unittest.main()
