"""Whole-struct ``==`` / ``!=`` over ``bool`` fields (flat and nested).

What this proves
----------------
* A declared struct with a ``bool`` field — directly, in a nested struct, or
  as the only field — compares with ``==`` / ``!=`` on every backend.
  ``Type.BOOL`` has no integer width, so the per-slot ``CompareIR`` lowered by
  ``_struct_equality`` uses the same unsigned 64-bit operand type as a
  bool-vs-bool comparison (``Type.U64``): a bool slot is canonical 0/1 in its
  8-byte slot, and the field read itself stays ``Type.BOOL``.
* Generated C (``gcc -Werror``) and the direct N2 Linux ELF print the same
  bytes for flat, mixed, nested, array-element, call-result and one-slot bool
  structs, for ``==`` and ``!=`` over false and true values.
* The direct N3 Ring3 HKEX and kernel images compile, and the browser-built
  HKEX reports the recorded values on Unicorn.

What this does NOT prove
------------------------
* No QEMU boot, no CPL3 guest and no physical hardware.
* No bool array, struct literal, pointer or ordering comparison.
"""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler.htmlk import compile_html
from compiler.ir import (BoolOpIR, CompareIR, FieldIR, IfIR, Type, lower)

ROOT = Path(__file__).resolve().parents[1]
GCC = shutil.which("gcc")
NODE = shutil.which("node")
HOST_EXECUTES_X86_64_LINUX = (sys.platform.startswith("linux")
                             and platform.machine() == "x86_64")

#: The fuzzer's minimal repro: one bool field, two zero values, ``==``.
REPRO_PROGRAM = (
    '<program>'
    '<struct name="S"><field name="on" type="bool"/></struct>'
    '<main>'
    '<let name="p" type="S"/><let name="q" type="S"/>'
    '<if test="p == q"><print value="1"/></if>'
    '<halt/></main></program>')

#: Generated C vs direct ELF: a one-slot bool struct, a bool-first and a
#: bool-last mixed struct, a two-level nested bool struct, a struct-returning
#: call, a struct parameter and one checked array element.
VALUES_PROGRAM = (
    '<program>'
    '<struct name="S"><field name="on" type="bool"/></struct>'
    '<struct name="B"><field name="flag" type="bool"/>'
    '<field name="n" type="u64"/></struct>'
    '<struct name="C"><field name="n" type="i64"/>'
    '<field name="flag" type="bool"/></struct>'
    '<struct name="Inner"><field name="flag" type="bool"/>'
    '<field name="n" type="i64"/></struct>'
    '<struct name="Outer"><field name="inner" type="Inner"/>'
    '<field name="off" type="bool"/></struct>'
    '<function name="make_s" params="on:bool" returns="S">'
    '<let name="r" type="S"/><set name="r.on" value="on"/>'
    '<return value="r"/></function>'
    '<function name="same_s" params="a:S,b:S" returns="u64">'
    '<if test="a == b"><return value="1"/></if>'
    '<return value="0"/></function>'
    '<main>'
    '<let name="p" type="S"/><let name="q" type="S"/>'
    '<if test="p == q"><print value="1"/></if>'
    '<if test="p != q"><print value="99"/></if>'
    '<set name="p.on" value="true"/>'
    '<if test="p != q"><print value="2"/></if>'
    '<if test="p == q"><print value="99"/></if>'
    '<set name="q.on" value="true"/>'
    '<if test="p == q"><print value="3"/></if>'
    '<if test="p != q"><print value="99"/></if>'
    '<print value="same_s(p, make_s(true))"/>'
    '<print value="same_s(p, make_s(false))"/>'
    '<if test="p == make_s(true)"><print value="4"/></if>'
    '<if test="make_s(false) != q"><print value="5"/></if>'
    '<let name="b1" type="B"/><let name="b2" type="B"/>'
    '<if test="b1 == b2"><print value="10"/></if>'
    '<set name="b1.flag" value="true"/>'
    '<if test="b1 != b2"><print value="11"/></if>'
    '<set name="b2.flag" value="true"/><set name="b2.n" value="7"/>'
    '<set name="b1.n" value="7"/>'
    '<if test="b1 == b2"><print value="12"/></if>'
    '<set name="b1.n" value="8"/>'
    '<if test="b1 != b2"><print value="13"/></if>'
    '<let name="c1" type="C"/><let name="c2" type="C"/>'
    '<if test="c1 == c2"><print value="20"/></if>'
    '<set name="c1.n" value="i64(-3)"/><set name="c2.n" value="i64(-3)"/>'
    '<if test="c1 == c2"><print value="21"/></if>'
    '<set name="c2.flag" value="true"/>'
    '<if test="c1 != c2"><print value="22"/></if>'
    '<set name="c1.flag" value="true"/>'
    '<if test="c1 == c2"><print value="23"/></if>'
    '<let name="a" type="Outer"/><let name="d" type="Outer"/>'
    '<if test="a == d"><print value="30"/></if>'
    '<set name="a.inner.flag" value="true"/>'
    '<if test="a != d"><print value="31"/></if>'
    '<set name="d.inner.flag" value="true"/>'
    '<if test="a == d"><print value="32"/></if>'
    '<set name="d.off" value="true"/>'
    '<if test="a != d"><print value="33"/></if>'
    '<set name="a.off" value="true"/>'
    '<set name="a.inner.n" value="i64(-9)"/>'
    '<set name="d.inner.n" value="i64(-9)"/>'
    '<if test="a == d"><print value="34"/></if>'
    '<array name="arr" type="S" length="3"/>'
    '<let name="i" type="u64" value="2"/>'
    '<if test="arr[i] == p"><print value="99"/></if>'
    '<set name="arr[i]" value="p"/>'
    '<if test="arr[i] == p"><print value="40"/></if>'
    '<if test="arr[i] != q"><print value="99"/></if>'
    '<print>bool struct ok</print>'
    '<halt/></main></program>')

VALUES_STDOUT = (b"1\n"     # zero bool values are equal
                 b"2\n"     # true != false
                 b"3\n"     # true == true
                 b"1\n"     # same_s(p, make_s(true))
                 b"0\n"     # same_s(p, make_s(false))
                 b"4\n"     # p == make_s(true), a call result compared directly
                 b"5\n"     # make_s(false) != q
                 b"10\n"    # B: zero bool/u64 fields are equal
                 b"11\n"    # B: setting the bool field differs
                 b"12\n"    # B: bool and u64 equal again
                 b"13\n"    # B: changing the u64 field differs, bool still equal
                 b"20\n"    # C: zero i64/bool fields are equal
                 b"21\n"    # C: equal signed fields
                 b"22\n"    # C: changing the trailing bool field differs
                 b"23\n"    # C: both bool fields true and signed fields equal
                 b"30\n"    # Outer: zero nested bools are equal
                 b"31\n"    # Outer: nested bool field differs
                 b"32\n"    # Outer: nested bool field equal again
                 b"33\n"    # Outer: sibling bool field differs
                 b"34\n"    # Outer: all equal with a signed nested field
                 b"40\n"    # struct array element with a bool field
                 b"bool struct ok\n")

#: Struct variables only, six numeric reports plus one text report: this stays
#: inside the Ring3 report budget, so the browser-built HKEX must report the
#: same values.
PARITY_PROGRAM = (
    '<program>'
    '<struct name="S"><field name="on" type="bool"/></struct>'
    '<struct name="Inner"><field name="flag" type="bool"/>'
    '<field name="n" type="i64"/></struct>'
    '<struct name="Outer"><field name="inner" type="Inner"/>'
    '<field name="off" type="bool"/></struct>'
    '<main>'
    '<let name="p" type="S"/><let name="q" type="S"/>'
    '<let name="flag" type="u64" value="0"/>'
    '<if test="p == q"><set name="flag" value="1"/></if>'
    '<print value="flag"/>'
    '<set name="p.on" value="true"/>'
    '<if test="p != q"><set name="flag" value="2"/></if>'
    '<print value="flag"/>'
    '<set name="q.on" value="true"/>'
    '<if test="p == q and not (p != q)"><set name="flag" value="3"/></if>'
    '<print value="flag"/>'
    '<let name="a" type="Outer"/><let name="b" type="Outer"/>'
    '<set name="a.inner.flag" value="true"/>'
    '<if test="a != b"><set name="flag" value="4"/></if>'
    '<print value="flag"/>'
    '<set name="b.inner.flag" value="true"/>'
    '<if test="a == b"><set name="flag" value="5"/></if>'
    '<print value="flag"/>'
    '<set name="a.off" value="true"/><set name="a.inner.n" value="i64(-7)"/>'
    '<if test="a != b"><set name="flag" value="6"/></if>'
    '<print value="flag"/>'
    '<print>bool struct equality</print>'
    '<halt/></main></program>')

PARITY_REPORTS = [(1, False), (2, False), (3, False), (4, False),
                  (5, False), (6, False)]
PARITY_TEXTS = [b"bool struct equality\n"]


def first_test(entry) -> object:
    """The test expression of the first <if> in the entry block."""
    for node in entry:
        if isinstance(node, IfIR):
            return node.test
    raise AssertionError("the entry block has no branch to test")


def kernel_program(source: str) -> str:
    return (source.replace("<program>", '<kernel arch="x86_64">', 1)
            .replace("</program>", "</kernel>")
            .replace("<main>", "<onboot>").replace("</main>", "</onboot>"))


def build_and_run_c(work: Path, source: str, name: str) -> subprocess.CompletedProcess:
    path = work / f"{name}.c"
    path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / name
    built = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(path), "-o", str(binary)],
        capture_output=True, text=True, timeout=180)
    if built.returncode != 0:
        raise AssertionError((built.stdout[-800:], built.stderr[-800:]))
    return subprocess.run([str(binary)], capture_output=True, timeout=60)


def browser_state(program: str, name: str) -> dict:
    """Build one user program with the shipped browser backend and execute it."""
    import gc
    from scripts.build_browser_hkex import build
    from scripts.test_browser_hkex_cpu import run
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / f"{name}.html"
        source.write_text(program, encoding="utf-8")
        image = build(source, Path(directory) / f"{name}.hke", node=NODE)
    state = run(image)
    gc.collect()
    return state


class StructEqualityBoolIRTests(unittest.TestCase):
    """A bool slot lowers to a 64-bit unsigned comparison, not a bool width."""

    def test_a_one_slot_bool_struct_compares_as_u64(self) -> None:
        test = first_test(lower(REPRO_PROGRAM, target="linux").entry)
        self.assertIsInstance(test, CompareIR)
        self.assertEqual(test.op.value, "==")
        self.assertEqual(test.operand_type, Type.U64)
        self.assertIsInstance(test.left, FieldIR)
        self.assertIsInstance(test.right, FieldIR)
        self.assertEqual(test.left.type, Type.BOOL)
        self.assertEqual(test.left.field, "on")

    def test_flat_and_nested_bool_slots_all_use_u64(self) -> None:
        source = (
            '<program>'
            '<struct name="Inner"><field name="flag" type="bool"/>'
            '<field name="n" type="i64"/></struct>'
            '<struct name="Outer"><field name="inner" type="Inner"/>'
            '<field name="off" type="bool"/></struct>'
            '<main><let name="a" type="Outer"/><let name="b" type="Outer"/>'
            '<if test="a != b"><print value="1"/></if>'
            '<halt/></main></program>')
        test = first_test(lower(source, target="linux").entry)
        self.assertIsInstance(test, BoolOpIR)
        self.assertEqual(test.op.value, "or")
        operands = [(operand.left.field, operand.left.type,
                     operand.operand_type) for operand in test.operands]
        self.assertEqual(operands, [
            ("inner.flag", Type.BOOL, Type.U64),
            ("inner.n", Type.I64, Type.I64),
            ("off", Type.BOOL, Type.U64),
        ])


class StructEqualityBoolBackendTests(unittest.TestCase):
    """The direct backends accept and execute the comparison the C path does."""

    def test_the_native_compiler_accepts_the_minimal_repro(self) -> None:
        from compiler.native_x86 import compile_source
        image = compile_source(REPRO_PROGRAM)
        self.assertGreater(len(image.elf), 0)

    def test_ring3_and_kernel_native_images_compile(self) -> None:
        from compiler.native_x86 import (compile_kernel_source,
                                         compile_user_source)
        user = compile_user_source(PARITY_PROGRAM)
        self.assertGreater(len(user.code), 0)
        kernel = compile_kernel_source(kernel_program(PARITY_PROGRAM))
        self.assertIsNotNone(kernel)

    def test_generated_c_and_direct_elf_print_the_same_bytes(self) -> None:
        if not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("the generated C and the direct ELF target x86-64 Linux")
        if GCC is None:
            self.skipTest("gcc is required to build the generated C")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            generated = build_and_run_c(work, VALUES_PROGRAM, "bool-struct")
            from compiler.native_x86 import compile_source
            image = compile_source(VALUES_PROGRAM)
            binary = image.write(work / "bool-struct-native")
            direct = subprocess.run([str(binary)], capture_output=True, timeout=60)
        self.assertEqual((generated.returncode, generated.stdout),
                         (0, VALUES_STDOUT))
        self.assertEqual(generated.stderr, b"")
        self.assertEqual((direct.returncode, direct.stdout),
                         (0, VALUES_STDOUT))

    def test_the_browser_hkex_reports_the_same_values(self) -> None:
        if NODE is None:
            self.skipTest("node is required by the browser x86-64 backend")
        try:
            import unicorn  # noqa: F401
        except ImportError:  # pragma: no cover - environment dependent
            self.skipTest("unicorn is required to execute the browser bytes")
        state = browser_state(PARITY_PROGRAM, "bool-struct")
        self.assertIsNone(state["fault"])
        self.assertEqual(state["reports"], PARITY_REPORTS)
        self.assertEqual(state["texts"], PARITY_TEXTS)
        self.assertEqual(state["exit"], 0)


if __name__ == "__main__":
    unittest.main()
