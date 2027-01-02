"""Linux target: <read into="buf" count="n" arg="k"/> argv string input.

``<read>`` with ``arg="k"`` copies the raw bytes of the 1-based command-line
argument ``argv[k]`` (without the terminating NUL) into a pre-declared
``bytes`` buffer and stores the byte count in a pre-declared ``u64`` variable.
A missing ``argv[k]`` exits 67 with ``HTMLK_INPUT_ERROR: MISSING_ARG`` and an
argument longer than the buffer capacity exits 67 with
``HTMLK_INPUT_ERROR: OUT_OF_RANGE``; both flush buffered stdout first. Every
outcome must be byte-identical between generated C (GCC) and the direct
x86-64 backend (N2), for local buffers and ``bytes`` reference parameters.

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
from compiler.ir import BytesType, ReadIR, Type, lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402

EXAMPLES = ROOT / "examples"
EXAMPLE = EXAMPLES / "read-arg-upper.html"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MISSING_MARKER = b"HTMLK_INPUT_ERROR: MISSING_ARG\n"
RANGE_MARKER = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, argv: tuple[str, ...] = (),
               stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary), *argv], input=stdin, capture_output=True,
                          timeout=20, check=False)


def run_c(source: str, work: Path, argv: tuple[str, ...] = (),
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
    return subprocess.run([str(binary), *argv], input=stdin, capture_output=True,
                          timeout=20, check=False)


def assert_same(test: unittest.TestCase, observed: subprocess.CompletedProcess,
                code: int, stdout: bytes, stderr: bytes) -> None:
    test.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                     (code, stdout, stderr))


def arg_program(capacity: int, index: int = 1) -> str:
    """Read argv[index] into a local buffer, print count then raw bytes."""
    return program(
        f'<let name="buf" type="bytes" length="{capacity}"/>'
        '<let name="n" type="u64" value="0"/>'
        f'<read into="buf" count="n" arg="{index}"/>'
        '<print value="n"/>'
        '<print value="buf" length="n" newline="false"/>'
        "<halt/>")


class ExampleTests(unittest.TestCase):
    """examples/read-arg-upper.html copies argv[1], uppercases ASCII, prints."""

    CASES = (
        (("hello",), 0, b"HELLO\n", b""),
        (("hello world",), 0, b"HELLO WORLD\n", b""),
        (("aBc123!",), 0, b"ABC123!\n", b""),
        (("",), 0, b"\n", b""),
        (("caf\u00e9",), 0, "CAF\u00e9\n".encode(), b""),
        (("a" * 64,), 0, b"A" * 64 + b"\n", b""),
        (("a" * 65,), 67, b"", RANGE_MARKER),
        ((), 67, b"", MISSING_MARKER),
    )

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_direct_backend_runs_the_example(self):
        source = EXAMPLE.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-read-arg-example-") as directory:
            work = Path(directory)
            for argv, code, stdout, stderr in self.CASES:
                with self.subTest(argv=argv):
                    assert_same(self, run_native(source, work, argv), code, stdout, stderr)

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_generated_c_matches_the_direct_backend(self):
        source = EXAMPLE.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-read-arg-example-c-") as directory:
            work = Path(directory)
            for argv, _code, _stdout, _stderr in self.CASES:
                with self.subTest(argv=argv):
                    native = run_native(source, work, argv)
                    oracle = run_c(source, work, argv)
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (oracle.returncode, oracle.stdout, oracle.stderr))


class DirectBackendTests(unittest.TestCase):
    """Every required outcome on the direct backend, byte for byte."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_ascii_empty_utf8_and_exact_capacity(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-read-arg-") as directory:
            work = Path(directory)
            cases = (
                (arg_program(8), ("hello",), 0, b"5\nhello", b""),
                (arg_program(8), ("",), 0, b"0\n", b""),
                (arg_program(16), ("\ud55c\uae00",), 0,
                 "6\n\ud55c\uae00".encode(), b""),
                (arg_program(8), ("abcdefgh",), 0, b"8\nabcdefgh", b""),
                (arg_program(8), ("a b\tc",), 0, b"5\na b\tc", b""),
                (arg_program(8), ("abcdefghi",), 67, b"", RANGE_MARKER),
            )
            for source, argv, code, stdout, stderr in cases:
                with self.subTest(argv=argv):
                    assert_same(self, run_native(source, work, argv), code, stdout, stderr)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_missing_argument_and_index_bounds(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-read-arg-") as directory:
            work = Path(directory)
            source = arg_program(8)
            assert_same(self, run_native(source, work, ()), 67, b"", MISSING_MARKER)
            assert_same(self, run_native(source, work, ("only",)), 0, b"4\nonly", b"")
            two = arg_program(16, index=2)
            assert_same(self, run_native(two, work, ("first", "second")), 0,
                        b"6\nsecond", b"")
            assert_same(self, run_native(two, work, ("first",)), 67, b"", MISSING_MARKER)
            huge = arg_program(8, index=2147483647)
            assert_same(self, run_native(huge, work, ("a", "b")), 67, b"", MISSING_MARKER)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_empty_argument_leaves_buffer_untouched_and_stores_zero(self):
        source = program(
            '<let name="buf" type="bytes" length="2" text="xy"/>'
            '<let name="n" type="u64" value="7"/>'
            '<read into="buf" count="n" arg="1"/>'
            '<print value="n"/><print value="buf[0]"/><print value="buf[1]"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-read-empty-") as directory:
            work = Path(directory)
            observed = run_native(source, work, ("",))
            assert_same(self, observed, 0, b"0\n120\n121\n", b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_stdout_is_flushed_before_an_error_marker(self):
        source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="0"/>'
            '<print newline="false">before</print>'
            '<read into="buf" count="n" arg="1"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-read-flush-") as directory:
            work = Path(directory)
            assert_same(self, run_native(source, work, ()), 67, b"before", MISSING_MARKER)
            assert_same(self, run_native(source, work, ("12345",)), 67, b"before",
                        RANGE_MARKER)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_bytes_reference_parameter_uses_the_caller_capacity(self):
        functions = (
            '<function name="copy" params="buf:bytes" returns="u64">'
            '<let name="n" type="u64" value="0"/>'
            '<read into="buf" count="n" arg="1"/>'
            '<return value="n"/></function>')
        source = program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="got" type="u64" value="copy(buf)"/>'
            '<print value="got"/>'
            '<print value="buf" length="got" newline="false"/><halt/>', functions)
        with tempfile.TemporaryDirectory(prefix="htmlk-read-ref-") as directory:
            work = Path(directory)
            assert_same(self, run_native(source, work, ("hello",)), 0, b"5\nhello", b"")
            assert_same(self, run_native(source, work, ("",)), 0, b"0\n", b"")
            assert_same(self, run_native(source, work, ("12345678",)), 0,
                        b"8\n12345678", b"")
            assert_same(self, run_native(source, work, ("123456789",)), 67, b"",
                        RANGE_MARKER)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_local_buffer_and_read_inside_a_function(self):
        functions = (
            '<function name="show" params="" returns="u64">'
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="buf" count="n" arg="2"/>'
            '<print value="buf" length="n"/>'
            '<return value="n"/></function>')
        source = program(
            '<let name="got" type="u64" value="show()"/>'
            '<print value="got"/><halt/>', functions)
        with tempfile.TemporaryDirectory(prefix="htmlk-read-fn-") as directory:
            work = Path(directory)
            assert_same(self, run_native(source, work, ("skip", "inside")), 0,
                        b"inside\n6\n", b"")
            assert_same(self, run_native(source, work, ("skip",)), 67, b"",
                        MISSING_MARKER)
            assert_same(self, run_native(source, work, ("skip", "123456789")), 67,
                        b"", RANGE_MARKER)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_read_arg_in_branch_and_loop(self):
        source = program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="total" type="u64" value="0"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 2">'
            '<read into="buf" count="n" arg="1"/>'
            '<set name="total" value="total + n"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="total"/>'
            '<print value="buf" length="n"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-read-loop-") as directory:
            work = Path(directory)
            assert_same(self, run_native(source, work, ("abc",)), 0, b"6\nabc\n", b"")


class DifferentialTests(unittest.TestCase):
    """Generated C (GCC) and the direct x86-64 backend agree on every outcome."""

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_local_and_ref_cases(self):
        functions = (
            '<function name="copy" params="buf:bytes" returns="u64">'
            '<let name="n" type="u64" value="0"/>'
            '<read into="buf" count="n" arg="1"/>'
            '<return value="n"/></function>')
        ref_source = program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="got" type="u64" value="copy(buf)"/>'
            '<print value="got"/>'
            '<print value="buf" length="got" newline="false"/><halt/>', functions)
        sources = (arg_program(8), arg_program(16, index=2), ref_source)
        argvs = ((), ("hello",), ("",), ("\ud55c\uae00",), ("abcdefgh",),
                 ("abcdefghi",), ("a", "b"), ("first", "second"))
        with tempfile.TemporaryDirectory(prefix="htmlk-read-arg-diff-") as directory:
            work = Path(directory)
            for source in sources:
                for argv in argvs:
                    with self.subTest(source=sources.index(source), argv=argv):
                        native = run_native(source, work, argv)
                        oracle = run_c(source, work, argv)
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_flush_and_function_cases(self):
        source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="0"/>'
            '<print newline="false">before</print>'
            '<read into="buf" count="n" arg="1"/><halt/>')
        functions = (
            '<function name="copy" params="buf:bytes" returns="u64">'
            '<let name="n" type="u64" value="0"/>'
            '<read into="buf" count="n" arg="1"/>'
            '<return value="n"/></function>')
        ref_source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="got" type="u64" value="copy(buf)"/>'
            '<print value="got"/>'
            '<print value="buf" length="got" newline="false"/><halt/>', functions)
        with tempfile.TemporaryDirectory(prefix="htmlk-read-arg-diff2-") as directory:
            work = Path(directory)
            for case, argv in ((source, ()), (source, ("12345",)),
                               (source, ("ok",)), (ref_source, ("abcd",)),
                               (ref_source, ("abcde",)), (ref_source, ())):
                with self.subTest(argv=argv):
                    native = run_native(case, work, argv)
                    oracle = run_c(case, work, argv)
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (oracle.returncode, oracle.stdout, oracle.stderr))


class IRLoweringTests(unittest.TestCase):
    def test_ir_carries_read_arg_with_typed_targets(self):
        source = program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="buf" count="n" arg="2"/>'
            '<print value="buf" length="n"/><halt/>')
        ir = lower(source, target="linux")
        reads = [statement for statement in ir.statements()
                 if isinstance(statement, ReadIR)]
        self.assertEqual(len(reads), 1)
        read = reads[0]
        self.assertIsInstance(read.buffer.type, BytesType)
        self.assertEqual(read.buffer.type.length, 8)
        self.assertEqual(read.count.type, Type.U64)
        self.assertIsNone(read.mode)
        self.assertIsNone(read.eof)
        self.assertEqual(read.arg, 2)
        self.assertTrue(diagnostics.check(source, target="linux", file="r.html")["ok"])
        self.assertIn("htmlk_read_arg(UINT64_C(2),",
                      compile_html(source, target="linux"))

    def test_c_generation_uses_argc_argv_main_only_when_argv_is_read(self):
        source = arg_program(8)
        generated = compile_html(source, target="linux")
        self.assertIn("int main(int argc, char **argv)", generated)
        self.assertIn("htmlk_argc = argc;", generated)
        self.assertIn("htmlk_argv = argv;", generated)
        self.assertIn("htmlk_read_arg(", generated)
        plain = program('<print value="1"/><halt/>')
        self.assertNotIn("htmlk_read_arg", compile_html(plain, target="linux"))


class RejectionTests(unittest.TestCase):
    def test_arg_literal_errors_are_rejected_at_compile_time(self):
        for arg in ("0", "-1", "1 + 1", "x", "01", "2147483648", "", "+1", " 1"):
            with self.subTest(arg=arg):
                source = program(
                    f'<let name="buf" type="bytes" length="8"/>'
                    '<let name="n" type="u64" value="0"/>'
                    f'<read into="buf" count="n" arg="{arg}"/><print value="n"/><halt/>')
                report = diagnostics.check(source, target="linux", file="arg.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK102_ATTRS", diagnostic)
                self.assertIn("<read> arg must be", diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                for build in (lambda: compile_html(source, target="linux"),
                              lambda: lower(source, target="linux")):
                    with self.assertRaisesRegex(CompileError, "<read> arg must be"):
                        build()

    def test_arg_combined_with_mode_or_eof_is_rejected(self):
        cases = (
            ('<read into="buf" count="n" arg="1" mode="line"/>',
             "arg= reads argv[k] directly and cannot be combined with mode="),
            ('<read into="buf" count="n" mode="line" arg="1"/>',
             "arg= reads argv[k] directly and cannot be combined with mode="),
            ('<read into="buf" count="n" arg="1" eof="done"/>',
             "arg= reads argv[k] directly and cannot be combined with eof="),
            ('<read into="buf" count="n" arg="1" mode="word" eof="done"/>',
             "arg= reads argv[k] directly and cannot be combined with mode="),
        )
        for element, fragment in cases:
            with self.subTest(element=element):
                source = program(
                    '<let name="buf" type="bytes" length="8"/>'
                    '<let name="n" type="u64" value="0"/>'
                    '<let name="done" type="bool" value="false"/>'
                    f'{element}<print value="n"/><halt/>')
                report = diagnostics.check(source, target="linux", file="combo.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK102_ATTRS", diagnostic)
                self.assertIn(fragment, diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                for build in (lambda: compile_html(source, target="linux"),
                              lambda: lower(source, target="linux")):
                    with self.assertRaisesRegex(CompileError, re.escape(fragment)):
                        build()

    def test_missing_mode_or_arg_is_rejected(self):
        source = program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="buf" count="n"/><print value="n"/><halt/>')
        report = diagnostics.check(source, target="linux", file="need.html")
        self.assertFalse(report["ok"])
        diagnostic = report["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK102_ATTRS", diagnostic)
        self.assertIn('<read> needs mode="line|word|bytes" or arg="k"', diagnostic["message"])
        self.assertTrue(diagnostic["hint"])
        for build in (lambda: compile_html(source, target="linux"),
                      lambda: lower(source, target="linux")):
            with self.assertRaisesRegex(CompileError, re.escape('<read> needs mode=')):
                build()

    def test_arg_read_is_refused_on_kernel_and_user_targets(self):
        # Plain numeric bindings keep the <read> target refusal the first error.
        kernel_source = ('<kernel arch="x86_64"><onboot>'
                         '<let name="buf" value="0"/>'
                         '<let name="n" value="0"/>'
                         '<read into="buf" count="n" arg="1"/><halt/></onboot></kernel>')
        user_source = program(
            '<let name="buf" value="0"/>'
            '<let name="n" value="0"/>'
            '<read into="buf" count="n" arg="1"/>'
            '<print value="n"/><halt/>')
        for target, source in (("kernel", kernel_source), ("user", user_source)):
            with self.subTest(target=target):
                report = diagnostics.check(source, target=target, file="arg.html")
                self.assertFalse(report["ok"])
                self.assertEqual(report["diagnostics"][0]["code"], "HK211_TARGET")
                self.assertIn("only supported on the Linux target",
                              report["diagnostics"][0]["message"])
                self.assertTrue(report["diagnostics"][0]["hint"])
                with self.assertRaisesRegex(CompileError,
                                            "only supported on the Linux target"):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            "only supported on the Linux target"):
                    lower(source, target=target)

    def test_target_rules_for_names_still_apply_with_arg(self):
        cases = (
            ('<let name="n" type="u64" value="0"/>'
             '<read into="buf" count="n" arg="1"/><print value="n"/>',
             "<read> into= names 'buf', which is not declared here",
             "HK202_TYPE"),
            ('<let name="n" type="u64" value="0"/>'
             '<read into="n" count="n" arg="1"/><print value="n"/>',
             "<read> into= must name a declared bytes buffer; 'n' is u64, not a bytes buffer",
             "HK202_TYPE"),
            ('<let name="buf" type="bytes" length="4"/>'
             '<read into="buf" count="n" arg="1"/><print value="buf[0]"/>',
             "<read> count= names 'n', which is not declared here",
             "HK202_TYPE"),
            ('<let name="buf" type="bytes" length="4"/>'
             '<let name="n" type="u32" value="0"/>'
             '<read into="buf" count="n" arg="1"/><print value="n"/>',
             "<read> count= must name a declared u64 variable; 'n' is u32, not u64",
             "HK202_TYPE"),
            ('<let name="n" type="u64" value="0"/>'
             '<read count="n" arg="1"/><print value="n"/>',
             "invalid attributes on <read>; unknown=[], missing=['into']",
             "HK102_ATTRS"),
            ('<let name="buf" type="bytes" length="4"/>'
             '<read into="buf" arg="1"/><print value="buf[0]"/>',
             "invalid attributes on <read>; unknown=[], missing=['count']",
             "HK102_ATTRS"),
        )
        for body, fragment, code in cases:
            with self.subTest(fragment=fragment):
                source = program(body + "<halt/>")
                report = diagnostics.check(source, target="linux", file="names.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], code, diagnostic)
                self.assertIn(fragment, diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                for build in (lambda: compile_html(source, target="linux"),
                              lambda: lower(source, target="linux")):
                    with self.assertRaisesRegex(CompileError, re.escape(fragment)):
                        build()


if __name__ == "__main__":
    unittest.main()
