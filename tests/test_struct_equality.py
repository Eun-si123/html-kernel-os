"""M2-UX26 — struct equality (``==`` / ``!=``) and a call result as a struct value.

What this proves
----------------
* ``a == b`` and ``a != b`` compare two values of **one declared struct type**,
  in ``test=`` conditions (``<if>``, ``<while>``, ``and``/``or``/``not``) and in
  a typed function body. A value struct has no field order, so ``<`` is refused
  by name rather than comparing slots left to right.
* Equality is defined on the slots a value owns: every field is stored in one
  canonical 64-bit form (unsigned zero-extended, signed sign-extended), so two
  values are equal exactly when every slot is bit-identical. Generated C emits
  one ``static inline`` helper per declared struct, taking the two values by
  value, so each operand is built once — a struct-returning call, a whole nested
  member and one checked array index each appear exactly once per comparison.
* A struct-returning call is one value of that struct type wherever the
  generated C accepts such a value, so ``sum(make(...))`` passes it straight to
  a struct parameter instead of needing a named copy first.
* The typed IR lowers the same comparison to a **conjunction of per-slot
  comparisons** (a disjunction of inequalities for ``!=``). No new IR node and
  no aggregate channel: the direct N2/N3/N4 machine code and the browser
  ``site/live/x86.mjs`` already compare integers, so they compare structs with
  no change of their own, and the same source prints the same bytes through
  generated C, the direct ELF and the browser-built HKEX.
* The same four operand shapes — a struct variable, a struct array element, a
  whole nested member and a struct-returning call — compare on every path:
  M2-UX28 gave the typed IR an aggregate value, so the direct machine code and
  the browser lowercase the very same per-slot comparison the generated C does.

What this does NOT prove
------------------------
* No QEMU boot, no CPL3 guest and no physical hardware: the browser evidence
  here is the Unicorn CPU oracle with the kernel's two-page layout.
* No struct literal, pointer, by-reference parameter or ordering comparison.
"""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler import diagnostics
from compiler.htmlk import CompileError, compile_html
from compiler.ir import (BoolOpIR, CallIR, CompareIR, FieldIR, IfIR, LetIR,
                        PrintValueIR, Type, VarIR, WhileIR, lower)
from compiler.language import struct_eq_name

ROOT = Path(__file__).resolve().parents[1]
GCC = shutil.which("gcc")
NODE = shutil.which("node")
HOST_EXECUTES_X86_64_LINUX = (sys.platform.startswith("linux")
                             and platform.machine() == "x86_64")


def first_test(entry) -> object:
    """The test expression of the first <if> or <while> in the entry block."""
    for node in entry:
        if isinstance(node, (IfIR, WhileIR)):
            return node.test
    raise AssertionError("the entry block has no branch to test")

POINT = ('<struct name="Point"><field name="x" type="i64"/>'
         '<field name="y" type="i64"/></struct>')
RECT = ('<struct name="Rect"><field name="tl" type="Point"/>'
        '<field name="br" type="Point"/></struct>')
MIX = ('<struct name="Mix"><field name="a" type="u32"/>'
       '<field name="b" type="i64"/></struct>')
FUNCTIONS = (
    '<function name="same" params="a:Point,b:Point" returns="u64">'
    '<if test="a == b"><return value="1"/></if><return value="0"/></function>'
    '<function name="make" params="x:i64,y:i64" returns="Point">'
    '<let name="p" type="Point"/><set name="p.x" value="x"/>'
    '<set name="p.y" value="y"/><return value="p"/></function>')

#: Every accepted operand shape on the generated-C path: two variables, a
#: struct-returning call compared directly and passed straight to a struct
#: parameter, one struct array element under a checked index, one whole nested
#: member, a mixed-width struct, and value semantics (equality copies nothing).
VALUES_PROGRAM = (
    '<program>' + POINT + RECT + MIX + FUNCTIONS +
    '<main>'
    '<let name="p" type="Point"/><let name="q" type="Point"/>'
    '<let name="flag" type="u64" value="0"/>'
    '<if test="p == q"><set name="flag" value="1"/></if>'
    '<print value="flag"/>'
    '<set name="p.x" value="i64(-7)"/><set name="p.y" value="i64(3)"/>'
    '<if test="p == q"><print value="10"/></if>'
    '<if test="p != q"><print value="20"/></if>'
    '<set name="q.x" value="i64(-7)"/>'
    '<if test="q == p"><print value="21"/></if>'
    '<set name="q.y" value="i64(3)"/>'
    '<if test="p == q"><print value="30"/></if>'
    '<print value="same(p, q)"/>'
    '<print value="same(p, make(i64(-7), i64(3)))"/>'
    '<if test="make(i64(-7), i64(3)) == q"><print value="40"/></if>'
    '<if test="make(i64(-7), i64(4)) != q"><print value="41"/></if>'
    '<array name="pts" type="Point" length="3"/>'
    '<let name="i" type="u64" value="2"/>'
    '<set name="pts[i]" value="q"/>'
    '<if test="pts[i] == q"><print value="50"/></if>'
    '<set name="pts[i].y" value="i64(9)"/>'
    '<if test="pts[i] == q"><print value="51"/></if>'
    '<if test="pts[i] != q"><print value="52"/></if>'
    '<let name="r" type="Rect"/>'
    '<set name="r.tl" value="q"/>'
    '<if test="r.tl == q"><print value="60"/></if>'
    '<if test="r.br == q"><print value="61"/></if>'
    '<if test="r.br != r.tl"><print value="62"/></if>'
    '<let name="m" type="Mix"/><let name="n" type="Mix"/>'
    '<set name="m.a" value="u32(4294967295)"/>'
    '<set name="n.a" value="u32(4294967295)"/>'
    '<set name="m.b" value="i64(-1)"/>'
    '<if test="m == n"><print value="70"/></if>'
    '<set name="n.b" value="i64(-1)"/>'
    '<if test="m == n"><print value="71"/></if>'
    '<let name="copy" type="Point" value="q"/>'
    '<if test="copy == q"><print value="80"/></if>'
    '<set name="copy.x" value="i64(100)"/>'
    '<if test="copy == q"><print value="81"/></if>'
    '<if test="copy != q"><print value="82"/></if>'
    '<print>struct equality ok</print>'
    '<halt/></main></program>')

EXPECTED_STDOUT = (b"1\n"        # zero values of the same type are equal
                   b"20\n"       # p != q after one field write
                   b"30\n"       # p == q after the second field write
                   b"1\n"        # same(p, q) inside a typed function
                   b"1\n"        # same(p, make(-7, 3)): a call result argument
                   b"40\n"       # make(-7, 3) == q, compared directly
                   b"41\n"       # make(-7, 4) != q
                   b"50\n"       # pts[2] == q through one checked index
                   b"52\n"       # pts[2].y changed under that index
                   b"60\n"       # r.tl == q, a whole nested member
                   b"62\n"       # r.br != r.tl
                   b"71\n"       # a u32 and an i64 field agree in canonical slots
                   b"80\n"       # <let value="q"/> copies, so copy == q
                   b"82\n"       # writing copy never changed q
                   b"struct equality ok\n")

#: Struct variables only, and no struct-returning function: this program is
#: accepted by the generated-C path, the typed IR, the direct Linux ELF and the
#: browser HKEX, so all four must print the same bytes. It also stays inside the
#: Ring3 report budget (six reports) and ends with a text report then <halt/>.
PARITY_PROGRAM = (
    '<program>' + POINT +
    '<main>'
    '<let name="p" type="Point"/><let name="q" type="Point"/>'
    '<let name="flag" type="u64" value="0"/>'
    '<if test="p == q"><set name="flag" value="1"/></if>'
    '<print value="flag"/>'
    '<set name="p.x" value="i64(-7)"/><set name="p.y" value="i64(3)"/>'
    '<if test="p == q"><set name="flag" value="0"/></if>'
    '<if test="p != q"><set name="flag" value="7"/></if>'
    '<print value="flag"/>'
    '<set name="q.x" value="i64(-7)"/><set name="q.y" value="i64(3)"/>'
    '<if test="p == q"><print value="4294967296"/></if>'
    '<print value="flag"/>'
    '<if test="p.y == q.y and p == q"><set name="flag" value="9"/></if>'
    '<let name="n" type="u64" value="0"/>'
    '<while test="p == q" max="3">'
    '<set name="n" value="n + 1"/><set name="q.x" value="i64(0)"/></while>'
    '<print value="n"/>'
    '<if test="not (p == q)"><print value="flag"/></if>'
    '<print>struct equality</print>'
    '<halt/></main></program>')

PARITY_STDOUT = (b"1\n"            # zero values are equal
                 b"7\n"            # != after one field write
                 b"4294967296\n"   # == after the second field write
                 b"7\n"            # the flag is untouched by the comparison
                 b"1\n"            # the while body ran once
                 b"9\n"            # "p.y == q.y and p == q" set the flag
                 b"struct equality\n")

PARITY_REPORTS = [(1, False), (7, False), (4294967296, False), (7, False),
                  (1, False), (9, False)]
PARITY_TEXTS = [b"struct equality\n"]


def kernel_program(source: str) -> str:
    return (source.replace("<program>", '<kernel arch="x86_64">', 1)
            .replace("</program>", "</kernel>")
            .replace("<main>", "<onboot>").replace("</main>", "</onboot>"))


def c_source(source: str, target: str = "linux") -> str:
    if target == "kernel":
        source = kernel_program(source)
    return compile_html(source, target=target)


def build_and_run_c(work: Path, source: str, name: str) -> subprocess.CompletedProcess:
    path = work / f"{name}.c"
    path.write_text(c_source(source), encoding="utf-8")
    binary = work / name
    built = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(path), "-o", str(binary)],
        capture_output=True, text=True, timeout=180)
    if built.returncode != 0:
        raise AssertionError((built.stdout[-800:], built.stderr[-800:]))
    return subprocess.run([str(binary)], capture_output=True, timeout=60)


def compiled_object(work: Path, source: str, target: str) -> subprocess.CompletedProcess:
    path = work / f"{target}.c"
    path.write_text(c_source(source, target), encoding="utf-8")
    return subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         "-ffreestanding", "-fno-stack-protector", "-mno-red-zone",
         "-c", str(path), "-o", str(work / f"{target}.o")],
        capture_output=True, text=True, timeout=180)


def browser_state(program: str, name: str) -> dict:
    """Build one user program with the shipped browser backend and execute it.

    Unicorn allocates one translator buffer per process, so the collector runs
    between images exactly as ``scripts/test_browser_hkex_cpu.py`` does.
    """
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


class StructEqualityCEmissionTests(unittest.TestCase):
    """The generated C compares the slot table, once per operand."""

    def test_the_helper_compares_one_slot_per_integer_field(self) -> None:
        generated = c_source(VALUES_PROGRAM)
        self.assertIn("/* M2-UX26: equality of one Point value, slot by slot. */",
                      generated)
        self.assertIn("static inline int htmlk_struct_eq_Point("
                      "struct htmlk_struct_Point left, "
                      "struct htmlk_struct_Point right) {", generated)
        self.assertIn("  return (left.htmlk_f_x == right.htmlk_f_x)\n"
                      "         && (left.htmlk_f_y == right.htmlk_f_y);", generated)
        # A nested struct is compared through its flattened slot names, in
        # declaration order: tl.x, tl.y, br.x, br.y.
        self.assertIn("  return (left.htmlk_f_tl__x == right.htmlk_f_tl__x)\n"
                      "         && (left.htmlk_f_tl__y == right.htmlk_f_tl__y)\n"
                      "         && (left.htmlk_f_br__x == right.htmlk_f_br__x)\n"
                      "         && (left.htmlk_f_br__y == right.htmlk_f_br__y);",
                      generated)
        self.assertEqual(struct_eq_name("Rect"), "htmlk_struct_eq_Rect")

    def test_equality_and_inequality_emit_one_helper_call(self) -> None:
        generated = c_source(VALUES_PROGRAM)
        self.assertIn("if (htmlk_struct_eq_Point(htmlk_v_p, htmlk_v_q)) {", generated)
        self.assertIn("if ((!htmlk_struct_eq_Point(htmlk_v_p, htmlk_v_q))) {",
                      generated)

    def test_a_call_result_and_a_nested_member_are_each_built_once(self) -> None:
        """One comparison, one evaluation of each operand: no repeated call."""
        generated = c_source(VALUES_PROGRAM)
        called = next(line for line in generated.splitlines()
                      if "htmlk_struct_eq_Point(htmlk_fn_make(" in line)
        # The compared operand is one call; the other argument is a variable.
        self.assertEqual(called.count("htmlk_fn_make("), 1, called)
        self.assertEqual(called.count("htmlk_struct_eq_Point("), 1, called)
        nested = next(line for line in generated.splitlines()
                      if "htmlk_struct_eq_Point(htmlk_gather_Rect_tl(" in line)
        self.assertEqual(nested.count("htmlk_gather_Rect_tl("), 1, nested)

    def test_one_checked_index_per_array_element_operand(self) -> None:
        generated = c_source(VALUES_PROGRAM)
        line = next(line for line in generated.splitlines()
                    if "htmlk_struct_eq_Point(htmlk_v_pts[" in line)
        self.assertEqual(line.count("htmlk_checked_index"), 1, line)
        self.assertEqual(line.count("htmlk_struct_eq_Point("), 1, line)

    def test_all_three_c_targets_emit_the_same_helper(self) -> None:
        small = ('<program>' + POINT + '<main><let name="p" type="Point"/>'
                 '<let name="q" type="Point"/>'
                 '<if test="p == q"><print value="1"/></if>'
                 '<print>same</print>'
                 '<halt/></main></program>')
        for target in ("linux", "kernel"):
            with self.subTest(target=target):
                generated = c_source(small, target)
                self.assertIn("static inline int htmlk_struct_eq_Point(", generated)
                self.assertIn("htmlk_struct_eq_Point(htmlk_v_p, htmlk_v_q)",
                              generated)
        ring3 = compile_html(small, target="user")
        self.assertIn("static inline int htmlk_struct_eq_Point(", ring3)
        self.assertIn("htmlk_struct_eq_Point(htmlk_v_p, htmlk_v_q)", ring3)

    def test_a_struct_nobody_compares_still_compiles(self) -> None:
        """The helper is ``static inline``, so an unused one cannot break -Werror."""
        if GCC is None:
            self.skipTest("gcc is required to compile the generated C")
        source = ('<program>' + POINT + '<main><let name="p" type="Point"/>'
                  '<set name="p.x" value="i64(4)"/><print value="p.x"/>'
                  '<halt/></main></program>')
        with tempfile.TemporaryDirectory() as directory:
            done = compiled_object(Path(directory), source, "linux")
        self.assertEqual(done.returncode, 0, done.stderr[-800:])

    def test_the_kernel_and_ring3_c_compile_as_freestanding_objects(self) -> None:
        if GCC is None:
            self.skipTest("gcc is required to compile the generated C")
        with tempfile.TemporaryDirectory() as directory:
            for target in ("kernel", "user"):
                with self.subTest(target=target):
                    done = compiled_object(Path(directory), PARITY_PROGRAM, target)
                    self.assertEqual(done.returncode, 0, done.stderr[-800:])


class StructEqualityExecutionTests(unittest.TestCase):
    """Every emitter that runs here prints the same recorded bytes."""

    def test_the_generated_c_prints_the_recorded_bytes(self) -> None:
        if GCC is None:
            self.skipTest("gcc is required to build the generated C")
        if not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("the generated C targets x86-64 Linux")
        with tempfile.TemporaryDirectory() as directory:
            done = build_and_run_c(Path(directory), VALUES_PROGRAM, "equality")
        self.assertEqual((done.returncode, done.stdout), (0, EXPECTED_STDOUT))
        self.assertEqual(done.stderr, b"")

    def test_the_generated_c_and_the_direct_elf_print_the_same_bytes(self) -> None:
        if not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("the generated C and the direct ELF target x86-64 Linux")
        if GCC is None:
            self.skipTest("gcc is required to build the generated C")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            generated = build_and_run_c(work, PARITY_PROGRAM, "parity")
            from compiler.native_x86 import compile_source
            image = compile_source(PARITY_PROGRAM)
            binary = image.write(work / "parity-native")
            direct = subprocess.run([str(binary)], capture_output=True, timeout=60)
        self.assertEqual((generated.returncode, generated.stdout),
                         (0, PARITY_STDOUT))
        self.assertEqual((direct.returncode, direct.stdout), (0, PARITY_STDOUT))

    def test_the_browser_hkex_reports_the_same_values(self) -> None:
        if NODE is None:
            self.skipTest("node is required by the browser x86-64 backend")
        try:
            import unicorn  # noqa: F401
        except ImportError:  # pragma: no cover - environment dependent
            self.skipTest("unicorn is required to execute the browser bytes")
        state = browser_state(PARITY_PROGRAM, "parity")
        self.assertIsNone(state["fault"])
        self.assertEqual(state["reports"], PARITY_REPORTS)
        self.assertEqual(state["texts"], PARITY_TEXTS)
        self.assertEqual(state["exit"], 0)

    def test_an_eight_slot_struct_compares_on_the_browser_backend(self) -> None:
        """The documented maximum: eight slots means eight slot comparisons.

        The browser IR bounds a boolean operation to eight operands, so this is
        exactly the boundary where a wider struct would have to be refused.
        """
        if NODE is None:
            self.skipTest("node is required by the browser x86-64 backend")
        try:
            import unicorn  # noqa: F401
        except ImportError:  # pragma: no cover - environment dependent
            self.skipTest("unicorn is required to execute the browser bytes")
        fields = "".join(f'<field name="f{index}" type="i64"/>' for index in range(8))
        program = (f'<program><struct name="Eight">{fields}</struct><main>'
                   '<let name="a" type="Eight"/><let name="b" type="Eight"/>'
                   '<let name="flag" type="u64" value="0"/>'
                   '<if test="a == b"><set name="flag" value="1"/></if>'
                   '<print value="flag"/>'
                   '<set name="b.f7" value="i64(-1)"/>'
                   '<if test="a != b"><set name="flag" value="2"/></if>'
                   '<print value="flag"/>'
                   '<print>eight</print><halt/></main></program>')
        lowered = lower(program, target="user")
        test = first_test(lowered.entry)
        self.assertIsInstance(test, BoolOpIR)
        self.assertEqual(len(test.operands), 8)
        state = browser_state(program, "eight")
        self.assertIsNone(state["fault"])
        self.assertEqual(state["reports"], [(1, False), (2, False)])
        self.assertEqual(state["texts"], [b"eight\n"])


class StructEqualityIRTests(unittest.TestCase):
    """The typed IR compares slots; it never invents an aggregate channel."""

    def lowered_test(self, body: str, structs: str = POINT):
        source = ('<program>' + structs + '<main><let name="a" type="Point"/>'
                  '<let name="b" type="Point"/>' + body + '<halt/></main></program>')
        return first_test(lower(source, target="linux").entry)

    def test_equality_lowers_to_one_slot_conjunction(self) -> None:
        test = self.lowered_test('<if test="a == b"><print value="1"/></if>')
        self.assertIsInstance(test, BoolOpIR)
        self.assertEqual(test.type, Type.BOOL)
        self.assertEqual([operand.type for operand in test.operands],
                         [Type.BOOL, Type.BOOL])
        slots = [(operand.left.field, operand.left.index, operand.operand_type)
                 for operand in test.operands]
        self.assertEqual(slots, [("x", 0, Type.I64), ("y", 1, Type.I64)])
        for operand in test.operands:
            self.assertIsInstance(operand, CompareIR)
            self.assertEqual(operand.op.value, "==")
            self.assertIsInstance(operand.left, FieldIR)
            self.assertIsInstance(operand.right, FieldIR)
            self.assertEqual(operand.left.binding.name, "a")
            self.assertEqual(operand.right.binding.name, "b")

    def test_inequality_lowers_to_one_slot_disjunction(self) -> None:
        test = self.lowered_test('<if test="a != b"><print value="1"/></if>')
        self.assertIsInstance(test, BoolOpIR)
        self.assertEqual(test.op.value, "or")
        self.assertEqual([operand.op.value for operand in test.operands],
                         ["!=", "!="])

    def test_a_one_slot_struct_is_one_comparison(self) -> None:
        single = '<struct name="One"><field name="v" type="i64"/></struct>'
        source = ('<program>' + single + '<main><let name="a" type="One"/>'
                  '<let name="b" type="One"/>'
                  '<if test="a == b"><print value="1"/></if>'
                  '<halt/></main></program>')
        test = first_test(lower(source, target="linux").entry)
        self.assertIsInstance(test, CompareIR)
        self.assertEqual(test.left.field, "v")

    def test_the_lowering_uses_no_new_node_kind(self) -> None:
        """No StructEqualIR exists: the same nodes every backend already lowers."""
        source = ('<program>' + POINT + '<main><let name="a" type="Point"/>'
                  '<let name="b" type="Point"/>'
                  '<if test="a == b"><print value="1"/></if>'
                  '<while test="a != b" max="2">'
                  '<set name="a.x" value="i64(1)"/></while>'
                  '<halt/></main></program>')
        entry = lower(source, target="linux").entry
        tests = [node.test for node in entry
                 if isinstance(node, (IfIR, WhileIR))]
        self.assertEqual(len(tests), 2)
        seen = set()

        def walk(expr) -> None:
            seen.add(type(expr).__name__)
            for child in expr.children():
                walk(child)
        for test in tests:
            walk(test)
        self.assertEqual(seen, {"FieldIR", "CompareIR", "BoolOpIR"})

    def test_a_struct_argument_from_a_call_is_one_value_everywhere(self) -> None:
        body = '<print value="same(a, make(i64(1), i64(2)))"/>'
        source = ('<program>' + POINT + FUNCTIONS +
                  '<main><let name="a" type="Point"/>' + body +
                  '<halt/></main></program>')
        # The generated C accepts it: a call that returns Point is a Point value.
        generated = compile_html(source, target="linux")
        self.assertIn("htmlk_fn_same(htmlk_v_a, htmlk_fn_make(", generated)
        # M2-UX28: the typed IR binds the call's result to one hidden local and
        # passes that value, so the call still runs exactly once.
        typed = lower(source, target="linux")
        hidden = [node for node in typed.entry
                  if isinstance(node, LetIR) and isinstance(node.value, CallIR)
                  and node.value.struct_type is not None]
        self.assertEqual(len(hidden), 1, hidden)
        self.assertEqual(hidden[0].value.name, "make")
        call = [node for node in typed.entry
                if isinstance(node, PrintValueIR)][0].value
        self.assertIsInstance(call, CallIR)
        self.assertEqual(call.args[1].type.name, "Point")
        self.assertIsInstance(call.args[1], VarIR)


class StructEqualityRefusalTests(unittest.TestCase):
    """Every misuse is one positioned diagnostic both front halves agree on."""

    DECLARATIONS = POINT + RECT + MIX + FUNCTIONS

    INVALID = [
        ("a struct order comparison",
         '<let name="a" type="Point"/><let name="b" type="Point"/>'
         '<if test="a &lt; b"><print value="1"/></if>',
         r"struct Point values are compared with == and != only: a value struct "
         r"has no field order, so < is undefined; compare one field \(p\.x\) "
         r"instead"),
        ("a struct compared with a number",
         '<let name="a" type="Point"/><if test="a == 1"><print value="1"/></if>',
         r"cannot compare struct Point with a number: struct equality compares "
         r"two values of one declared struct type"),
        ("two different struct types",
         '<let name="a" type="Point"/><let name="m" type="Mix"/>'
         '<if test="a == m"><print value="1"/></if>',
         r"cannot compare struct Point with struct Mix"),
        ("one field compared with a whole struct",
         '<let name="a" type="Point"/><if test="a.x == a"><print value="1"/></if>',
         r"cannot compare i64 with struct Point"),
    ]

    def test_each_misuse_is_one_positioned_diagnostic(self) -> None:
        for label, body, fragment in self.INVALID:
            with self.subTest(label=label):
                source = ('<program>' + self.DECLARATIONS + '<main>' + body +
                          '<halt/></main></program>')
                with self.assertRaises(CompileError) as caught_c:
                    compile_html(source, target="linux")
                with self.assertRaises(CompileError) as caught_ir:
                    lower(source, target="linux")
                message = str(caught_c.exception)
                self.assertRegex(message, r"^line \d+, column \d+: ")
                self.assertRegex(message, fragment)
                self.assertEqual(message, str(caught_ir.exception))

    def test_every_whole_value_operand_lowers_slot_by_slot(self) -> None:
        """M2-UX28: the IR compares exactly the shapes the generated C does."""
        bodies = {
            "a struct array element":
                '<array name="pts" type="Point" length="2"/>'
                '<let name="b" type="Point"/>'
                '<if test="pts[0] == b"><print value="1"/></if>',
            "a struct-returning call":
                '<let name="b" type="Point"/>'
                '<if test="make(i64(1), i64(2)) == b"><print value="1"/></if>',
            "a whole nested member":
                '<let name="r" type="Rect"/><let name="b" type="Point"/>'
                '<if test="r.tl == b"><print value="1"/></if>',
        }
        for label, body in bodies.items():
            with self.subTest(label=label):
                source = ('<program>' + self.DECLARATIONS + '<main>' + body +
                          '<halt/></main></program>')
                compile_html(source, target="linux")
                typed = lower(source, target="linux")
                tests = [node for node in typed.entry if isinstance(node, IfIR)]
                self.assertEqual(len(tests), 1)
                # Point has two fields, so the comparison is two slot
                # comparisons joined by one boolean operator.
                self.assertIsInstance(tests[0].test, BoolOpIR)
                self.assertEqual(len(tests[0].test.operands), 2)
                for operand in tests[0].test.operands:
                    self.assertIsInstance(operand, CompareIR)
                    self.assertIn(type(operand.left).__name__,
                                  ("FieldIR", "ArrayFieldIR"))

    def test_the_native_cli_accepts_the_same_element_comparison(self) -> None:
        source = ('<program>' + POINT + '<main>'
                  '<array name="pts" type="Point" length="2"/>'
                  '<let name="b" type="Point"/>'
                  '<if test="pts[0] == b"><print value="1"/></if>'
                  '<print>ok</print><halt/></main></program>')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "element.html"
            path.write_text(source, encoding="utf-8")
            checked = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "htmlk.py"),
                 "check", "--native", str(path), "--json"],
                cwd=ROOT, capture_output=True, text=True, timeout=120)
        report = __import__("json").loads(checked.stdout)
        self.assertTrue(report["ok"], report["diagnostics"])
        self.assertEqual(report["codegen"], "native")


class StructEqualityGrammarTests(unittest.TestCase):
    """The published agent sheet states the new comparison, not the old limit."""

    def test_the_struct_note_names_equality(self) -> None:
        notes = [note for note in diagnostics.describe()["notes"]
                 if note.startswith("A value struct is declared once")]
        self.assertEqual(len(notes), 1, notes)
        note = notes[0]
        self.assertIn("== and != compare two values of one declared struct type",
                      note)
        self.assertNotIn("no struct literal, pointer or comparison", note)

    def test_the_equality_note_states_the_slot_rule(self) -> None:
        notes = [note for note in diagnostics.describe()["notes"]
                 if note.startswith("Struct equality compares")]
        self.assertEqual(len(notes), 1, notes)
        note = notes[0]
        self.assertIn("every slot", note)
        self.assertIn("one per-slot comparison per field", note)
        self.assertNotIn("HK213_STRUCT_VALUE", note)


if __name__ == "__main__":
    unittest.main()
