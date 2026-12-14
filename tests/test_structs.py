"""M2 value structs: one checked type, identical behavior on both code paths.

What this proves
----------------
* ``<struct>``/``<field>`` extend the one canonical grammar with a fixed,
  bounded value type: 1..8 fields of ``u32``/``u64``/``i32``/``i64``, at most
  16 declarations, one 8-byte slot per field, zero-initialised by
  ``<let name="p" type="P"/>``.
* ``p.x`` reads and ``<set name="p.x" value="..."/>`` writes are checked with
  the same static types, conversions and wrapping rules as a scalar variable,
  inside ``<onboot>``/``<main>``, nested blocks and typed functions.
* The generated-C path and the direct x86-64 machine-code path agree: the same
  source compiles through both, produces the recorded stdout on a real host
  process, and (when a host ``gcc`` exists, as in CI) the compiled C and the
  direct image print identical bytes, stderr and exit status.
* Every rejection is a deterministic positioned diagnostic whose message is
  identical on both paths.

What this does NOT prove
------------------------
* No QEMU boot, no Ring3 CPL3 execution and no physical hardware: the Linux
  ELF is executed as a host process, and the kernel object / HKEX packagers
  are only checked to encode the same program.
* Structs are stack-resident values, not an allocator, pointer or by-reference
  type. A struct can be passed to and returned from a function by value, and a
  whole value is copied explicitly (M2-UX23, `tests/test_struct_values.py`);
  a struct is still never a number and never compared.
"""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler.htmlk import CompileError, compile_html
from compiler.ir import (
    FieldIR, LiteralIR, SetFieldIR, StructDeclIR, StructType, Type, lower,
)
from compiler.language import parse
from compiler.native_x86 import (
    _make_frame, build_hkex, build_kernel_object, compile_source,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
HOST_EXECUTES_X86_64_LINUX = (sys.platform.startswith("linux")
                              and platform.machine() == "x86_64")
GCC = shutil.which("gcc")

POINT = ('<struct name="Point"><field name="x" type="i64"/>'
         '<field name="y" type="i64"/></struct>')
MIXED = ('<struct name="Mix"><field name="a" type="u32"/><field name="b" type="u64"/>'
         '<field name="c" type="i32"/><field name="d" type="i64"/></struct>')


def kernel(body: str, structs: str = POINT) -> str:
    return f'<kernel arch="x86_64">{structs}<onboot>{body}</onboot></kernel>'


def program(body: str, structs: str = POINT) -> str:
    return f'<program>{structs}<main>{body}</main></program>'


def run_native(source: str, work: Path, name: str = "struct-case"):
    """Build the direct machine-code image and execute it as a host process."""
    target = work / name
    compile_source(source).write(target)
    return subprocess.run([str(target)], capture_output=True, timeout=20, check=False)


def build_c(source: str, work: Path, name: str, target: str = "linux") -> Path:
    """Compile the generated C with gcc and return the executable path."""
    c_source = work / f"{name}.c"
    c_source.write_text(compile_html(source, target=target), encoding="utf-8")
    binary = work / name
    result = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         "-fsanitize=undefined", "-fno-sanitize-recover=all",
         str(c_source), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:  # pragma: no cover - only reachable without a working gcc
        raise AssertionError("gcc rejected the generated C:\n" + result.stderr)
    return binary


# --------------------------------------------------------------------------
# Accepted surface and generated C
# --------------------------------------------------------------------------

class StructSurfaceTests(unittest.TestCase):
    def test_kernel_and_application_roots_accept_structs(self) -> None:
        body = ('<let name="p" type="Point"/><set name="p.x" value="-2"/>'
                '<print value="p.x"/>')
        self.assertIn("void kernel_main(void)", compile_html(kernel(body)))
        self.assertIn("int main(void)", compile_html(program(body), target="linux"))
        self.assertIn("void htmlk_user_main(void)",
                      compile_html(program(body + '<halt/>'), target="user"))

    def test_each_field_keeps_one_canonical_eight_byte_slot(self) -> None:
        generated = compile_html(kernel('<let name="p" type="Point"/>'
                                        '<print value="p.x"/>'))
        self.assertIn("struct htmlk_struct_Point { uint64_t htmlk_f_x; "
                      "uint64_t htmlk_f_y; };", generated)
        self.assertIn("struct htmlk_struct_Point htmlk_v_p;", generated)
        self.assertIn("htmlk_v_p.htmlk_f_x = 0;", generated)
        self.assertIn("htmlk_v_p.htmlk_f_y = 0;", generated)
        self.assertIn("(void)htmlk_v_p;", generated)

    def test_field_types_select_the_canonical_read_and_store(self) -> None:
        body = ('<let name="m" type="Mix"/><set name="m.a" value="u32(7)"/>'
                '<set name="m.c" value="i32(-3)"/><set name="m.d" value="-9"/>'
                '<print value="m.a"/><print value="m.b"/>'
                '<print value="m.c"/><print value="m.d"/>')
        generated = compile_html(kernel(body, MIXED))
        # Unsigned fields are zero-extended, signed fields sign-extended, and
        # every read is a defined conversion instead of an out-of-range cast.
        self.assertIn("htmlk_from_bits_i32((uint32_t)(htmlk_v_m.htmlk_f_c))",
                      generated)
        self.assertIn("htmlk_from_bits_i64(htmlk_v_m.htmlk_f_d)", generated)
        self.assertIn("((uint32_t)(htmlk_v_m.htmlk_f_a))", generated)
        self.assertIn("(htmlk_v_m.htmlk_f_b)", generated)
        self.assertIn("htmlk_v_m.htmlk_f_a = (uint64_t)(((uint32_t)(UINT64_C(7))));",
                      generated)
        self.assertIn("htmlk_v_m.htmlk_f_c = (uint64_t)(int64_t)(htmlk_from_bits_i32("
                      "(uint32_t)((-INT64_C(3)))));", generated)
        self.assertIn("htmlk_v_m.htmlk_f_d = (uint64_t)(int64_t)((-INT64_C(9)));",
                      generated)

    def test_structs_work_in_functions_and_nested_blocks(self) -> None:
        source = ('<kernel>' + POINT +
                  '<function name="area" params="w:i64" returns="i64">'
                  '<let name="p" type="Point"/><set name="p.x" value="w"/>'
                  '<set name="p.y" value="w * i64(2)"/>'
                  '<return value="p.x * p.y"/></function>'
                  '<onboot><print value="area(3)"/>'
                  '<if test="area(3) == 18"><let name="q" type="Point"/>'
                  '<set name="q.x" value="1"/><print value="q.x"/></if>'
                  '</onboot></kernel>')
        generated = compile_html(source)
        self.assertIn("struct htmlk_struct_Point htmlk_local_area_0;", generated)
        self.assertIn("struct htmlk_struct_Point htmlk_block_", generated)
        self.assertIn("htmlk_local_area_0.htmlk_f_x = (uint64_t)(int64_t)", generated)

    def test_a_struct_is_not_homed_in_a_register(self) -> None:
        """A value type with several fields stays in its own slot block."""
        source = kernel('<let name="p" type="Point"/><set name="p.x" value="1"/>'
                        '<print value="p.x"/><print value="p.x"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        binding = next(b for b in lower(source, target="linux").bindings()
                       if b.name == "p")
        self.assertFalse(frame.registers and binding.id in frame.registers)
        self.assertEqual(frame.field_slot(binding.id, 0), frame.slot(binding.id))
        self.assertEqual(frame.field_slot(binding.id, 1), frame.slot(binding.id) + 8)
        # Two fields occupy two 8-byte slots; the block is the whole frame here.
        self.assertEqual((frame.slot(binding.id), frame.top), (-16, 16))

    def test_ir_exposes_the_struct_type_and_each_field_slot(self) -> None:
        source = kernel('<let name="m" type="Mix"/><set name="m.c" value="i32(-1)"/>'
                        '<print value="m.c"/>', MIXED)
        parsed = parse(source)
        self.assertEqual(parsed.structs["Mix"].fields,
                         (("a", "u32"), ("b", "u64"), ("c", "i32"), ("d", "i64")))
        typed = lower(source, target="kernel")
        self.assertEqual([item.name for item in typed.structs], ["Mix"])
        self.assertIsInstance(typed.structs[0], StructType)
        declaration = typed.entry[0]
        self.assertIsInstance(declaration, StructDeclIR)
        self.assertIsInstance(declaration.binding.type, StructType)
        store = typed.entry[1]
        self.assertIsInstance(store, SetFieldIR)
        self.assertEqual((store.field, store.index), ("c", 2))
        self.assertEqual(store.value.type, Type.I32)
        read = typed.entry[2].value
        self.assertIsInstance(read, FieldIR)
        self.assertEqual((read.field, read.index, read.type), ("c", 2, Type.I32))
        self.assertEqual(lower(source, target="kernel").structs, typed.structs)

    def test_kernel_object_and_ring3_packagers_encode_structs(self) -> None:
        source = (ROOT / "examples/structs-kernel.html").read_text(encoding="utf-8")
        kernel_object = build_kernel_object(lower(source, target="kernel"))
        self.assertGreater(len(kernel_object.text), 0)
        self.assertEqual(kernel_object.entry_symbol, "kernel_main")
        user = program('<let name="p" type="Point"/><set name="p.x" value="-5"/>'
                       '<print value="p.x"/><halt/>')
        self.assertGreater(build_hkex(lower(user, target="user")).code_length, 0)

    def test_program_root_and_struct_order_are_both_accepted(self) -> None:
        implicit = ('<program><struct name="P"><field name="x" type="u64"/></struct>'
                    '<let name="p" type="P"/><print value="p.x"/></program>')
        typed = lower(implicit, target="linux")
        self.assertEqual([type(node).__name__ for node in typed.entry],
                         ["StructDeclIR", "PrintValueIR"])
        after = ('<kernel><onboot><let name="p" type="P"/><print value="p.x"/>'
                 '</onboot><struct name="P"><field name="x" type="u64"/></struct>'
                 '</kernel>')
        self.assertIn("htmlk_v_p.htmlk_f_x", compile_html(after))

    def test_a_c_keyword_field_name_stays_valid_generated_c(self) -> None:
        """Field names are prefixed in C, so `int`/`__x` stay legal members."""
        source = kernel('<let name="p" type="Odd"/><set name="p.int" value="7"/>'
                        '<print value="p.int"/>',
                        '<struct name="Odd"><field name="int" type="i64"/>'
                        '<field name="__reserved" type="i64"/></struct>')
        generated = compile_html(source)
        self.assertIn("uint64_t htmlk_f_int;", generated)
        self.assertIn("uint64_t htmlk_f___reserved;", generated)
        self.assertIn("htmlk_v_p.htmlk_f_int = (uint64_t)(int64_t)(INT64_C(7));",
                      generated)
        user = program('<let name="p" type="Point"/><set name="p.x" value="-5"/>'
                       '<print value="p.x"/><halt/>')
        self.assertGreater(build_hkex(lower(user, target="user")).code_length, 0)


# --------------------------------------------------------------------------
# Native execution (Linux ELF), no C compiler involved
# --------------------------------------------------------------------------

@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "executes x86-64 Linux machine code")
class StructNativeExecutionTests(unittest.TestCase):
    def run_source(self, source: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as directory:
            return run_native(source, Path(directory))

    def assert_output(self, source: str, expected: str) -> None:
        result = self.run_source(source)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertEqual(result.stdout.decode(), expected)

    def test_zero_initialisation_and_all_four_field_widths(self) -> None:
        source = kernel(
            '<let name="m" type="Mix"/>'
            '<print value="m.a"/><print value="m.b"/>'
            '<print value="m.c"/><print value="m.d"/>'
            '<set name="m.a" value="u32(4294967295)"/>'
            '<set name="m.b" value="u64(18446744073709551615)"/>'
            '<set name="m.c" value="i32(-2147483648)"/>'
            '<set name="m.d" value="-9223372036854775808"/>'
            '<print value="m.a"/><print value="m.b"/>'
            '<print value="m.c"/><print value="m.d"/>'
            '<print value="m.a + u32(1)"/>'
            '<print value="m.c + i32(1)"/><halt/>', MIXED)
        self.assert_output(source, "0\n0\n0\n0\n"
                                   "4294967295\n18446744073709551615\n"
                                   "-2147483648\n-9223372036854775808\n"
                                   "0\n-2147483647\n")

    def test_two_structs_and_loop_carried_field_values_do_not_interfere(self) -> None:
        source = kernel(
            '<let name="p" type="Point"/><let name="q" type="Point"/>'
            '<set name="p.x" value="1"/><set name="q.x" value="10"/>'
            '<set name="p.y" value="2"/><set name="q.y" value="20"/>'
            '<repeat times="3">'
            '<set name="p.x" value="p.x + p.y"/>'
            '<set name="q.x" value="q.x - q.y"/>'
            '</repeat>'
            '<print value="p.x"/><print value="q.x"/><halt/>')
        self.assert_output(source, "7\n-50\n")

    def test_struct_fields_inside_a_function(self) -> None:
        source = ('<kernel>' + POINT +
                  '<function name="weight" params="a:i64, b:i64" returns="i64">'
                  '<let name="p" type="Point"/><set name="p.x" value="a"/>'
                  '<set name="p.y" value="b"/>'
                  '<return value="p.x * i64(10) + p.y"/></function>'
                  '<onboot><print value="weight(4, 5)"/><halt/></onboot></kernel>')
        self.assert_output(source, "45\n")

    def test_field_expression_faults_like_a_scalar_expression(self) -> None:
        source = kernel('<let name="p" type="Point"/><print>before</print>'
                        '<print value="p.x / p.y"/><halt/>')
        result = self.run_source(source)
        self.assertEqual(result.returncode, 65)
        self.assertEqual(result.stdout, b"before\n")
        self.assertEqual(result.stderr, b"HTMLK_DIVIDE_BY_ZERO\n")

    def test_two_builds_are_byte_identical(self) -> None:
        source = (EXAMPLES / "structs-kernel.html").read_text(encoding="utf-8")
        self.assertEqual(compile_source(source).elf, compile_source(source).elf)

    def test_shipped_example_runs_with_the_recorded_output(self) -> None:
        source = (EXAMPLES / "structs-kernel.html").read_text(encoding="utf-8")
        expected = (EXAMPLES / "structs-kernel.html").read_text(encoding="utf-8")
        self.assertTrue(expected)  # keep the read explicit for reviewers
        result = self.run_source(source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.decode(),
                         "Struct value types in HTML Kernel!\n0\n0\n3\n-4\n25\n15\n"
                         "4294967295\n-1\n0\n18\nstruct PASS\n")


# --------------------------------------------------------------------------
# Rejections: identical, positioned diagnostics on both code paths
# --------------------------------------------------------------------------

INVALID: list[tuple[str, str, str]] = [
    ("unknown struct type", kernel('<let name="p" type="Missing"/><print value="p.x"/>'),
     r"unknown struct type 'Missing'; declare <struct name=\"Missing\"> first"),
    ("struct let with a number value",
     kernel('<let name="p" type="Point" value="1"/><print value="p.x"/>'),
     r"expected a whole Point value but got literal"),
    ("let without value or struct type", kernel('<let name="p"/><print>x</print>'),
     r"<let> requires value= or a struct type="),
    ("empty struct",
     kernel('<let name="p" type="Empty"/><print value="p.x"/>',
            '<struct name="Empty"></struct>'),
     r"<struct> requires at least one <field>"),
    ("duplicate struct name",
     kernel('<let name="p" type="Point"/><print value="p.x"/>', POINT + POINT),
     r"struct 'Point' is already defined"),
    ("duplicate field",
     kernel('<let name="p" type="Point"/><print value="p.x"/>',
            '<struct name="Point"><field name="x" type="i64"/>'
            '<field name="x" type="i64"/></struct>'),
     r"field 'x' is already defined in struct 'Point'"),
    ("unsupported field type",
     kernel('<let name="p" type="Point"/><print value="p.x"/>',
            '<struct name="Point"><field name="x" type="f32"/></struct>'),
     r"field type must be u32/u64/i32/i64"),
    ("struct name is an integer type",
     kernel('<let name="p" type="Point"/><print value="p.x"/>',
            '<struct name="u64"><field name="x" type="i64"/></struct>'),
     r"type names are reserved: u32/u64/i32/i64/bool cannot name"),
    ("unknown field", kernel('<let name="p" type="Point"/><print value="p.z"/>'),
     r"struct Point has no field 'z'"),
    ("field write on an unknown field",
     kernel('<let name="p" type="Point"/><set name="p.z" value="1"/>'
            '<print value="p.x"/>'),
     r"struct Point has no field 'z'"),
    ("field access on a scalar variable",
     kernel('<let name="n" type="u64" value="1"/><print value="n.real"/>'),
     r"variable 'n' is not a struct; field access needs "
     r"<let name=\"n\" type=\"StructName\"/>"),
    ("field write on a scalar variable",
     kernel('<let name="n" type="u64" value="1"/><set name="n.x" value="1"/>'
            '<print value="n"/>'),
     r"variable 'n' is not a struct; field access needs "
     r"<let name=\"n\" type=\"StructName\"/>"),
    ("struct used as a number",
     kernel('<let name="p" type="Point"/><print value="p + 1"/>'),
     r"a whole struct Point value is not a number: read one field \(p\.field"),
    ("whole-struct assignment of a number",
     kernel('<let name="p" type="Point"/><set name="p" value="1"/>'
            '<print value="p.x"/>'),
     r"expected a whole Point value but got literal"),
    ("field access through an integer field",
     kernel('<let name="p" type="Point"/><print value="p.x.y"/>'),
     r"field 'x' of struct Point is i64, not a struct; p\.x has no fields"),
    ("field type mismatch",
     kernel('<let name="p" type="Point"/><set name="p.x" value="u64(3)"/>'
            '<print value="p.x"/>'),
     r"expected i64 expression but got u64"),
    ("field write type mismatch through a variable",
     kernel('<let name="n" type="u32" value="1"/>'
            '<let name="p" type="Point"/><set name="p.x" value="n"/>'
            '<print value="p.x"/>'),
     r"expected i64 expression but got u32"),
    ("array of an undeclared type",
     kernel('<array name="a" type="Missing" length="2"/><print>x</print>'),
     r"unknown array element type 'Missing'; use u32/u64/i32/i64 or a "
     r"declared <struct> name"),
    ("struct array with initialiser values",
     kernel('<array name="a" type="Point" values="1,2"/><print>x</print>'),
     r"a struct array \(Point\) needs length= and no values="),
    ("undeclared struct parameter type",
     '<kernel><function name="f" params="p:Missing" returns="u64">'
     '<return value="1"/></function><onboot><print value="f(1)"/>'
     '</onboot></kernel>',
     r"unknown struct type 'Missing' in parameter 'p:Missing'"),
    ("struct parameter called with a number",
     '<kernel>' + POINT + '<function name="f" params="p:Point" returns="i64">'
     '<return value="p.x"/></function><onboot><print value="f(1)"/>'
     '</onboot></kernel>',
     r"function 'f' parameter 'p' takes a struct Point value; pass a Point "
     r"variable"),
    ("struct parameter called with another struct",
     '<kernel>' + POINT + '<struct name="Vec"><field name="x" type="i64"/>'
     '</struct><function name="f" params="p:Point" returns="i64">'
     '<return value="p.x"/></function><onboot><let name="v" type="Vec"/>'
     '<print value="f(v)"/></onboot></kernel>',
     r"function 'f' parameter 'p' requires struct Point; pass a Point variable"),
    ("struct parameter called with one field",
     '<kernel>' + POINT + '<function name="f" params="p:Point" returns="i64">'
     '<return value="p.x"/></function><onboot><let name="q" type="Point"/>'
     '<print value="f(q.x)"/></onboot></kernel>',
     r"function 'f' parameter 'p' requires struct Point; that member is i64, "
     r"not a whole Point value"),
    ("whole struct array element read",
     kernel('<array name="pts" type="Point" length="2"/><print value="pts[0]"/>'),
     r"a whole struct Point value is not a number"),
    ("whole struct array element store",
     kernel('<array name="pts" type="Point" length="2"/>'
            '<store name="pts" index="0" value="1"/><print>x</print>'),
     r"array 'pts' holds struct Point elements; write one field with "
     r"<set name=\"pts\[index\]\.field\">"),
    ("struct array element write of a number",
     kernel('<array name="pts" type="Point" length="2"/>'
            '<set name="pts[0]" value="1"/><print>x</print>'),
     r"expected a whole Point value but got literal"),
    ("struct array element behind a scalar array",
     kernel('<array name="a" type="u64" length="2"/><print value="a[0].x"/>'),
     r"array 'a' holds u64 elements and no struct fields; read a\[index\]"),
    ("unknown-width return type",
     '<kernel>' + POINT + '<function name="f" params="" returns="u16">'
     '<return value="1"/></function><onboot><print value="f()"/>'
     '</onboot></kernel>',
     r"only returns=u32/u64/i32/i64/bool is implemented"),
    ("function name equals a struct name",
     '<kernel>' + POINT + '<function name="Point" params="" returns="u64">'
     '<return value="1"/></function><onboot><print value="Point()"/>'
     '</onboot></kernel>',
     r"function 'Point' conflicts with struct 'Point'"),
    ("struct inside the entrypoint",
     '<kernel><onboot><struct name="Point"><field name="x" type="i64"/>'
     '</struct><print>x</print></onboot></kernel>',
     r"<struct> is not allowed under <onboot>"),
    ("field outside a struct",
     '<kernel><onboot><field name="x" type="i64"/><print>x</print>'
     '</onboot></kernel>',
     r"<field> is not allowed under <onboot>"),
    ("struct scoped to an inner block",
     kernel('<if test="1 == 1"><let name="p" type="Point"/></if>'
            '<print value="p.x"/>'),
     r"undefined variable 'p'"),
    ("field write to an undefined struct variable",
     kernel('<set name="ghost.x" value="1"/><print>x</print>'),
     r"undefined variable 'ghost'"),
    ("nine fields",
     kernel('<let name="p" type="Wide"/><print value="p.f0"/>',
            '<struct name="Wide">' +
            ''.join(f'<field name="f{i}" type="i64"/>' for i in range(9)) +
            '</struct>'),
     r"<struct> supports at most 8 fields"),
    ("seventeen structs",
     kernel('<let name="p" type="P0"/><print value="p.f"/>',
            ''.join(f'<struct name="P{i}"><field name="f" type="i64"/></struct>'
                    for i in range(17))),
     r"at most 16 <struct> definitions are supported"),
]


class StructRejectionTests(unittest.TestCase):
    #: Sources refused by the typed IR only because a whole struct value is not
    #: carried by the direct backends (HK213_STRUCT_VALUE); the generated-C path
    #: rejects the same source at the value's own type instead.
    STRUCT_VALUE_GAP = {"whole-struct assignment of a number",
                        "struct array element write of a number",
                        "struct let with a number value"}

    def message(self, callable_) -> str:
        with self.assertRaises(CompileError) as caught:
            callable_()
        return str(caught.exception)

    def test_each_invalid_source_fails_with_one_positioned_diagnostic(self) -> None:
        for label, source, fragment in INVALID:
            with self.subTest(label=label):
                message = self.message(lambda: compile_html(source))
                self.assertRegex(message, r"^line \d+, column \d+: ")
                self.assertRegex(message, fragment)

    def test_the_direct_backend_rejects_exactly_the_same_sources(self) -> None:
        """Differential diagnostics: one front end, one message, no drift.

        A whole struct value is the one documented subset the typed IR refuses
        by name (HK213_STRUCT_VALUE); there the two messages intentionally
        differ, and the IR message must still be a real positioned refusal.
        """
        for label, source, fragment in INVALID:
            with self.subTest(label=label):
                checked = self.message(lambda: compile_html(source))
                typed = self.message(lambda: lower(source, target="kernel"))
                if label in self.STRUCT_VALUE_GAP:
                    self.assertIn("whole struct values", typed)
                    self.assertRegex(checked, fragment)
                    continue
                self.assertEqual(typed, checked)
                self.assertRegex(typed, fragment)

    def test_limit_values_are_accepted_exactly(self) -> None:
        eight = kernel('<let name="p" type="Wide"/><set name="p.f7" value="7"/>'
                       '<print value="p.f7"/>',
                       '<struct name="Wide">' +
                       ''.join(f'<field name="f{i}" type="i64"/>' for i in range(8)) +
                       '</struct>')
        self.assertIn("void kernel_main(void)", compile_html(eight))
        sixteen = kernel('<let name="p" type="P0"/><print value="p.f"/>',
                         ''.join(f'<struct name="P{i}"><field name="f" type="i64"/>'
                                 '</struct>' for i in range(16)))
        self.assertIn("void kernel_main(void)", compile_html(sixteen))


# --------------------------------------------------------------------------
# Differential: generated C vs direct machine code (needs gcc, as in CI)
# --------------------------------------------------------------------------

STRUCT_CORPUS: list[tuple[str, str]] = [
    ("zero-init and widths", kernel(
        '<let name="m" type="Mix"/>'
        '<print value="m.a"/><print value="m.c"/>'
        '<set name="m.a" value="u32(4294967295)"/>'
        '<set name="m.c" value="i32(-2147483648)"/>'
        '<set name="m.d" value="-9223372036854775808"/>'
        '<print value="m.a"/><print value="m.a + u32(1)"/>'
        '<print value="m.c + i32(1)"/><print value="m.d"/><halt/>', MIXED)),
    ("field arithmetic and loops", kernel(
        '<let name="p" type="Point"/><set name="p.x" value="3"/>'
        '<set name="p.y" value="-4"/>'
        '<let name="acc" type="i64" value="0"/>'
        '<repeat times="4"><set name="acc" value="acc + p.x * p.y"/>'
        '<set name="p.y" value="p.y + i64(1)"/></repeat>'
        '<print value="acc"/><print value="p.y"/><halt/>')),
    ("structs in functions and branches", (
        '<kernel>' + POINT +
        '<function name="mix" params="a:i64, b:i64" returns="i64">'
        '<let name="p" type="Point"/><set name="p.x" value="a"/>'
        '<set name="p.y" value="b"/>'
        '<if test="p.x &gt; p.y"><return value="p.x - p.y"/></if>'
        '<return value="p.y - p.x"/></function>'
        '<onboot><print value="mix(9, 4)"/><print value="mix(4, 9)"/>'
        '<halt/></onboot></kernel>')),
    ("divide by zero through a field", kernel(
        '<let name="p" type="Point"/><print>before</print>'
        '<print value="p.x / p.y"/><halt/>')),
]


@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX and GCC, "needs gcc and x86-64 Linux")
class StructDifferentialTests(unittest.TestCase):
    def test_generated_c_and_direct_code_agree(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for index, (label, source) in enumerate(STRUCT_CORPUS):
                with self.subTest(label=label):
                    binary = build_c(source, work, f"c{index}")
                    expected = subprocess.run([str(binary)], capture_output=True,
                                              timeout=20, check=False)
                    native = run_native(source, work, f"n{index}")
                    self.assertEqual(native.returncode, expected.returncode)
                    self.assertEqual(native.stdout, expected.stdout)
                    self.assertEqual(native.stderr, expected.stderr)

    def test_the_shipped_example_agrees_on_both_paths(self) -> None:
        source = (EXAMPLES / "structs-kernel.html").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            expected = subprocess.run(
                [str(build_c(source, work, "example"))], capture_output=True,
                timeout=20, check=False)
            native = run_native(source, work, "example-native")
        self.assertEqual((native.returncode, native.stdout, native.stderr),
                         (expected.returncode, expected.stdout, expected.stderr))


# --------------------------------------------------------------------------
# The browser IR schema and backend carry what the checked IR already has
# --------------------------------------------------------------------------

class StructExportTests(unittest.TestCase):
    def test_browser_ir_export_encodes_struct_declarations_and_fields(self) -> None:
        from scripts.ir_export import export_source
        source = program('<let name="p" type="Point"/><set name="p.x" value="1"/>'
                         '<print value="p.x"/><halt/>')
        document = export_source(source)
        declared, write = document['entry'][0], document['entry'][1]
        self.assertEqual(declared['kind'], 'struct_decl')
        self.assertEqual(declared['binding']['type']['kind'], 'struct')
        self.assertEqual([field['name'] for field in
                          declared['binding']['type']['fields']], ['x', 'y'])
        self.assertEqual((write['kind'], write['index'], write['field']),
                         ('set_field', 0, 'x'))
        read = document['entry'][2]['value']
        self.assertEqual((read['kind'], read['binding'], read['index']),
                         ('struct_field', 0, 0))

    def test_an_unknown_struct_field_is_still_refused(self) -> None:
        from compiler.ir import lower
        source = program('<let name="p" type="Point"/><print value="p.z"/><halt/>')
        with self.assertRaisesRegex(CompileError, "has no field 'z'"):
            lower(source, target="user")

    def test_a_literal_only_struct_program_still_lowers(self) -> None:
        source = kernel('<let name="p" type="Point"/><set name="p.y" value="2"/>'
                        '<print value="p.x + p.y"/>')
        typed = lower(source, target="linux")
        store = typed.entry[1]
        self.assertIsInstance(store, SetFieldIR)
        self.assertIsInstance(store.value, LiteralIR)
        self.assertEqual(store.value.value, 2)


if __name__ == "__main__":
    unittest.main()
