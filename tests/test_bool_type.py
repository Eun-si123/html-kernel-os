"""M2-UX27 — a real ``bool`` type across every backend.

What this proves
----------------
* ``bool`` is a declared value type beside the four integers: ``<let
  type="bool">``, ``<set>``, ``<if test>``/``<while test>``, function
  ``params="ok:bool"`` and ``returns="bool"``, and a ``<field type="bool">``
  read as ``p.ok`` or written as ``<set name="p.ok">``.
* The two literals are ``true`` and ``false``, and a comparison/logical result
  is one bool value, so ``<let name="flag" type="bool" value="a == b"/>`` stores
  it and ``test="flag"`` reads it back.
* One canonical representation: a bool is one 8-byte slot holding 1 (true) or 0
  (false) — the same slot a struct field already uses — so generated C, the
  typed IR, the direct x86-64 ELF and the browser HKEX print the same bytes
  from the same source with no per-backend exception.
* A bool is a condition, not a number. ``<print value="flag">``, arithmetic,
  bitwise operators, ordering (``<``) and ``u64(...)`` conversions are refused
  by name with ``HK202_TYPE`` and a repair hint, and storing a comparison in a
  declared ``u64`` keeps its own ``HK202_TYPE`` whose hint now names
  ``type="bool"`` before the 0/1 recipe.

What this does NOT prove
------------------------
* No QEMU boot and no CPL3 guest: the browser evidence is the Unicorn CPU
  oracle with the kernel's two-page layout, as ``tests/test_struct_equality.py``
  uses it.
* No bool array (refused by name), no ``bool`` in arithmetic, no printing of a
  bool: each is a refusal this file pins, not a hidden conversion.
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
from compiler.diagnostics import check
from compiler.htmlk import CompileError, compile_html
from compiler.ir import (CompareIR, IfIR, LetIR, LiteralIR, SetIR, Type, VarIR,
                         WhileIR, lower)
from compiler.language import MAX_SOURCE_BYTES, parse
from scripts.build_public_browser_compiler import (COMPILER_FILES, MAX_COMPILER_FILE,
                                                   build as build_bundle)

ROOT = Path(__file__).resolve().parents[1]
GCC = shutil.which("gcc")
NODE = shutil.which("node")
HOST_EXECUTES_X86_64_LINUX = (sys.platform.startswith("linux")
                              and platform.machine() == "x86_64")

FLAGS = ('<struct name="Flags"><field name="on" type="bool"/>'
         '<field name="n" type="i64"/></struct>')

#: One program that exercises every bool surface the browser and the direct ELF
#: can carry: a literal, a struct field, a parameter, a return value, a loop
#: guard and and/not forms. It stays inside the Ring3 report budget (five
#: numeric reports) and ends with a text report then <halt/>.
PARITY_PROGRAM = (
    '<program>' + FLAGS +
    '<function name="big" params="v:u64" returns="bool">'
    '<return value="v &gt; 10"/></function>'
    '<main>'
    '<let name="f" type="Flags"/>'
    '<set name="f.on" value="true"/>'
    '<let name="count" value="0"/>'
    '<if test="f.on"><set name="count" value="1"/></if>'
    '<let name="is_big" type="bool" value="big(11)"/>'
    '<if test="big(11) != is_big"><set name="count" value="7"/></if>'
    '<if test="big(9) == is_big"><set name="count" value="7"/></if>'
    '<if test="true"><print value="count"/></if>'
    '<let name="i" value="0"/>'
    '<while test="not big(i)" max="12"><set name="i" value="i + 1"/></while>'
    '<print value="i"/>'
    '<set name="f.on" value="false"/>'
    '<if test="f.on"><set name="count" value="5"/></if>'
    '<if test="f.on == false"><print value="6"/></if>'
    '<let name="a" type="bool" value="1 == 1"/>'
    '<let name="b" type="bool" value="a"/>'
    '<if test="a != b"><set name="count" value="3"/></if>'
    '<if test="a == true"><print value="9"/></if>'
    '<if test="is_big and not f.on"><print value="8"/></if>'
    '<print>bool parity</print>'
    '<halt/></main></program>')

PARITY_STDOUT = (b"1\n"            # <set> from true, read back in test=
                 b"11\n"           # the while guard stops when big(i) turns true
                 b"6\n"            # a swapped field compares equal to false
                 b"9\n"            # a copied flag compares equal to true
                 b"8\n"            # a returned bool combines with a negated field
                 b"bool parity\n")

#: The generated-C-only surfaces: a whole nested member copy, a struct array
#: element field and a bool inside a scoped function body.
VALUES_PROGRAM = (
    '<program>' + FLAGS +
    '<function name="mark" params="v:u64" returns="bool">'
    '<let name="hit" type="bool" value="v &gt; 3"/>'
    '<if test="hit"><return value="true"/></if>'
    '<return value="false"/></function>'
    '<main>'
    '<let name="p" type="Flags"/>'
    '<set name="p.on" value="true"/>'
    '<set name="p.n" value="i64(-2)"/>'
    '<if test="mark(4) and p.on"><print value="1"/></if>'
    '<if test="mark(2)"><print value="2"/></if>'
    '<let name="q" type="Flags" value="p"/>'
    '<if test="q.on == p.on"><print value="3"/></if>'
    '<print>bool values</print>'
    '<halt/></main></program>')

VALUES_STDOUT = (b"1\n"           # a scoped function returns true for 4
                 b"3\n"           # a whole-struct copy keeps the bool field
                 b"bool values\n")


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


def diagnose(source: str) -> dict:
    report = check(source, target="linux", file="bool.html")
    if report["ok"]:
        raise AssertionError("source was accepted: " + source)
    return report["diagnostics"][0]


def program(body: str) -> str:
    """One Linux program: direct statements in an implicit entrypoint."""
    return '<program>\n' + body + '\n</program>'


class BoolCEmissionTests(unittest.TestCase):
    """Generated C spells a bool as one canonical 0/1 slot, never a C _Bool."""

    def test_a_literal_and_a_comparison_initialise_the_same_slot(self) -> None:
        generated = c_source(program(
            '<let name="n" value="3"/>'
            '<let name="yes" type="bool" value="true"/>'
            '<let name="hit" type="bool" value="n &gt; 2"/>'
            '<if test="hit and yes"><print value="1"/></if>'
            '<halt/>'))
        self.assertIn("uint64_t htmlk_v_yes = UINT64_C(1);", generated)
        self.assertIn("uint64_t htmlk_v_hit = (htmlk_v_n > UINT64_C(2));", generated)
        self.assertIn("if ((htmlk_v_hit && htmlk_v_yes)) {", generated)

    def test_the_false_literal_is_zero_and_negation_is_one_test(self) -> None:
        generated = c_source(program(
            '<let name="off" type="bool" value="false"/>'
            '<if test="not off"><print value="1"/></if>'
            '<set name="off" value="true"/>'
            '<halt/>'))
        self.assertIn("uint64_t htmlk_v_off = UINT64_C(0);", generated)
        self.assertIn("if ((!htmlk_v_off)) {", generated)
        self.assertIn("htmlk_v_off = UINT64_C(1);", generated)

    def test_a_function_takes_and_returns_the_same_slot_width(self) -> None:
        generated = c_source(
            '<program>' + FLAGS +
            '<function name="both" params="a:bool,b:bool" returns="bool">'
            '<return value="a and b"/></function>'
            '<main><let name="x" type="bool" value="true"/>'
            '<if test="both(x, true)"><print value="1"/></if><halt/></main></program>')
        self.assertIn("uint64_t htmlk_fn_both(uint64_t htmlk_v_a, uint64_t htmlk_v_b);",
                      generated)
        self.assertIn("  return (htmlk_v_a && htmlk_v_b);", generated)
        self.assertIn("htmlk_fn_both(htmlk_v_x, UINT64_C(1))", generated)

    def test_a_struct_field_keeps_its_one_slot_and_a_u64_shift_spelling(self) -> None:
        generated = c_source(program(
            FLAGS + '<main>\n<let name="f" type="Flags"/>'
            '<set name="f.on" value="true"/>'
            '<if test="f.on"><set name="f.n" value="i64(7)"/></if>'
            '<if test="f.n == i64(7) and f.on"><print value="1"/></if>'
            '<halt/>\n</main>'))
        self.assertIn("htmlk_f_on;", generated)
        self.assertIn("htmlk_v_f.htmlk_f_on = (uint64_t)(UINT64_C(1));", generated)
        self.assertIn("if ((htmlk_v_f.htmlk_f_on)) {", generated)


class BoolCSemanticsTests(unittest.TestCase):
    """The generated C compiles under -Werror and prints the expected bytes."""

    def test_generated_c_runs_on_the_host(self) -> None:
        if GCC is None or not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("a host C toolchain that runs x86-64 Linux is required")
        with tempfile.TemporaryDirectory(prefix="htmlk-bool-") as directory:
            values = build_and_run_c(Path(directory), VALUES_PROGRAM, "values")
            parity = build_and_run_c(Path(directory), PARITY_PROGRAM, "parity")
        self.assertEqual((values.returncode, values.stdout), (0, VALUES_STDOUT))
        self.assertEqual((parity.returncode, parity.stdout), (0, PARITY_STDOUT))

    def test_kernel_and_ring3_objects_compile_freestanding(self) -> None:
        if GCC is None:
            self.skipTest("gcc is required for the freestanding objects")
        with tempfile.TemporaryDirectory(prefix="htmlk-bool-") as directory:
            work = Path(directory)
            kernel = compiled_object(work, PARITY_PROGRAM, "kernel")
            user = compiled_object(work, PARITY_PROGRAM, "user")
        self.assertEqual(kernel.returncode, 0, kernel.stderr[-800:])
        self.assertEqual(user.returncode, 0, user.stderr[-800:])


class BoolTypedIrTests(unittest.TestCase):
    """The typed IR carries bool as its own declared type, not as u64."""

    def test_a_bool_binding_and_its_literals_keep_the_bool_type(self) -> None:
        entry = lower(program('<let name="yes" type="bool" value="true"/>'
                              '<let name="hit" type="bool" value="3 &gt; 2"/>'
                              '<print value="1"/><halt/>'),
                      target="linux").entry
        self.assertIsInstance(entry[0], LetIR)
        self.assertIs(entry[0].binding.type, Type.BOOL)
        self.assertIsInstance(entry[0].value, LiteralIR)
        self.assertIs(entry[0].value.type, Type.BOOL)
        self.assertEqual(entry[0].value.value, 1)
        self.assertIs(entry[1].binding.type, Type.BOOL)
        self.assertIsInstance(entry[1].value, CompareIR)
        self.assertIs(entry[1].value.type, Type.BOOL)

    def test_a_stored_flag_is_a_condition_in_test_and_set(self) -> None:
        entry = lower(program(
            '<let name="f" type="bool" value="false"/>'
            '<if test="f"><print value="1"/></if>'
            '<set name="f" value="true"/><print value="2"/><halt/>'),
            target="linux").entry
        self.assertIsInstance(entry[1], IfIR)
        self.assertIsInstance(entry[1].test, VarIR)
        self.assertIs(entry[1].test.type, Type.BOOL)
        self.assertIsInstance(entry[2], SetIR)
        self.assertIs(entry[2].value.type, Type.BOOL)

    def test_two_flags_compare_as_canonical_0_1_slots(self) -> None:
        entry = lower(program(
            '<let name="a" type="bool" value="true"/>'
            '<let name="b" type="bool" value="false"/>'
            '<if test="a != b"><print value="1"/></if><halt/>'), target="linux").entry
        test = entry[2].test
        self.assertIsInstance(test, CompareIR)
        self.assertIs(test.operand_type, Type.U64)
        self.assertIs(test.left.type, Type.BOOL)
        self.assertIs(test.right.type, Type.BOOL)

    def test_a_bool_parameter_and_return_type_are_declared(self) -> None:
        ir = lower('<program>' + FLAGS +
                   '<function name="same" params="a:bool" returns="bool">'
                   '<return value="a"/></function>'
                   '<main><print value="1"/><halt/></main></program>', target="linux")
        function = ir.function("same")
        self.assertIs(function.return_type, Type.BOOL)
        self.assertIs(function.params[0].type, Type.BOOL)
        # A struct field of type bool is one bool slot in the declared table.
        fields = dict(ir.structs[0].fields)
        self.assertIs(fields["on"], Type.BOOL)

    def test_a_while_guard_can_be_a_stored_flag(self) -> None:
        entry = lower(program(
            '<let name="go" type="bool" value="true"/>'
            '<while test="go" max="2"><set name="go" value="false"/></while>'
            '<print value="1"/><halt/>'), target="linux").entry
        self.assertIsInstance(entry[1], WhileIR)
        self.assertIs(entry[1].test.type, Type.BOOL)


class BoolNativeTests(unittest.TestCase):
    """The direct x86-64 backend lowers bool with no code-generation change."""

    def test_the_direct_elf_prints_the_generated_c_bytes(self) -> None:
        if not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("the direct x86-64 backend runs on x86-64 Linux only")
        from compiler.native_x86 import compile_source
        with tempfile.TemporaryDirectory(prefix="htmlk-bool-") as directory:
            binary = compile_source(PARITY_PROGRAM).write(Path(directory) / "parity")
            direct = subprocess.run([str(binary)], capture_output=True, timeout=60)
        self.assertEqual((direct.returncode, direct.stdout), (0, PARITY_STDOUT))


class BoolBrowserTests(unittest.TestCase):
    """The shipped browser backend carries a bool binding as its own kind."""

    def test_the_browser_hkex_reports_the_same_values(self) -> None:
        if NODE is None:
            self.skipTest("node is required by the browser x86-64 backend")
        try:
            import unicorn  # noqa: F401
        except ImportError:
            self.skipTest("unicorn is required to execute the browser bytes")
        from scripts.build_browser_hkex import build
        from scripts.test_browser_hkex_cpu import run
        import gc
        with tempfile.TemporaryDirectory(prefix="htmlk-bool-") as directory:
            source = Path(directory) / "parity.html"
            source.write_text(PARITY_PROGRAM, encoding="utf-8")
            image = build(source, Path(directory) / "parity.hke", node=NODE)
        state = run(image)
        gc.collect()
        reports = [value for value, _signed in state["reports"]]
        printed = "".join(report.decode() for report in state["texts"])
        self.assertEqual(state["exit"], 0)
        self.assertIsNone(state["fault"])
        self.assertEqual((reports, state["texts"]), ([1, 11, 6, 9, 8], [b"bool parity\n"]))
        self.assertEqual("".join(str(value) + "\n" for value in reports) + printed,
                         PARITY_STDOUT.decode())

    def test_the_browser_schema_publishes_bool_as_its_own_kind(self) -> None:
        from scripts.ir_export import export_source
        document = export_source(program(
            '<let name="f" type="bool" value="true"/>'
            '<if test="f"><print value="1"/></if>'
            '<print>schema</print><halt/>'))
        binding = document["entry"][0]["binding"]
        self.assertEqual(binding["type"], {"kind": "bool"})
        self.assertEqual(document["entry"][0]["value"]["type"], "bool")


class BoolRefusalTests(unittest.TestCase):
    """A bool is a condition, not a number: every numeric use is named."""

    def test_printing_a_flag_names_the_branch_alternative(self) -> None:
        diagnostic = diagnose(program('<let name="f" type="bool" value="true"/>'
                                      '<print value="f"/><halt/>'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("got bool: a stored bool is a condition", diagnostic["message"])
        self.assertIn('<if test="flag"><print value="1"/></if>', diagnostic["hint"])

    def test_arithmetic_on_a_flag_is_refused(self) -> None:
        diagnostic = diagnose(program('<let name="f" type="bool" value="true"/>'
                                      '<print value="0 + f"/><halt/>'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("operands must be integers, not boolean", diagnostic["message"])
        self.assertIn("a flag has no numeric value", diagnostic["hint"])

    def test_comparing_a_flag_with_a_number_names_the_branch_form(self) -> None:
        diagnostic = diagnose(program('<let name="f" type="bool" value="true"/>'
                                      '<if test="f == 1"><print>x</print></if>'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("comparison operands must be integers, not boolean",
                      diagnostic["message"])
        self.assertIn('A bool is compared only with another bool', diagnostic["hint"])
        self.assertIn('<if test="flag">...<else>...</else></if>', diagnostic["hint"])
        self.assertNotIn("Arithmetic and bitwise operators", diagnostic["hint"])

    def test_a_bool_switch_subject_names_the_exhaustive_if_else_form(self) -> None:
        diagnostic = diagnose(program(
            '<let name="f" type="bool" value="true"/>'
            '<switch expr="f">'
            '<case value="1"><print>x</print></case>'
            '<case value="0"><print>y</print></case>'
            '</switch>'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("comparison operands must be integers, not boolean",
                      diagnostic["message"])
        self.assertIn('<switch> matches its subject against integer', diagnostic["hint"])
        self.assertIn('<if test="flag">...<else>...</else></if>', diagnostic["hint"])
        self.assertIn("both values are covered", diagnostic["hint"])

    def test_a_bool_case_value_names_the_exhaustive_if_else_form(self) -> None:
        diagnostic = diagnose(program(
            '<let name="f" type="bool" value="true"/>'
            '<switch expr="f"><case value="true"><print>x</print></case></switch>'))
        self.assertEqual(diagnostic["code"], "HK110_SWITCH")
        self.assertIn("<case> value 'true' must be an integer literal",
                      diagnostic["message"])
        self.assertIn("true and false are bool literals, not case values",
                      diagnostic["hint"])
        self.assertIn('<if test="flag">...<else>...</else></if>', diagnostic["hint"])

    def test_a_padded_bool_case_value_keeps_the_exhaustive_if_else_repair(self) -> None:
        for padded in (" true ", " false "):
            with self.subTest(value=padded):
                diagnostic = diagnose(program(
                    '<let name="f" type="bool" value="true"/>'
                    f'<switch expr="f"><case value="{padded}">'
                    '<print>x</print></case></switch>'))
                self.assertEqual(diagnostic["code"], "HK110_SWITCH")
                self.assertIn(f"<case> value '{padded}' must be an integer literal",
                              diagnostic["message"])
                self.assertIn("true and false are bool literals, not case values",
                              diagnostic["hint"])
                self.assertIn('<if test="flag">...<else>...</else></if>', diagnostic["hint"])

    def test_an_escaped_whitespace_bool_case_value_keeps_the_exhaustive_if_else_repair(self) -> None:
        for padded in ("\ttrue ", "true\n", " \tfalse\n"):
            with self.subTest(value=repr(padded)):
                diagnostic = diagnose(program(
                    '<let name="f" type="bool" value="true"/>'
                    f'<switch expr="f"><case value="{padded}">'
                    '<print>x</print></case></switch>'))
                self.assertEqual(diagnostic["code"], "HK110_SWITCH")
                self.assertIn("true and false are bool literals, not case values",
                              diagnostic["hint"])
                self.assertIn('<if test="flag">...<else>...</else></if>', diagnostic["hint"])

    def test_a_unicode_whitespace_padded_bool_case_value_keeps_the_exhaustive_if_else_repair(self) -> None:
        for padded in ("\xa0true ", "\u2003false", "\x1cfalse "):
            with self.subTest(value=repr(padded)):
                diagnostic = diagnose(program(
                    '<let name="f" type="bool" value="true"/>'
                    f'<switch expr="f"><case value="{padded}">'
                    '<print>x</print></case></switch>'))
                self.assertEqual(diagnostic["code"], "HK110_SWITCH")
                self.assertIn(f"<case> value {padded!r} must be an integer literal",
                              diagnostic["message"])
                self.assertIn("true and false are bool literals, not case values",
                              diagnostic["hint"])
                self.assertIn('<if test="flag">...<else>...</else></if>', diagnostic["hint"])

    def test_literal_backslash_text_does_not_take_the_bool_case_hint(self) -> None:
        for text in ("\\ttrue", "\\nfalse", "\\\\ttrue"):
            with self.subTest(value=repr(text)):
                diagnostic = diagnose(program(
                    '<let name="f" type="bool" value="true"/>'
                    f'<switch expr="f"><case value="{text}">'
                    '<print>x</print></case></switch>'))
                self.assertEqual(diagnostic["code"], "HK110_SWITCH")
                self.assertIn(f"<case> value {text!r} must be an integer literal",
                              diagnostic["message"])
                self.assertNotIn("true and false are bool literals", diagnostic["hint"])
                self.assertIn("every case value is a unique integer literal",
                              diagnostic["hint"])

    def test_a_same_line_comment_does_not_shadow_the_case_tag(self) -> None:
        for comment in ("<!-- <set> -->", "<!-- <SET> -->"):
            with self.subTest(comment=comment):
                diagnostic = diagnose(program(
                    '<let name="n" value="1"/>'
                    '<switch expr="n">\n'
                    f'{comment} <case value="1"><print value="nope"/></case>\n'
                    '</switch>'))
                self.assertEqual(diagnostic["code"], "HK100_COMPILE")
                self.assertIn("undefined variable 'nope'", diagnostic["message"])
                self.assertIn('Declare it with <let name="nope" value="..."/> before use',
                              diagnostic["hint"])
                self.assertNotIn("Declare it first with", diagnostic["hint"])

    def test_an_uppercase_case_tag_keeps_the_switch_bool_hint(self) -> None:
        for tag in ("CASE", "Case"):
            with self.subTest(tag=tag):
                diagnostic = diagnose(program(
                    '<let name="f" type="bool" value="true"/>'
                    f'<switch expr="f">\n<{tag} value="1"><print>x</print></{tag}>'
                    f'\n<{tag} value="0"><print>y</print></{tag}>\n</switch>'))
                self.assertEqual(diagnostic["code"], "HK202_TYPE")
                self.assertIn("comparison operands must be integers, not boolean",
                              diagnostic["message"])
                self.assertIn("<switch> matches its subject against integer",
                              diagnostic["hint"])
                self.assertIn('<if test="flag">...<else>...</else></if>', diagnostic["hint"])
                self.assertIn("both values are covered", diagnostic["hint"])

    def test_a_number_is_not_a_bool(self) -> None:
        for body in ('<let name="f" type="bool" value="3"/><print value="1"/><halt/>',
                     '<let name="n" value="3"/>'
                     '<let name="f" type="bool" value="n"/><print value="1"/><halt/>'):
            with self.subTest(body=body):
                diagnostic = diagnose(program(body))
                self.assertEqual(diagnostic["code"], "HK202_TYPE")
                self.assertIn("expected bool expression, got number",
                              diagnostic["message"])

    def test_a_declared_u64_keeps_its_own_refusal_and_names_type_bool(self) -> None:
        diagnostic = diagnose(program(
            '<let name="n" value="3"/>'
            '<let name="flag" type="u64" value="n &gt; 1"/>'
            '<print value="flag"/><halt/>'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("expected number expression, got boolean", diagnostic["message"])
        hint = diagnostic["hint"]
        self.assertIn('<let name="flag" type="bool" value="x > 3"/>', hint)
        self.assertIn('<let name="flag" value="0"/>', hint)
        self.assertIn('<set name="flag" value="1"/>', hint)

    def test_ordering_two_flags_is_refused_with_the_eq_only_rule(self) -> None:
        diagnostic = diagnose(program(
            '<let name="a" type="bool" value="true"/>'
            '<let name="b" type="bool" value="false"/>'
            '<if test="a &lt; b"><print value="1"/></if><halt/>'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("compared with == and != only", diagnostic["message"])
        self.assertIn("Ordering", diagnostic["hint"])

    def test_a_numeric_conversion_of_a_flag_is_refused(self) -> None:
        diagnostic = diagnose(program('<let name="f" type="bool" value="true"/>'
                                      '<print value="u64(f)"/><halt/>'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("a bool is a condition, not a number", diagnostic["message"])
        self.assertIn("u64(...)/i32(...) convert between integer widths only",
                      diagnostic["hint"])

    def test_a_bool_array_and_a_scalar_let_without_value_are_refused(self) -> None:
        array = diagnose(program('<array name="flags" type="bool" length="2"/>'
                                 '<print value="1"/><halt/>'))
        self.assertEqual(array["code"], "HK202_TYPE")
        self.assertIn("bool is not an array element type", array["message"])
        self.assertIn('<array type="u64">', array["hint"])
        declared = diagnose(program('<let name="f" type="bool"/><print value="1"/><halt/>'))
        self.assertEqual(declared["code"], "HK102_ATTRS")
        self.assertIn("requires value=", declared["message"])

    def test_true_and_false_cannot_name_a_binding(self) -> None:
        diagnostic = diagnose(program('<let name="true" value="1"/><print value="1"/><halt/>'))
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("is a bool literal, not a name", diagnostic["message"])
        self.assertIn("is_true", diagnostic["hint"])

    def test_a_bool_literal_cannot_name_a_function_parameter(self) -> None:
        """params="true:bool" is refused, never silently shadowed by the literal."""
        from compiler.native_x86 import compile_source
        cases = (
            ("true bool parameter",
             '<program><function name="f" params="true:bool" returns="u64">'
             '<if test="true"><return value="1"/></if>'
             '<return value="0"/></function>'
             '<main><print value="f(false)"/></main></program>',
             "is_true"),
            ("false bool parameter",
             '<program><function name="f" params="false:bool" returns="u64">'
             '<if test="false"><return value="1"/></if>'
             '<return value="0"/></function>'
             '<main><print value="f(true)"/></main></program>',
             "is_false"),
            ("bool literal after a valid parameter",
             '<program><function name="f" params="x:u64, false:i32" returns="u64">'
             '<return value="x"/></function>'
             '<main><print value="1"/></main></program>',
             "is_false"),
            ("bool literal naming a struct parameter",
             '<program><struct name="P"><field name="x" type="u64"/></struct>'
             '<function name="f" params="true:P" returns="u64">'
             '<return value="1"/></function>'
             '<main><print value="1"/></main></program>',
             "is_true"),
        )
        for label, source, rename in cases:
            with self.subTest(label=label):
                diagnostic = diagnose(source)
                self.assertEqual(diagnostic["code"], "HK202_TYPE")
                self.assertIn("parameter name", diagnostic["message"])
                self.assertIn("is a bool literal, not a name", diagnostic["message"])
                self.assertIn(f"e.g. {rename}", diagnostic["message"])
                self.assertIn("is_true", diagnostic["hint"])
                errors = []
                for call in (lambda: compile_html(source, target="linux"),
                             lambda: lower(source, target="linux"),
                             lambda: compile_source(source)):
                    with self.assertRaises(CompileError) as caught:
                        call()
                    errors.append(str(caught.exception))
                self.assertEqual(len(set(errors)), 1)
                self.assertIn("is a bool literal, not a name", errors[0])

    def test_bool_cannot_name_a_declaration(self) -> None:
        for source, fragment in (
                ('<program>' + '<function name="bool" params="" returns="bool">'
                 '<return value="true"/></function>'
                 '<main><print value="1"/><halt/></main></program>',
                 "type names are reserved"),
                ('<program><struct name="bool"><field name="x" type="u64"/></struct>'
                 '<main><print value="1"/><halt/></main></program>',
                 "type names are reserved")):
            with self.subTest(source=source):
                diagnostic = check(source, target="linux", file="bool.html")["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK202_TYPE")
                self.assertIn(fragment, diagnostic["message"])

    def test_a_number_argument_to_a_bool_parameter_is_refused(self) -> None:
        diagnostic = diagnose('<program>'
                              '<function name="g" params="a:bool" returns="u64">'
                              '<return value="1"/></function>'
                              '<main><print value="g(3)"/><halt/></main></program>')
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("expected bool expression, got number", diagnostic["message"])

    def test_the_typed_ir_quotes_the_same_messages_as_the_c_backend(self) -> None:
        sources = (
            '<let name="f" type="bool" value="true"/><print value="f"/><halt/>',
            '<let name="f" type="bool" value="3"/><print value="1"/><halt/>',
            '<let name="n" value="3"/><let name="f" type="u64" value="n &gt; 1"/>'
            '<print value="f"/><halt/>',
        )
        for body in sources:
            with self.subTest(body=body):
                c_error = None
                try:
                    compile_html(program(body), target="linux")
                except CompileError as error:
                    c_error = str(error)
                self.assertIsNotNone(c_error)
                ir_error = None
                try:
                    lower(program(body), target="linux")
                except CompileError as error:
                    ir_error = str(error)
                self.assertEqual(ir_error, c_error)


class BoolLanguageSurfaceTests(unittest.TestCase):
    """describe()/brief() and the published browser bundle stay true."""

    def test_describe_lists_bool_as_a_declared_type(self) -> None:
        types = diagnostics.describe()["types"]
        for name in ("bool", "u32", "u64", "i32", "i64"):
            self.assertIn(name, types)
        self.assertEqual(types, sorted(types))

    def test_the_brief_states_that_a_bool_is_a_condition(self) -> None:
        text = diagnostics.render_brief(diagnostics.brief())
        self.assertIn('type="bool"', text)
        self.assertIn("condition, not a number", text)

    def test_every_published_module_stays_inside_the_declared_bound(self) -> None:
        # The bound is the language's own 128 KiB source bound (M2-UX27), so a
        # front end that grows is measured against a contract, not a round
        # number, and the Worker mirrors exactly this constant.
        self.assertEqual(MAX_COMPILER_FILE, MAX_SOURCE_BYTES)
        worker = (ROOT / "site/live/compiler-worker.mjs").read_text(encoding="utf-8")
        self.assertIn(f"const MAX_COMPILER_FILE_BYTES = {MAX_COMPILER_FILE};", worker)
        with tempfile.TemporaryDirectory(prefix="htmlk-bool-") as directory:
            manifest = build_bundle(Path(directory))
        self.assertEqual(set(manifest["files"]), set(COMPILER_FILES))
        for name, entry in manifest["files"].items():
            self.assertLessEqual(entry["bytes"], MAX_COMPILER_FILE, name)


if __name__ == "__main__":
    unittest.main()
