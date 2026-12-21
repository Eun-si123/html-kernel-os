"""Linux target: optional ok="flag" on <input> for non-fatal parse failures.

``<input name="x" type="u32|u64|i32|i64|bool" [arg="k"] ok="flag"/>`` names a
pre-declared ``bool`` variable. A valid token stores the parsed value in ``x``
and sets ``flag`` true; EOF, MISSING_ARG, INVALID_TOKEN and OUT_OF_RANGE store
``0`` (``false`` for ``bool``) in ``x``, set ``flag`` false, write nothing to
stderr, do not exit 67 and continue execution. Without ``ok=`` the existing
exit-67 contract is unchanged. Non-Linux targets refuse ``<input>`` (with or
without ``ok=``) as ``HK211_TARGET``; an undeclared or non-``bool`` ``ok=``
target is refused like ``<read eof="...">``.

Generated C (GCC) and the direct x86-64 backend (N2) must be byte-identical on
stdout, stderr and exit code for every outcome. GCC-dependent differential
cases skip honestly when no host gcc exists; the direct N2 execution cases run
on any x86-64 Linux host.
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
from compiler.ir import InputIR, Type, lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402

EXAMPLES = ROOT / "examples"
EXAMPLE = EXAMPLES / "input-ok-flag.html"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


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


def number_program(kind: str = "u64", *, arg: str | None = None,
                   initial: str = "true") -> str:
    """Read one token with ok=flag, then print the value and the flag."""
    arg_attr = f' arg="{arg}"' if arg is not None else ""
    return program(
        f'<let name="flag" type="bool" value="{initial}"/>'
        f'<input name="v" type="{kind}"{arg_attr} ok="flag"/>'
        '<print newline="false">v=</print><print value="v"/>'
        '<print newline="false">ok=</print>'
        '<if test="flag"><print>true</print><else><print>false</print></else></if>'
        "<halt/>")


def bool_program(*, arg: str | None = None, initial: str = "true") -> str:
    """bool input with ok=flag: print the flag and the bool value."""
    arg_attr = f' arg="{arg}"' if arg is not None else ""
    return program(
        f'<let name="flag" type="bool" value="{initial}"/>'
        f'<input name="v" type="bool"{arg_attr} ok="flag"/>'
        '<print newline="false">ok=</print>'
        '<if test="flag"><print>true</print><else><print>false</print></else></if>'
        '<print newline="false">v=</print>'
        '<if test="v"><print>true</print><else><print>false</print></else></if>'
        "<halt/>")


class ExampleTests(unittest.TestCase):
    """examples/input-ok-flag.html sums stdin tokens and reads argv[1], both ok=flag."""

    CASES = (
        ((), b"1 2 3\n", b"sum=6\nargv1 missing or invalid\n"),
        (("7",), b"5 6 x 9\n", b"sum=11\nargv1=7\n"),
        (("7",), b"10 20 30 40\n", b"sum=60\nargv1=7\n"),
        (("7",), b"10\n", b"sum=10\nargv1=7\n"),
        (("bad",), b"4 5\n", b"sum=9\nargv1 missing or invalid\n"),
        (("7",), b"", b"sum=0\nargv1=7\n"),
        ((), b"", b"sum=0\nargv1 missing or invalid\n"),
        ((), b"   \t\n", b"sum=0\nargv1 missing or invalid\n"),
    )

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_direct_backend_runs_the_example(self):
        source = EXAMPLE.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-example-") as directory:
            work = Path(directory)
            for argv, stdin, stdout in self.CASES:
                with self.subTest(argv=argv, stdin=stdin):
                    assert_same(self, run_native(source, work, argv, stdin),
                                0, stdout, b"")

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_generated_c_matches_the_direct_backend(self):
        source = EXAMPLE.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-example-c-") as directory:
            work = Path(directory)
            for argv, stdin, _stdout in self.CASES:
                with self.subTest(argv=argv, stdin=stdin):
                    native = run_native(source, work, argv, stdin)
                    oracle = run_c(source, work, argv, stdin)
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (oracle.returncode, oracle.stdout, oracle.stderr))


class DirectBackendTests(unittest.TestCase):
    """Every required outcome on the direct backend, byte for byte."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_valid_token_assigns_value_and_sets_flag_true(self):
        cases = (
            ("u32", b"4294967295", b"v=4294967295\nok=true\n"),
            ("u32", b"  0  ", b"v=0\nok=true\n"),
            ("u64", b"18446744073709551615", b"v=18446744073709551615\nok=true\n"),
            ("i32", b"-2147483648", b"v=-2147483648\nok=true\n"),
            ("i32", b"2147483647", b"v=2147483647\nok=true\n"),
            ("i64", b"-9223372036854775808", b"v=-9223372036854775808\nok=true\n"),
            ("i64", b"9223372036854775807", b"v=9223372036854775807\nok=true\n"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-valid-") as directory:
            work = Path(directory)
            for kind, stdin, expected in cases:
                with self.subTest(kind=kind, stdin=stdin):
                    assert_same(self, run_native(number_program(kind), work,
                                                 stdin=stdin),
                                0, expected, b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_eof_is_non_fatal_and_sets_zero_and_false(self):
        for stdin in (b"", b"   \t\r\n"):
            with self.subTest(stdin=stdin):
                with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-eof-") as directory:
                    work = Path(directory)
                    assert_same(self, run_native(number_program(), work, stdin=stdin),
                                0, b"v=0\nok=false\n", b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_invalid_token_is_non_fatal(self):
        for stdin in (b"abc", b"12abc", b"--1", b"-", b"+5", b"1x"):
            with self.subTest(stdin=stdin):
                with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-inv-") as directory:
                    work = Path(directory)
                    assert_same(self, run_native(number_program(), work, stdin=stdin),
                                0, b"v=0\nok=false\n", b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_out_of_range_is_non_fatal(self):
        cases = (
            ("u32", b"-1"),
            ("u32", b"4294967296"),
            ("u64", b"-1"),
            ("u64", b"18446744073709551616"),
            ("u64", b"999999999999999999999999999"),
            ("i32", b"-2147483649"),
            ("i32", b"2147483648"),
            ("i64", b"-9223372036854775809"),
            ("i64", b"9223372036854775808"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-range-") as directory:
            work = Path(directory)
            for kind, stdin in cases:
                with self.subTest(kind=kind, stdin=stdin):
                    assert_same(self, run_native(number_program(kind), work,
                                                 stdin=stdin),
                                0, b"v=0\nok=false\n", b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_bool_input_valid_and_failure_values(self):
        cases = (
            (b"1", b"ok=true\nv=true\n"),
            (b"0", b"ok=true\nv=false\n"),
            (b"2", b"ok=false\nv=false\n"),
            (b"-1", b"ok=false\nv=false\n"),
            (b"true", b"ok=false\nv=false\n"),
            (b"", b"ok=false\nv=false\n"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-bool-") as directory:
            work = Path(directory)
            for stdin, expected in cases:
                with self.subTest(stdin=stdin):
                    assert_same(self, run_native(bool_program(), work, stdin=stdin),
                                0, expected, b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_arg_valid_missing_invalid_and_out_of_range(self):
        source = number_program(arg="1")
        cases = (
            (("42",), b"v=42\nok=true\n"),
            ((), b"v=0\nok=false\n"),
            (("abc",), b"v=0\nok=false\n"),
            (("",), b"v=0\nok=false\n"),
            (("12abc",), b"v=0\nok=false\n"),
            (("18446744073709551616",), b"v=0\nok=false\n"),
            (("-1",), b"v=0\nok=false\n"),
            (("18446744073709551615",), b"v=18446744073709551615\nok=true\n"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-arg-") as directory:
            work = Path(directory)
            for argv, expected in cases:
                with self.subTest(argv=argv):
                    assert_same(self, run_native(source, work, argv, b""),
                                0, expected, b"")
        second = number_program(arg="2")
        huge = number_program(arg="2147483647")
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-arg2-") as directory:
            work = Path(directory)
            assert_same(self, run_native(second, work, ("first", "second"), b""),
                        0, b"v=0\nok=false\n", b"")
            assert_same(self, run_native(second, work, ("first", "7"), b""),
                        0, b"v=7\nok=true\n", b"")
            assert_same(self, run_native(huge, work, ("a", "b"), b""),
                        0, b"v=0\nok=false\n", b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_bool_arg_input(self):
        source = bool_program(arg="1")
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-barg-") as directory:
            work = Path(directory)
            assert_same(self, run_native(source, work, ("1",), b""),
                        0, b"ok=true\nv=true\n", b"")
            assert_same(self, run_native(source, work, ("0",), b""),
                        0, b"ok=true\nv=false\n", b"")
            assert_same(self, run_native(source, work, ("2",), b""),
                        0, b"ok=false\nv=false\n", b"")
            assert_same(self, run_native(source, work, (), b""),
                        0, b"ok=false\nv=false\n", b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_output_before_a_failure_is_kept_and_nothing_goes_to_stderr(self):
        source = program(
            '<let name="flag" type="bool" value="true"/>'
            '<print newline="false">before:</print>'
            '<input name="v" type="u64" ok="flag"/>'
            '<print value="v"/>'
            '<print>after</print>'
            '<halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-flush-") as directory:
            work = Path(directory)
            assert_same(self, run_native(source, work, stdin=b""),
                        0, b"before:0\nafter\n", b"")
            assert_same(self, run_native(source, work, stdin=b"5\n"),
                        0, b"before:5\nafter\n", b"")
            assert_same(self, run_native(source, work, stdin=b"oops\n"),
                        0, b"before:0\nafter\n", b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_ok_flag_read_and_written_repeatedly_uses_register_homes(self):
        source = program(
            '<let name="flag" type="bool" value="true"/>'
            '<let name="total" type="u64" value="0"/>'
            '<input name="a" type="u64" ok="flag"/>'
            '<if test="flag"><set name="total" value="total + a"/></if>'
            '<input name="b" type="u64" ok="flag"/>'
            '<if test="flag"><set name="total" value="total + b"/></if>'
            '<input name="c" type="u64" ok="flag"/>'
            '<if test="flag"><set name="total" value="total + c"/></if>'
            '<print value="total"/>'
            '<print newline="false">flag=</print>'
            '<if test="flag"><print>true</print><else><print>false</print></else></if>'
            '<halt/>')
        cases = (
            (b"1 2 3\n", b"6\nflag=true\n"),
            (b"1 2 x\n", b"3\nflag=false\n"),
            (b"1 2\n", b"3\nflag=false\n"),
            (b"", b"0\nflag=false\n"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-home-") as directory:
            work = Path(directory)
            for stdin, expected in cases:
                with self.subTest(stdin=stdin):
                    assert_same(self, run_native(source, work, stdin=stdin),
                                0, expected, b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_input_ok_inside_loop_branch_and_functions(self):
        loop = program(
            '<let name="flag" type="bool" value="false"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="total" type="u64" value="0"/>'
            '<while test="i &lt; 5">'
            '<input name="v" type="u64" ok="flag"/>'
            '<if test="flag"><set name="total" value="total + v"/>'
            '<else><break/></else></if>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="total"/>'
            '<print newline="false">flag=</print>'
            '<if test="flag"><print>true</print><else><print>false</print></else></if>'
            '<halt/>')
        functions = (
            '<function name="read_ok" params="flag:bool" returns="u64">'
            '<input name="n" type="u64" ok="flag"/>'
            '<return value="n"/></function>'
            '<function name="local_ok" params="" returns="u64">'
            '<let name="done" type="bool" value="false"/>'
            '<input name="n" type="u64" arg="2" ok="done"/>'
            '<if test="done"><return value="n"/></if>'
            '<return value="999"/></function>')
        fn = program(
            '<let name="flag" type="bool" value="false"/>'
            '<let name="a" type="u64" value="read_ok(flag)"/>'
            '<print value="a"/>'
            '<print newline="false">flag=</print>'
            '<if test="flag"><print>true</print><else><print>false</print></else></if>'
            '<let name="b" type="u64" value="local_ok()"/>'
            '<print value="b"/><halt/>', functions)
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-fn-") as directory:
            work = Path(directory)
            assert_same(self, run_native(loop, work, stdin=b"1 2 3\n"),
                        0, b"6\nflag=false\n", b"")
            assert_same(self, run_native(loop, work, stdin=b"1 2 x 4 5\n"),
                        0, b"3\nflag=false\n", b"")
            assert_same(self, run_native(loop, work, stdin=b"10 20 30 40 50\n"),
                        0, b"150\nflag=true\n", b"")
            assert_same(self, run_native(fn, work, ("skip", "55"), b"12\n"),
                        0, b"12\nflag=false\n55\n", b"")
            assert_same(self, run_native(fn, work, ("skip", "zz"), b"12\n"),
                        0, b"12\nflag=false\n999\n", b"")
            assert_same(self, run_native(fn, work, ("skip", "55"), b"bad\n"),
                        0, b"0\nflag=false\n55\n", b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_without_ok_the_exit_67_contract_is_unchanged(self):
        source = program('<input name="v" type="u64"/><print value="v"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-fatal-") as directory:
            work = Path(directory)
            assert_same(self, run_native(source, work, stdin=b""),
                        67, b"", b"HTMLK_INPUT_ERROR: EOF\n")
            assert_same(self, run_native(source, work, stdin=b"7\n"),
                        0, b"7\n", b"")
            arg_source = program('<input name="v" type="u64" arg="1"/>'
                                 '<print value="v"/><halt/>')
            assert_same(self, run_native(arg_source, work, ()),
                        67, b"", b"HTMLK_INPUT_ERROR: MISSING_ARG\n")


class DifferentialTests(unittest.TestCase):
    """Generated C (GCC) and the direct x86-64 backend agree on every outcome."""

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_every_stdin_and_arg_outcome(self):
        sources = (
            number_program("u32"),
            number_program("u64"),
            number_program("i32"),
            number_program("i64"),
            number_program("u64", arg="1"),
            number_program("i32", arg="2"),
            bool_program(),
            bool_program(arg="1"),
        )
        runs = [
            ((), b""),
            ((), b"   \n"),
            ((), b"0"),
            ((), b"-1"),
            ((), b"42\n"),
            ((), b"abc\n"),
            ((), b"12abc\n"),
            ((), b"4294967296\n"),
            ((), b"18446744073709551616\n"),
            ((), b"-9223372036854775809\n"),
            (("7",), b"42\n"),
            (("7", "8"), b""),
            (("x",), b""),
            (("",), b""),
            (("4294967296",), b""),
            ((), b"1\n"),
            ((), b"2\n"),
        ]
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-diff-") as directory:
            work = Path(directory)
            for index, source in enumerate(sources):
                for argv, stdin in runs:
                    with self.subTest(source=index, argv=argv, stdin=stdin):
                        native = run_native(source, work, argv, stdin)
                        oracle = run_c(source, work, argv, stdin)
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_homes_loops_functions_and_fatal_reads(self):
        home = program(
            '<let name="flag" type="bool" value="true"/>'
            '<let name="total" type="u64" value="0"/>'
            '<input name="a" type="u64" ok="flag"/>'
            '<if test="flag"><set name="total" value="total + a"/></if>'
            '<input name="b" type="u64" ok="flag"/>'
            '<if test="flag"><set name="total" value="total + b"/></if>'
            '<print value="total"/>'
            '<print newline="false">flag=</print>'
            '<if test="flag"><print>true</print><else><print>false</print></else></if>'
            '<halt/>')
        loop = program(
            '<let name="flag" type="bool" value="false"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="total" type="u64" value="0"/>'
            '<while test="i &lt; 5">'
            '<input name="v" type="u64" ok="flag"/>'
            '<if test="flag"><set name="total" value="total + v"/>'
            '<else><break/></else></if>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="total"/>'
            '<print newline="false">flag=</print>'
            '<if test="flag"><print>true</print><else><print>false</print></else></if>'
            '<halt/>')
        functions = (
            '<function name="read_ok" params="flag:bool" returns="u64">'
            '<input name="n" type="u64" ok="flag"/>'
            '<return value="n"/></function>'
            '<function name="local_ok" params="" returns="u64">'
            '<let name="done" type="bool" value="false"/>'
            '<input name="n" type="u64" arg="2" ok="done"/>'
            '<if test="done"><return value="n"/></if>'
            '<return value="999"/></function>')
        fn = program(
            '<let name="flag" type="bool" value="false"/>'
            '<let name="a" type="u64" value="read_ok(flag)"/>'
            '<print value="a"/>'
            '<print newline="false">flag=</print>'
            '<if test="flag"><print>true</print><else><print>false</print></else></if>'
            '<let name="b" type="u64" value="local_ok()"/>'
            '<print value="b"/><halt/>', functions)
        fatal = program('<print newline="false">pre</print>'
                        '<input name="v" type="u64"/><print value="v"/><halt/>')
        cases = (
            (home, (), b"1 2\n"),
            (home, (), b"1 x\n"),
            (home, (), b""),
            (loop, (), b"1 2 3\n"),
            (loop, (), b"1 2 x 4 5\n"),
            (loop, (), b""),
            (fn, ("skip", "55"), b"12\n"),
            (fn, ("skip", "zz"), b"12\n"),
            (fn, ("skip", "55"), b"bad\n"),
            (fatal, (), b""),
            (fatal, (), b"bad\n"),
            (fatal, (), b"9\n"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-input-ok-diff2-") as directory:
            work = Path(directory)
            for index, (source, argv, stdin) in enumerate(cases):
                with self.subTest(case=index, argv=argv, stdin=stdin):
                    native = run_native(source, work, argv, stdin)
                    oracle = run_c(source, work, argv, stdin)
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (oracle.returncode, oracle.stdout, oracle.stderr))


class IRLoweringTests(unittest.TestCase):
    def test_ir_carries_the_ok_bool_binding_and_c_passes_its_address(self):
        source = program(
            '<let name="flag" type="bool" value="false"/>'
            '<input name="v" type="u64" ok="flag"/>'
            '<print value="v"/><halt/>')
        ir = lower(source, target="linux")
        inputs = [statement for statement in ir.statements()
                  if isinstance(statement, InputIR)]
        self.assertEqual(len(inputs), 1)
        statement = inputs[0]
        self.assertIsNotNone(statement.ok)
        self.assertEqual(statement.ok.type, Type.BOOL)
        self.assertEqual(statement.ok.name, "flag")
        self.assertEqual(statement.source, "stdin")
        self.assertTrue(diagnostics.check(source, target="linux", file="i.html")["ok"])
        generated = compile_html(source, target="linux")
        self.assertIn("htmlk_input_number_stdin(1u, &htmlk_v_flag)", generated)
        self.assertIn("uint64_t *ok", generated)
        self.assertNotIn("int main(int argc", generated)
        plain = program('<input name="v" type="u64"/><print value="v"/><halt/>')
        self.assertIsNone([statement for statement in lower(plain, target="linux").statements()
                           if isinstance(statement, InputIR)][0].ok)
        self.assertIn("htmlk_input_number_stdin(1u, NULL)",
                      compile_html(plain, target="linux"))

    def test_arg_ok_keeps_the_argc_argv_main_and_ir_fields(self):
        source = program(
            '<let name="flag" type="bool" value="false"/>'
            '<input name="v" type="u32" arg="2" ok="flag"/>'
            '<print value="v"/><halt/>')
        ir = lower(source, target="linux")
        statement = [s for s in ir.statements() if isinstance(s, InputIR)][0]
        self.assertEqual(statement.source, "arg")
        self.assertEqual(statement.arg, 2)
        self.assertEqual(statement.ok.type, Type.BOOL)
        generated = compile_html(source, target="linux")
        self.assertIn("int main(int argc, char **argv)", generated)
        self.assertIn("htmlk_input_number_arg(UINT64_C(2), 0u, &htmlk_v_flag)",
                      generated)


class RejectionTests(unittest.TestCase):
    def test_ok_undeclared_or_not_bool_matches_the_read_eof_diagnostics(self):
        cases = (
            ("undeclared",
             '<input name="v" type="u64" ok="done"/><print value="v"/>',
             "<input> ok= names 'done', which is not declared here; declare "
             '<let name="done" type="bool" value="false"/> before it'),
            ("not-bool",
             '<let name="n" type="u64" value="0"/>'
             '<input name="v" type="u64" ok="n"/><print value="v"/>',
             "<input> ok= must name a declared bool variable; 'n' is u64, not bool"),
            ("not-bool-bytes",
             '<let name="buf" type="bytes" length="4"/>'
             '<input name="v" type="u64" ok="buf"/><print value="v"/>',
             "<input> ok= must name a declared bool variable; 'buf' is "
             "a bytes buffer, not bool"),
            ("self-name",
             '<input name="v" type="bool" ok="v"/><print value="1"/>',
             "<input> ok= names 'v', which is not declared here; declare "
             '<let name="v" type="bool" value="false"/> before it'),
        )
        for name, body, fragment in cases:
            with self.subTest(case=name):
                source = program(body + "<halt/>")
                report = diagnostics.check(source, target="linux", file="ok.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK202_TYPE", diagnostic)
                self.assertEqual(diagnostic["message"], fragment)
                self.assertTrue(diagnostic["hint"])
                for build in (lambda: compile_html(source, target="linux"),
                              lambda: lower(source, target="linux")):
                    with self.assertRaisesRegex(CompileError, re.escape(fragment)):
                        build()

    def test_ok_name_must_be_a_plain_variable_name(self):
        for value in ("flag[0]", "", "true", "my flag", "1", "a.b"):
            with self.subTest(value=value):
                source = program(
                    '<let name="flag" type="bool" value="false"/>'
                    f'<input name="v" type="u64" ok="{value}"/><print value="v"/><halt/>')
                report = diagnostics.check(source, target="linux", file="ok.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK202_TYPE", diagnostic)
                self.assertIn("<input> ok= must be the plain name of a declared "
                              "bool variable", diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                for build in (lambda: compile_html(source, target="linux"),
                              lambda: lower(source, target="linux")):
                    with self.assertRaisesRegex(
                            CompileError, "<input> ok= must be the plain name"):
                        build()

    def test_ok_errors_carry_a_declared_bool_flag_hint(self):
        cases = (
            ("undeclared",
             '<input name="v" type="u64" ok="done"/><print value="v"/>'),
            ("not-bool",
             '<let name="n" type="u64" value="0"/>'
             '<input name="v" type="u64" ok="n"/><print value="v"/>'),
            ("plain-name",
             '<let name="flag" type="bool" value="false"/>'
             '<input name="v" type="u64" ok="flag[0]"/><print value="v"/>'),
        )
        for name, body in cases:
            with self.subTest(case=name):
                report = diagnostics.check(program(body + "<halt/>"),
                                           target="linux", file="ok.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK202_TYPE", diagnostic)
                hint = diagnostic["hint"]
                for phrase in (
                        "ok= names a pre-declared bool variable",
                        '<let name="flag" type="bool" value="false"/>',
                        '<input name="n" type="u64" ok="flag"/>',
                        "Linux target only",
                        "exit 67",
                        "HTMLK_INPUT_ERROR"):
                    self.assertIn(phrase, hint)
                self.assertNotIn("explicit u32/u64/i32/i64 types", hint)

    def test_unknown_attribute_is_still_refused_with_ok(self):
        source = program(
            '<let name="flag" type="bool" value="false"/>'
            '<input name="v" type="u64" ok="flag" value="5"/>'
            '<print value="v"/><halt/>')
        report = diagnostics.check(source, target="linux", file="attrs.html")
        self.assertFalse(report["ok"])
        diagnostic = report["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertIn("ok (a declared bool variable", diagnostic["hint"])
        with self.assertRaises(CompileError):
            compile_html(source, target="linux")
        with self.assertRaises(CompileError):
            lower(source, target="linux")

    def test_kernel_and_user_refuse_ok_input_with_hk211_target(self):
        kernel_source = ('<kernel arch="x86_64"><onboot>'
                         '<let name="flag" type="bool" value="false"/>'
                         '<input name="v" type="u64" ok="flag"/>'
                         '<print value="v"/><halt/></onboot></kernel>')
        user_source = program(
            '<let name="flag" type="bool" value="false"/>'
            '<input name="v" type="u64" ok="flag"/><print value="v"/><halt/>')
        for target, source in (("kernel", kernel_source), ("user", user_source)):
            with self.subTest(target=target):
                report = diagnostics.check(source, target=target, file="ok.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK211_TARGET", diagnostic)
                self.assertIn("only supported on the Linux target",
                              diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                with self.assertRaisesRegex(CompileError,
                                            "only supported on the Linux target"):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            "only supported on the Linux target"):
                    lower(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            "only supported on the Linux target"):
                    if target == "kernel":
                        native_x86.compile_kernel_source(source)
                    else:
                        native_x86.compile_user_source(source)


if __name__ == "__main__":
    unittest.main()
