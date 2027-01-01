"""Linux target: the fixed-length ``bytes`` value type.

``<let name="s" type="bytes" length="N"/>`` declares a zero-initialised,
stack-allocated byte buffer on the Linux target only. ``s[i]`` reads one
unsigned byte (0..255, typed u64); ``<store name="s" index="i" value="v"/>``
writes a runtime u64 value's low 8 bits (v mod 256), while a literal value=
outside 0..255 is refused at compile time; ``<print value="s" length="n"/>``
writes n raw bytes. Out-of-range indexes and lengths share the array bounds
contract: stderr ``HTMLK_ARRAY_BOUNDS\\n`` and exit code 66, byte-identical in
generated C (GCC) and the direct x86-64 backend (N2).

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
    ArrayDeclIR, ArrayLoadIR, BytesType, PrintBytesIR, StoreIR, lower,
)
from compiler.language import CompileError  # noqa: E402

EXAMPLES = ROOT / "examples"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
BYTES_EXAMPLE = EXAMPLES / "bytes-buffer.html"
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path) -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], capture_output=True, timeout=20, check=False)


def run_c(source: str, work: Path) -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary)], capture_output=True, timeout=20, check=False)


def same(test: unittest.TestCase, observed: subprocess.CompletedProcess,
         expected_code: int, expected_stdout: bytes, expected_stderr: bytes) -> None:
    test.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                     (expected_code, expected_stdout, expected_stderr))


class ExampleTests(unittest.TestCase):
    """examples/bytes-buffer.html: fill, transform in loops, print raw."""

    EXPECTED = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ\n65\n"

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_direct_backend_runs_the_example(self):
        source = BYTES_EXAMPLE.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-example-") as directory:
            same(self, run_native(source, Path(directory)), 0, self.EXPECTED, b"")

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_generated_c_matches_the_direct_backend(self):
        source = BYTES_EXAMPLE.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-example-c-") as directory:
            work = Path(directory)
            native = run_native(source, work)
            oracle = run_c(source, work)
            same(self, native, 0, self.EXPECTED, b"")
            self.assertEqual(
                (native.returncode, native.stdout, native.stderr),
                (oracle.returncode, oracle.stdout, oracle.stderr))


class SemanticsTests(unittest.TestCase):
    """Reads, writes, masking, loops, branches and raw output."""

    EDGE_VALUES = (0, 65, 127, 128, 255, 256, 511, 767)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Each value is bound to a u64 variable first, so the store writes a
        # runtime value (low 8 bits kept) instead of a literal (0..255 only).
        self.edge_source = program(
            '<let name="b" type="bytes" length="8"/>'
            + "".join(f'<let name="v{i}" type="u64" value="{v}"/>'
                      f'<store name="b" index="{i}" value="v{i}"/>'
                      for i, v in enumerate(self.EDGE_VALUES))
            + "".join(f'<print value="b[{i}]"/>' for i in range(len(self.EDGE_VALUES)))
            + '<print value="b[0] + b[1]"/>'
            + "<halt/>")
        # Values are truncated to the low 8 bits on store and read as u64.
        self.edge_stdout = b"".join(f"{v & 0xFF}\n".encode() for v in self.EDGE_VALUES) \
            + b"65\n"

    def test_literal_store_outside_0_to_255_is_a_compile_error(self):
        """A literal value= is checked; only runtime values truncate."""
        for literal, shown in (("300", "300"), ("256", "256"),
                               ("255 + 1", "256"),
                               ("-1", "18446744073709551615")):
            source = program('<let name="b" type="bytes" length="4"/>'
                             f'<store name="b" index="0" value="{literal}"/>'
                             "<print>ok</print><halt/>")
            expected = f"bytes store literal value must be in 0..255 (got {shown})"
            with self.subTest(literal=literal):
                with self.assertRaisesRegex(CompileError, re.escape(expected)):
                    compile_html(source, target="linux")
                with self.assertRaisesRegex(CompileError, re.escape(expected)):
                    lower(source, target="linux")
                report = diagnostics.check(source, target="linux", file="bytes.html")
                self.assertFalse(report["ok"])
                self.assertEqual(report["diagnostics"][0]["code"], "HK301_BOUNDS")
                self.assertIn(expected, report["diagnostics"][0]["message"])
                self.assertTrue(report["diagnostics"][0]["hint"])
        for literal in ("0", "65", "255"):
            source = program('<let name="b" type="bytes" length="4"/>'
                             f'<store name="b" index="0" value="{literal}"/>'
                             f'<print value="b[0]"/><halt/>')
            with self.subTest(literal=literal):
                compile_html(source, target="linux")
                lower(source, target="linux")

    def test_sign_folded_literal_store_keeps_the_0_to_255_range_check(self):
        """A literal-only unary sign chain cannot bypass the bytes range check."""
        def store_source(literal: str) -> str:
            return program('<let name="b" type="bytes" length="4"/>'
                           f'<store name="b" index="0" value="{literal}"/>'
                           '<print value="b[0]"/><halt/>')

        rejected = {
            "-(-256)": "256", "--256": "256", "-(-256) + 0": "256",
            "-(+(-256))": "256", "+( -(-256) )": "256",
            "-(-1) + 256": "257", "+(256)": "256", "+(-1)": "18446744073709551615",
            "-(-(-1))": "18446744073709551615",
            "-(-(-256))": "18446744073709551360",
            "-(-9223372036854775808)": "9223372036854775808",
            "-(-18446744073709551615)": "18446744073709551615",
            "-(-256) * 1": "256",
        }
        for literal, shown in rejected.items():
            expected = f"bytes store literal value must be in 0..255 (got {shown})"
            with self.subTest(literal=literal):
                messages = []
                for run in (lambda: compile_html(store_source(literal), target="linux"),
                            lambda: lower(store_source(literal), target="linux")):
                    with self.assertRaises(CompileError) as caught:
                        run()
                    messages.append(str(caught.exception))
                self.assertEqual(messages[0], messages[1])
                self.assertIn(expected, messages[0])
                report = diagnostics.check(store_source(literal), target="linux",
                                           file="bytes.html")
                self.assertFalse(report["ok"])
                self.assertEqual(report["diagnostics"][0]["code"], "HK301_BOUNDS")
                self.assertIn(expected, report["diagnostics"][0]["message"])
                self.assertTrue(report["diagnostics"][0]["hint"])

        accepted = {
            "-(-255)": "255", "--255": "255", "-(-(-0))": "0",
            "+(-(-1))": "1", "-(-255) - 1": None, "-(-1) + 254": None,
        }
        for literal, emitted in accepted.items():
            with self.subTest(literal=literal):
                code = compile_html(store_source(literal), target="linux")
                lower(store_source(literal), target="linux")
                if emitted is not None:
                    self.assertIn(f"(unsigned char)(UINT64_C({emitted}))", code)

        # A sign-folded constant still outside u64 keeps the literal range error
        # on both frontends instead of becoming a bytes range message.
        messages = []
        for run in (lambda: compile_html(
                        store_source("-(-18446744073709551616)"), target="linux"),
                    lambda: lower(
                        store_source("-(-18446744073709551616)"), target="linux")):
            with self.assertRaises(CompileError) as caught:
                run()
            messages.append(str(caught.exception))
        self.assertEqual(messages[0], messages[1])
        self.assertIn("integer literal", messages[0])
        self.assertIn("outside u64 range", messages[0])

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_edge_values_are_truncated_and_zero_extended(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-edge-") as directory:
            same(self, run_native(self.edge_source, Path(directory)),
                 0, self.edge_stdout, b"")

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_edge_values(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-edge-diff-") as directory:
            work = Path(directory)
            native = run_native(self.edge_source, work)
            oracle = run_c(self.edge_source, work)
            same(self, native, 0, self.edge_stdout, b"")
            self.assertEqual(
                (native.returncode, native.stdout, native.stderr),
                (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_loop_branch_function_and_scope_that_program(self):
        source = program(
            '<let name="buf" type="bytes" length="16"/>'
            '<for name="i" from="0" to="7">'
            '<store name="buf" index="i" value="48 + i"/>'
            '</for>'
            '<let name="k" type="u64" value="0"/>'
            '<while test="k &lt; 8">'
            '<if test="buf[k] == 53">'
            '<store name="buf" index="k" value="42"/>'
            '</if>'
            '<set name="k" value="k + 1"/>'
            '</while>'
            '<let name="sum" type="u64" value="0"/>'
            '<repeat times="2">'
            '<let name="local" type="bytes" length="2"/>'
            '<store name="local" index="0" value="1"/>'
            '<store name="local" index="1" value="2"/>'
            '<set name="sum" value="sum + local[0] + local[1]"/>'
            '</repeat>'
            '<print value="buf" length="8" newline="false"/>'
            '<print value="sum"/>'
            '<print value="fill()"/>'
            '<halt/>',
            functions=(
                '<function name="fill" params="" returns="u64">'
                '<let name="tmp" type="bytes" length="4"/>'
                '<store name="tmp" index="3" value="255"/>'
                '<return value="tmp[3]"/>'
                '</function>'))
        expected = b"01234*67" + b"6\n255\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-loop-") as directory:
            work = Path(directory)
            native = run_native(source, work)
            same(self, native, 0, expected, b"")
            if GCC:
                oracle = run_c(source, work)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_raw_output_includes_nul_and_high_bytes_and_zero_length(self):
        body = ('<let name="b" type="bytes" length="4"/>'
                '<store name="b" index="0" value="0"/>'
                '<store name="b" index="1" value="255"/>'
                '<store name="b" index="2" value="65"/>'
                '<store name="b" index="3" value="128"/>'
                '<let name="n" type="u64" value="4"/>'
                '<let name="z" type="u32" value="0"/>'
                '<print value="b" length="n" newline="false"/>'
                '<print value="b" length="z" newline="false"/>'
                '<print value="b" length="1" newline="false"/>')
        expected = b"\x00\xffA\x80\x00"
        source = program(body + "<halt/>")
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-raw-") as directory:
            work = Path(directory)
            native = run_native(source, work)
            same(self, native, 0, expected, b"")
            if GCC:
                oracle = run_c(source, work)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_u32_index_and_capacity_length(self):
        source = program(
            '<let name="b" type="bytes" length="3"/>'
            '<let name="i" type="u32" value="2"/>'
            '<store name="b" index="i" value="90"/>'
            '<print value="b[i]"/>'
            '<print value="b" length="3" newline="false"/>'
            '<halt/>')
        expected = b"90\n\x00\x00Z"
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-u32-") as directory:
            work = Path(directory)
            native = run_native(source, work)
            same(self, native, 0, expected, b"")
            if GCC:
                oracle = run_c(source, work)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))


class BoundsTests(unittest.TestCase):
    """The shared exit 66 + HTMLK_ARRAY_BOUNDS contract and compile refusals."""

    FAULTS = {
        "read-at-length": program(
            '<let name="b" type="bytes" length="4"/>'
            '<let name="i" type="u64" value="4"/>'
            '<print value="b[i]"/><halt/>'),
        "write-at-length": program(
            '<let name="b" type="bytes" length="4"/>'
            '<let name="i" type="u64" value="4"/>'
            '<store name="b" index="i" value="65"/><print>ok</print><halt/>'),
        "read-at-u64-max": program(
            '<let name="b" type="bytes" length="4"/>'
            '<let name="i" type="u64" value="18446744073709551615"/>'
            '<print value="b[i]"/><halt/>'),
        "write-at-u64-max": program(
            '<let name="b" type="bytes" length="4"/>'
            '<let name="i" type="u64" value="18446744073709551615"/>'
            '<store name="b" index="i" value="65"/><print>ok</print><halt/>'),
        "print-count-above-capacity": program(
            '<let name="b" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="5"/>'
            '<print value="b" length="n" newline="false"/><halt/>'),
    }

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_runtime_bounds_faults_exit_66_on_the_direct_backend(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-fault-") as directory:
            work = Path(directory)
            for name, source in self.FAULTS.items():
                with self.subTest(case=name):
                    same(self, run_native(source, work), 66, b"", BOUNDS_MARKER)

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_every_bounds_fault(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-fault-diff-") as directory:
            work = Path(directory)
            for name, source in self.FAULTS.items():
                with self.subTest(case=name):
                    native = run_native(source, work)
                    oracle = run_c(source, work)
                    same(self, oracle, 66, b"", BOUNDS_MARKER)
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_literal_and_signed_index_or_length_refusals_are_compile_time(self):
        cases = [
            ('<let name="b" type="bytes" length="4"/><print value="b[4]"/>',
             'bytes index 4 out of bounds for length 4 (valid indexes are 0..3)'),
            ('<let name="b" type="bytes" length="4"/>'
             '<store name="b" index="9" value="1"/><print>ok</print>',
             'bytes index 9 out of bounds for length 4 (valid indexes are 0..3)'),
            ('<let name="b" type="bytes" length="4"/><print value="b[-1]"/>',
             'bytes index -1 out of bounds for length 4 (valid indexes are 0..3)'),
            ('<let name="b" type="bytes" length="4"/>'
             '<let name="f" type="bool" value="1 == 1"/><print value="b[f]"/>',
             'bytes index must be u32/u64/i32/i64 or an integer literal'),
            ('<let name="b" type="bytes" length="4"/><print value="b" length="5"/>',
             'bytes length 5 out of bounds for length 4 (valid lengths are 0..4)'),
            ('<let name="b" type="bytes" length="4"/><print value="b" length="-1"/>',
             'bytes length must be u32/u64 or a non-negative integer literal'),
            ('<let name="b" type="bytes" length="4"/>'
             '<let name="n" type="i64" value="1"/><print value="b" length="n" newline="false"/>',
             'bytes length must be u32/u64 or a non-negative integer literal'),
        ]
        for body, expected in cases:
            source = program(body + "<halt/>")
            with self.subTest(expected=expected[:40]):
                with self.assertRaisesRegex(CompileError, expected.replace("[", r"\[")
                                                              .replace("]", r"\]")
                                                              .replace("(", r"\(")
                                                              .replace(")", r"\)")):
                    compile_html(source, target="linux")
                with self.assertRaisesRegex(CompileError, expected.replace("[", r"\[")
                                                              .replace("]", r"\]")
                                                              .replace("(", r"\(")
                                                              .replace(")", r"\)")):
                    lower(source, target="linux")


class RefusalTests(unittest.TestCase):
    """Declaration diagnostics and target gating (HK211_TARGET)."""

    def test_declaration_and_operation_refusals(self):
        cases = [
            # name, body, expected message fragment, diagnostics code
            ("missing-length",
             '<let name="s" type="bytes"/><print>ok</print>',
             "bytes buffer requires length=", "HK102_ATTRS"),
            ("missing-name",
             '<let type="bytes" length="4"/><print>ok</print>',
             "missing=['name']", "HK102_ATTRS"),
            ("zero-length",
             '<let name="s" type="bytes" length="0"/><print>ok</print>',
             "bytes length must be a decimal integer between 1 and 65536 (got '0')",
             "HK301_BOUNDS"),
            ("negative-length",
             '<let name="s" type="bytes" length="-1"/><print>ok</print>',
             "bytes length must be a decimal integer between 1 and 65536 (got '-1')",
             "HK301_BOUNDS"),
            ("expression-length",
             '<let name="s" type="bytes" length="4 * 16"/><print>ok</print>',
             "bytes length must be a decimal integer between 1 and 65536 "
             "(got '4 * 16')", "HK301_BOUNDS"),
            ("oversized-length",
             '<let name="s" type="bytes" length="65537"/><print>ok</print>',
             "bytes length must be a decimal integer between 1 and 65536 "
             "(got '65537')", "HK301_BOUNDS"),
            ("value-initializer",
             '<let name="s" type="bytes" length="4" value="65"/><print>ok</print>',
             "a bytes buffer is zero-initialised and takes no value=", "HK102_ATTRS"),
            ("length-without-bytes",
             '<let name="x" length="4" value="1"/><print>ok</print>',
             'length= is only valid with type="bytes"', "HK102_ATTRS"),
            ("html-type-spelling",
             '<let name="s" type="byte" length="4"/><print>ok</print>',
             'length= is only valid with type="bytes"', "HK102_ATTRS"),
            ("bytes-array",
             '<array name="s" type="bytes" length="4"/><print>ok</print>',
             "bytes is not an array element type", "HK202_TYPE"),
            ("bytes-as-number",
             '<let name="s" type="bytes" length="4"/><print value="s"/>',
             "bytes buffer 's' requires an indexed byte", "HK202_TYPE"),
            ("set-bytes-element",
             '<let name="s" type="bytes" length="4"/><set name="s[0]" value="1"/>'
             '<print>ok</print>',
             "bytes buffer 's' holds raw bytes, not a scalar or struct",
             "HK102_ATTRS"),
            ("set-bytes-whole",
             '<let name="s" type="bytes" length="4"/><set name="s" value="1"/>'
             '<print>ok</print>',
             "bytes buffer 's' holds raw bytes, not a scalar or struct",
             "HK102_ATTRS"),
            ("print-without-length",
             '<let name="s" type="bytes" length="4"/><print value="s"/>',
             "bytes buffer 's' requires an indexed byte", "HK202_TYPE"),
            ("print-wrong-value",
             '<let name="s" type="bytes" length="4"/><let name="n" value="2"/>'
             '<print value="n" length="2"/>',
             "needs the name of a declared bytes buffer in value=", "HK202_TYPE"),
            ("print-length-without-value",
             '<let name="s" type="bytes" length="4"/><print length="2">hi</print>',
             "bytes print requires value= naming the buffer", "HK102_ATTRS"),
            ("bytes-field",
             '<struct name="P"><field name="b" type="bytes"/></struct>'
             '<main><print>ok</print></main>',
             "a bytes buffer cannot be a struct field", "HK202_TYPE"),
            ("bytes-return",
             '<function name="f" params="" returns="bytes">'
             '<return value="0"/></function><main><print>ok</print></main>',
             "bytes is not a function return type", "HK202_TYPE"),
        ]
        for name, body, fragment, code in cases:
            if body.startswith("<struct") or body.startswith("<function"):
                source = f"<program>{body}</program>"
            else:
                source = program(body + "<halt/>")
            with self.subTest(case=name):
                report = diagnostics.check(source, target="linux", file="bytes.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], code, diagnostic)
                self.assertIn(fragment, diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                with self.assertRaisesRegex(CompileError, re.escape(fragment.replace("...", ""))):
                    lower(source, target="linux")

    def test_buffer_count_is_bounded_by_the_stack_not_a_small_count(self):
        # Owner decision 2026-12-31: no 16-buffer cap; buffers are charged to
        # the 2 MiB static frame budget instead.
        many = "".join(f'<let name="s{i}" type="bytes" length="1"/>' for i in range(40))
        report = diagnostics.check(program(many + "<print>ok</print><halt/>"),
                                   target="linux", file="bytes.html")
        self.assertTrue(report["ok"], report)
        huge = "".join(f'<let name="s{i}" type="bytes" length="65536"/>' for i in range(40))
        report = diagnostics.check(program(huge + "<print>ok</print><halt/>"),
                                   target="linux", file="bytes.html")
        self.assertFalse(report["ok"])
        self.assertEqual(report["diagnostics"][0]["code"], "HK301_BOUNDS")
        self.assertIn("static frame budget", report["diagnostics"][0]["message"])

    def test_largest_buffer_is_accepted(self):
        source = program('<let name="s" type="bytes" length="65536"/>'
                         '<store name="s" index="65535" value="65"/>'
                         '<print value="s[65535]"/><halt/>')
        generated = compile_html(source, target="linux")
        self.assertIn("uint8_t htmlk_v_s[65536] = {0};", generated)
        self.assertTrue(diagnostics.check(source, target="linux", file="b.html")["ok"])
        self.assertTrue(any(isinstance(statement, ArrayDeclIR)
                            and isinstance(statement.binding.type, BytesType)
                            and statement.binding.type.length == 65536
                            for statement in lower(source, target="linux").entry))

    def test_kernel_and_user_refuse_bytes_with_hk211_target(self):
        declarations = [
            ('<let name="s" type="bytes" length="4"/><print value="s[0]"/>', "let"),
            ('<print value="s" length="1"/>', "print"),
        ]
        for body, kind in declarations:
            for target in ("kernel", "user"):
                with self.subTest(kind=kind, target=target):
                    source = (f'<kernel><onboot>{body}</onboot></kernel>' if target == "kernel"
                              else f"<program><main>{body}<print>ok</print><halt/></main></program>")
                    report = diagnostics.check(source, target=target, file="bytes.html")
                    self.assertFalse(report["ok"])
                    diagnostic = report["diagnostics"][0]
                    self.assertEqual(diagnostic["code"], "HK211_TARGET")
                    self.assertIn("bytes is only supported on the Linux target",
                                  diagnostic["message"])
                    with self.assertRaisesRegex(CompileError,
                                                "bytes is only supported on the Linux target"):
                        compile_html(source, target=target)
                    with self.assertRaisesRegex(CompileError,
                                                "bytes is only supported on the Linux target"):
                        if target == "kernel":
                            native_x86.compile_kernel_source(source)
                        else:
                            native_x86.compile_user_source(source)

    def test_ir_shape_and_agreement_with_the_c_front_half(self):
        source = program('<let name="s" type="bytes" length="8"/>'
                         '<store name="s" index="0" value="65"/>'
                         '<print value="s[0]"/>'
                         '<print value="s" length="1"/><halt/>')
        ir = lower(source, target="linux")
        statements = list(ir.statements())
        declared = [statement for statement in statements
                    if isinstance(statement, ArrayDeclIR)]
        self.assertEqual(len(declared), 1)
        self.assertIsInstance(declared[0].binding.type, BytesType)
        self.assertEqual(declared[0].binding.type.length, 8)
        stores = [statement for statement in statements if isinstance(statement, StoreIR)]
        self.assertEqual(len(stores), 1)
        loads = [expr for expr in ir.expressions() if isinstance(expr, ArrayLoadIR)]
        self.assertEqual(len(loads), 1)
        self.assertEqual(loads[0].type.value, "u64")
        prints = [statement for statement in statements
                  if isinstance(statement, PrintBytesIR)]
        self.assertEqual(len(prints), 1)
        self.assertEqual(prints[0].buffer.id, declared[0].binding.id)
        self.assertTrue(diagnostics.check(source, target="linux", file="b.html")["ok"])


class BytesOperandDiagnosticParityTests(unittest.TestCase):
    """bool/struct operands on a bytes length or index quote the C path's message.

    The generated-C checker classifies the raw expression kind first and
    reports the bytes-specific HK202_TYPE message; ``ir.lower`` gates the same
    root kind, so ``compile_html``/``diagnostics.check`` and the typed IR give
    one message and one hint for the same source.
    """

    FUNCTIONS = (
        '<struct name="P"><field name="x" type="u64"/></struct>'
        '<function name="bf" params="a:u64" returns="bool">'
        '<return value="a == 1"/></function>'
        '<function name="mk" params="a:P" returns="P">'
        '<return value="a"/></function>'
    )
    DECLARATIONS = (
        '<let name="s" type="bytes" length="4" text="ab"/>'
        '<let name="b" type="bool" value="1 == 1"/>'
        '<let name="x" type="u64" value="1"/>'
        '<let name="pv" type="P"/>'
        '<let name="p" type="P" value="pv"/>'
    )
    # bool literal, bool variable, bool-returning call, comparisons and not,
    # whole struct variable and struct-returning call.
    OPERANDS = ("true", "false", "b", "bf(1)", "bf(x)", "1 == 1", "x == 1",
                "not (x == 1)", "p", "mk(pv)")
    CASES = (
        ("length", '<print value="s" length="{operand}"/><print>ok</print>',
         "bytes length must be u32/u64 or a non-negative integer literal",
         'The length= of <print value="s" length="n"/>'),
        ("index", '<store name="s" index="{operand}" value="65"/><print>ok</print>',
         "bytes index must be u32/u64/i32/i64 or an integer literal",
         "A bytes index is a u32/u64/i32/i64 value or an integer literal"),
    )

    def source(self, statement: str) -> str:
        return (f'<program>{self.FUNCTIONS}<main>{self.DECLARATIONS}'
                f'{statement}<halt/></main></program>')

    def test_bool_and_struct_operands_quote_the_same_message_and_hint(self):
        for label, template, message, hint_fragment in self.CASES:
            for operand in self.OPERANDS:
                with self.subTest(label=label, operand=operand):
                    source = self.source(template.format(operand=operand))
                    report = diagnostics.check(source, target="linux", file="bytes.html")
                    self.assertFalse(report["ok"])
                    diagnostic, = report["diagnostics"]
                    self.assertEqual(diagnostic["code"], "HK202_TYPE")
                    self.assertEqual(diagnostic["message"], message)
                    self.assertIn(hint_fragment, diagnostic["hint"])
                    self.assertNotIn("is not a number", diagnostic["hint"])
                    with self.assertRaises(CompileError) as c_error:
                        compile_html(source, target="linux")
                    with self.assertRaises(CompileError) as ir_error:
                        lower(source, target="linux")
                    self.assertEqual(str(ir_error.exception), str(c_error.exception))
                    self.assertEqual(
                        str(ir_error.exception),
                        f'line {diagnostic["line"]}, column {diagnostic["column"]}: '
                        f'{message}')

    def test_accepted_operands_still_build_in_both_front_ends(self):
        statements = (
            '<print value="s" length="x"/><print>ok</print>',
            '<print value="s" length="p.x"/><print>ok</print>',
            '<print value="s" length="u32(2)"/><print>ok</print>',
            '<store name="s" index="x" value="65"/>'
            '<store name="s" index="p.x" value="66"/>'
            '<store name="s" index="-0" value="67"/><print>ok</print>',
            '<let name="i" type="i64" value="1"/>'
            '<store name="s" index="i" value="65"/><print>ok</print>',
        )
        for statement in statements:
            with self.subTest(statement=statement):
                source = self.source(statement)
                compile_html(source, target="linux")
                lower(source, target="linux")
                self.assertTrue(diagnostics.check(source, target="linux",
                                                  file="bytes.html")["ok"])


if __name__ == "__main__":
    unittest.main()
