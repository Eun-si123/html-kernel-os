"""Linux target: ``<print value="buf" offset="k" length="n"/>`` bytes slice.

``<print value="s" length="n"/>`` writes bytes 0..n-1 of a ``bytes`` buffer;
the optional ``offset="k"`` starts the slice at byte ``k`` instead, so a
program can print ``s[k .. k+n)`` without copying it to byte 0. Omitting
``offset=`` keeps the old output byte for byte.

Contract pinned here: ``offset`` is a u32/u64 value or a non-negative integer
literal, exactly like ``length``; ``offset + length <= capacity`` (N) is
checked at compile time when both are constants (``HK301_BOUNDS``) and at run
time otherwise (stderr ``HTMLK_ARRAY_BOUNDS\\n``, exit code 66, the existing
bytes-bounds fault); ``offset=`` without ``length=``, or on a text/numeric
``<print>``, is ``HK102_ATTRS``; a wrong offset operand type is ``HK202_TYPE``.

GCC-dependent differential cases skip honestly when no host gcc exists; the
direct N2 execution cases run on any x86-64 Linux host.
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

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import (  # noqa: E402
    BoundsRule, PrintBytesIR, VarIR, lower,
)
from compiler.language import CompileError  # noqa: E402

GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
NO_OFFSET_LENGTH = ('<print offset=...> needs length=: write '
                    '<print value="s" offset="k" length="n"/>')
OFFSET_TYPE_ERROR = ("bytes print offset must be u32/u64 or a non-negative "
                     "integer literal")


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def buffer_source(body: str, text: str = "abcdefgh") -> str:
    length = len(text.encode("utf-8"))
    return program(f'<let name="s" type="bytes" length="{length}" text="{text}"/>'
                   f"{body}<halt/>")


def run_native(source: str, work: Path,
               stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def run_c(source: str, work: Path,
          stdin: bytes = b"") -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


class SliceExecutionTests(unittest.TestCase):
    """Direct x86-64 backend execution of the offset slice form."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_constant_slice_prints_the_selected_bytes(self):
        source = buffer_source('<print value="s" offset="2" length="3" newline="false"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            done = run_native(source, Path(directory))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"cde", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_omitted_offset_and_offset_zero_match(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            work = Path(directory)
            plain = run_native(
                buffer_source('<print value="s" length="3" newline="false"/>'), work)
            zero = run_native(
                buffer_source('<print value="s" offset="0" length="3" newline="false"/>'),
                work)
            newline = run_native(
                buffer_source('<print value="s" length="3"/>'), work)
        self.assertEqual((plain.returncode, plain.stdout, plain.stderr),
                         (0, b"abc", b""))
        self.assertEqual((zero.returncode, zero.stdout, zero.stderr),
                         (plain.returncode, plain.stdout, plain.stderr))
        self.assertEqual((newline.returncode, newline.stdout, newline.stderr),
                         (0, b"abc\n", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_whole_buffer_slice_and_empty_slice(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            work = Path(directory)
            whole = run_native(
                buffer_source('<print value="s" offset="0" length="8" newline="false"/>'),
                work)
            empty = run_native(
                buffer_source('<print value="s" offset="8" length="0" newline="false"/>'),
                work)
        self.assertEqual((whole.returncode, whole.stdout, whole.stderr),
                         (0, b"abcdefgh", b""))
        self.assertEqual((empty.returncode, empty.stdout, empty.stderr), (0, b"", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_runtime_offset_from_input_prints_the_slice(self):
        source = program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                         '<input name="k" type="u64"/>'
                         '<print value="s" offset="k" length="2" newline="false"/>'
                         "<halt/>")
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            work = Path(directory)
            ok = run_native(source, work, stdin=b"5\n")
            edge = run_native(source, work, stdin=b"6\n")
        self.assertEqual((ok.returncode, ok.stdout, ok.stderr), (0, b"fg", b""))
        self.assertEqual((edge.returncode, edge.stdout, edge.stderr), (0, b"gh", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_let_variable_offset_is_read_like_any_expression(self):
        source = buffer_source('<let name="k" type="u64" value="5"/>'
                               '<print value="s" offset="k" length="2" newline="false"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            done = run_native(source, Path(directory))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"fg", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_stderr_stream_slice(self):
        source = buffer_source('<print value="s" offset="4" length="2" '
                               'stream="stderr" newline="false"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            done = run_native(source, Path(directory))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b"ef"))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_function_bytes_reference_slice(self):
        functions = ('<function name="tail" params="b:bytes" returns="u64">'
                     '<print value="b" offset="2" length="3" newline="false"/>'
                     '<return value="b[0]"/></function>')
        source = program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                         '<print value="tail(s)"/><halt/>', functions=functions)
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            done = run_native(source, Path(directory))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"cde97\n", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_runtime_offset_out_of_range_faults(self):
        source = program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                         '<input name="k" type="u64"/>'
                         '<print value="s" offset="k" length="2" newline="false"/>'
                         "<halt/>")
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            work = Path(directory)
            past_end = run_native(source, work, stdin=b"7\n")
            beyond = run_native(source, work, stdin=b"9\n")
        for done in (past_end, beyond):
            self.assertEqual((done.returncode, done.stdout, done.stderr),
                             (66, b"", BOUNDS_MARKER))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_runtime_length_past_the_offset_faults(self):
        source = program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                         '<input name="n" type="u64"/>'
                         '<print value="s" offset="6" length="n" newline="false"/>'
                         "<halt/>")
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            work = Path(directory)
            fits = run_native(source, work, stdin=b"2\n")
            over = run_native(source, work, stdin=b"3\n")
        self.assertEqual((fits.returncode, fits.stdout, fits.stderr), (0, b"gh", b""))
        self.assertEqual((over.returncode, over.stdout, over.stderr),
                         (66, b"", BOUNDS_MARKER))

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_generated_c_matches_the_direct_backend(self):
        cases = (
            (buffer_source('<print value="s" offset="2" length="3" newline="false"/>'),
             b"", (0, b"cde", b"")),
            (buffer_source('<print value="s" offset="4" length="2" stream="stderr" '
                           'newline="false"/>'), b"", (0, b"", b"ef")),
            (program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                     '<input name="k" type="u64"/>'
                     '<print value="s" offset="k" length="2" newline="false"/>'
                     "<halt/>"), b"5\n", (0, b"fg", b"")),
            (program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                     '<input name="k" type="u64"/>'
                     '<print value="s" offset="k" length="2" newline="false"/>'
                     "<halt/>"), b"7\n", (66, b"", BOUNDS_MARKER)),
        )
        for index, (source, stdin, expected) in enumerate(cases):
            with self.subTest(case=index):
                with tempfile.TemporaryDirectory(prefix="htmlk-offset-c-") as directory:
                    work = Path(directory)
                    native = run_native(source, work, stdin=stdin)
                    oracle = run_c(source, work, stdin=stdin)
                self.assertEqual((native.returncode, native.stdout, native.stderr),
                                 expected)
                self.assertEqual((oracle.returncode, oracle.stdout, oracle.stderr),
                                 expected)


class StaticDiagnosticTests(unittest.TestCase):
    """Static checks and diagnostics agree between the C front half and the IR."""

    def assertRejected(self, source: str, message: str, code: str) -> None:
        with self.assertRaisesRegex(CompileError, re.escape(message)):
            compile_html(source, target="linux")
        with self.assertRaisesRegex(CompileError, re.escape(message)):
            lower(source, target="linux")
        report = diagnostics.check(source, target="linux", file="offset.html")
        self.assertFalse(report["ok"])
        diagnostic, = report["diagnostics"]
        self.assertEqual(diagnostic["code"], code)
        self.assertIn(message, diagnostic["message"])
        self.assertTrue(diagnostic["hint"])

    def test_offset_past_capacity_is_a_static_bounds_error(self):
        source = buffer_source('<print value="s" offset="9" length="1"/>')
        self.assertRejected(
            source,
            "bytes print offset 9 out of bounds for length 8 (valid offsets are 0..8)",
            "HK301_BOUNDS")

    def test_slice_past_capacity_is_a_static_bounds_error(self):
        source = buffer_source('<print value="s" offset="6" length="3"/>')
        self.assertRejected(
            source,
            "bytes print offset 6 with length 3 out of bounds for length 8 "
            "(offset + length must be at most 8)",
            "HK301_BOUNDS")

    def test_constant_slice_inside_capacity_is_accepted(self):
        for offset, length in (("0", "8"), ("5", "3"), ("8", "0"), ("0", "0")):
            source = buffer_source(f'<print value="s" offset="{offset}" '
                                   f'length="{length}"/>')
            with self.subTest(offset=offset, length=length):
                self.assertTrue(diagnostics.check(source, target="linux",
                                                  file="offset.html")["ok"])
                lower(source, target="linux")
                compile_html(source, target="linux")

    def test_offset_without_length_is_refused(self):
        for body in ('<print value="s" offset="1"/>',
                     '<print value="s" offset="1" newline="false"/>',
                     '<print offset="1">hi</print>',
                     '<print newline="false" offset="1">hi</print>'):
            source = buffer_source(body)
            with self.subTest(body=body):
                self.assertRejected(source, NO_OFFSET_LENGTH, "HK102_ATTRS")

    def test_offset_on_a_numeric_print_is_refused(self):
        source = program('<print value="3" offset="1"/>')
        self.assertRejected(source, NO_OFFSET_LENGTH, "HK102_ATTRS")
        # With length= the value= must still name a bytes buffer.
        source = program('<print value="3" offset="1" length="1"/>')
        self.assertRejected(
            source,
            "<print length=...> needs the name of a declared bytes buffer in value= "
            "(got '3')",
            "HK202_TYPE")

    def test_offset_operand_must_be_unsigned_or_a_non_negative_literal(self):
        functions = ('<function name="bf" params="a:u64" returns="bool">'
                     '<return value="a == 1"/></function>')
        declarations = ('<let name="s" type="bytes" length="4" text="abcd"/>'
                        '<let name="b" type="bool" value="1 == 1"/>'
                        '<let name="i" type="i64" value="1"/>')
        for operand in ("true", "b", "bf(1)", "i", "-1"):
            source = program(f'{declarations}<print value="s" offset="{operand}" '
                             'length="1"/><halt/>', functions=functions)
            with self.subTest(operand=operand):
                self.assertRejected(source, OFFSET_TYPE_ERROR, "HK202_TYPE")

    def test_bytes_offset_is_linux_only(self):
        source = buffer_source('<print value="s" offset="1" length="2"/>')
        report = diagnostics.check(source, target="kernel", file="offset.html")
        self.assertFalse(report["ok"])
        self.assertEqual(report["diagnostics"][0]["code"], "HK211_TARGET")
        with self.assertRaisesRegex(CompileError, "bytes is only supported on the Linux"):
            native_x86.compile_kernel_source(source)

    def test_bytes_offset_inside_a_function_is_allowed(self):
        functions = ('<function name="tail" params="b:bytes" returns="u64">'
                     '<print value="b" offset="2" length="3"/>'
                     '<return value="b[0]"/></function>')
        source = program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                         '<print value="tail(s)"/><halt/>', functions=functions)
        report = diagnostics.check(source, target="linux", file="offset.html")
        self.assertTrue(report["ok"], report)


class IRAndGeneratedCTests(unittest.TestCase):
    """IR shape, bounds rules and the generated C text (no gcc needed)."""

    def prints(self, source: str) -> list[PrintBytesIR]:
        ir = lower(source, target="linux")
        return [statement for statement in ir.statements()
                if isinstance(statement, PrintBytesIR)]

    def test_ir_shape_and_bounds_rules(self):
        constant = self.prints(buffer_source(
            '<print value="s" offset="2" length="3"/>'))[0]
        self.assertIsNotNone(constant.offset)
        self.assertEqual(constant.bounds, BoundsRule.STATIC_IN_RANGE)
        plain = self.prints(buffer_source('<print value="s" length="3"/>'))[0]
        self.assertIsNone(plain.offset)
        self.assertEqual(plain.bounds, BoundsRule.STATIC_IN_RANGE)
        dynamic = self.prints(program(
            '<let name="s" type="bytes" length="8" text="abcdefgh"/>'
            '<input name="k" type="u64"/>'
            '<print value="s" offset="k" length="3"/><halt/>'))[0]
        self.assertIsNotNone(dynamic.offset)
        self.assertEqual(dynamic.bounds, BoundsRule.RUNTIME_CHECKED)
        ir = lower(program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                           '<input name="k" type="u64"/>'
                           '<print value="s" offset="k" length="3"/><halt/>'),
                   target="linux")
        self.assertTrue(any(isinstance(expr, VarIR) and expr.binding.name == "k"
                            for expr in ir.expressions()))

    def test_generated_c_guards_and_indexes_the_slice(self):
        sliced = compile_html(buffer_source(
            '<print value="s" offset="2" length="3" newline="false"/>'),
            target="linux")
        self.assertIn("static inline uint64_t htmlk_checked_slice(", sliced)
        self.assertIn("htmlk_offset = (uint64_t)(", sliced)
        self.assertIn("htmlk_checked_slice(htmlk_offset, ", sliced)
        self.assertIn("outb(htmlk_v_s[htmlk_offset + htmlk_byte])", sliced)
        plain = compile_html(buffer_source(
            '<print value="s" length="3" newline="false"/>'), target="linux")
        self.assertNotIn("htmlk_checked_slice", plain)
        self.assertNotIn("htmlk_offset", plain)
        self.assertIn("outb(htmlk_v_s[htmlk_byte])", plain)

    def test_generated_c_function_reference_slice(self):
        functions = ('<function name="tail" params="b:bytes" returns="u64">'
                     '<print value="b" offset="2" length="3" newline="false"/>'
                     '<return value="b[0]"/></function>')
        source = program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                         '<print value="tail(s)"/><halt/>', functions=functions)
        text = compile_html(source, target="linux")
        self.assertIn("static inline uint64_t htmlk_checked_slice(", text)
        self.assertIn("htmlk_checked_slice(htmlk_offset, ", text)
        self.assertIn("htmlk_v_b.len", text)
        self.assertIn("outb(htmlk_v_b.data[htmlk_offset + htmlk_byte])", text)

    def test_describe_publishes_the_offset_attribute(self):
        schema = diagnostics.describe()
        self.assertIn("offset", schema["capabilities"]["print"]["attributes"])
        self.assertEqual(schema["tags"]["print"]["attributes"],
                         ["length", "newline", "offset", "stream", "value"])

if __name__ == "__main__":
    unittest.main()
