"""Linux target: <input>, unbounded loops and the lifted loop/step caps.

The Linux target is the one process-level target: it reads runtime input
(<input> from stdin or argv[k]) and lifts the flat 64-iteration and 20,000-step
caps that the kernel and Ring3 targets keep. The direct x86-64 backend (N2) and
the generated C (GCC) must agree byte for byte on stdout, stderr and exit code,
including every input failure (exit 67 plus the HTMLK_INPUT_ERROR marker).

GCC-dependent differential cases skip honestly when no host gcc exists; the
direct N2 execution cases run on any x86-64 Linux host.
"""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.language import CompileError, parse  # noqa: E402
from compiler.native_x86 import compile_source  # noqa: E402

EXAMPLES = ROOT / "examples"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
PRIMES = EXAMPLES / "primes-input.html"
ERROR_MARKERS = {
    "eof": b"HTMLK_INPUT_ERROR: EOF\n",
    "missing_arg": b"HTMLK_INPUT_ERROR: MISSING_ARG\n",
    "invalid_token": b"HTMLK_INPUT_ERROR: INVALID_TOKEN\n",
    "out_of_range": b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n",
}


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, argv: tuple[str, ...] = (),
               stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    compile_source(source).write(binary)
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
                expected_code: int, expected_stdout: bytes, expected_stderr: bytes) -> None:
    test.assertEqual(
        (observed.returncode, observed.stdout, observed.stderr),
        (expected_code, expected_stdout, expected_stderr))


class PrimesExampleTests(unittest.TestCase):
    """examples/primes-input.html: N from argv[1], prime count below N."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_direct_backend_computes_168_and_9592(self):
        source = PRIMES.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-primes-") as directory:
            work = Path(directory)
            for n, expected in (("1000", b"168\n"), ("100000", b"9592\n")):
                with self.subTest(n=n):
                    assert_same(self, run_native(source, work, (n,)), 0, expected, b"")

    @unittest.skipUnless(GCC, "host gcc is not installed")
    def test_generated_c_matches_the_direct_backend(self):
        source = PRIMES.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-primes-c-") as directory:
            work = Path(directory)
            for argv, stdin in ((("1000",), b""), (("100000",), b""),
                                ((), b""), (("abc",), b""),
                                (("1000000000000000000000000",), b"")):
                with self.subTest(argv=argv):
                    native = run_native(source, work, argv, stdin)
                    oracle = run_c(source, work, argv, stdin)
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (oracle.returncode, oracle.stdout, oracle.stderr))


class InputTypeAndErrorTests(unittest.TestCase):
    """Every accepted type and every named input failure."""

    CASES = [
        # name, type, stdin, expected exit, expected stdout, expected stderr key
        ("u32-max", "u32", b"4294967295", 0, b"4294967295\n", None),
        ("u32-neg", "u32", b"-1", 67, b"", "out_of_range"),
        ("u32-over", "u32", b"4294967296", 67, b"", "out_of_range"),
        ("u64-max", "u64", b"18446744073709551615", 0,
         b"18446744073709551615\n", None),
        ("u64-over", "u64", b"18446744073709551616", 67, b"", "out_of_range"),
        ("i32-min", "i32", b"-2147483648", 0, b"-2147483648\n", None),
        ("i32-max", "i32", b"2147483647", 0, b"2147483647\n", None),
        ("i32-under", "i32", b"-2147483649", 67, b"", "out_of_range"),
        ("i32-over", "i32", b"2147483648", 67, b"", "out_of_range"),
        ("i64-min", "i64", b"-9223372036854775808", 0,
         b"-9223372036854775808\n", None),
        ("i64-max", "i64", b"9223372036854775807", 0,
         b"9223372036854775807\n", None),
        ("i64-under", "i64", b"-9223372036854775809", 67, b"", "out_of_range"),
        ("i64-over", "i64", b"9223372036854775808", 67, b"", "out_of_range"),
        ("bool-1", "bool", b"1", 0, b"1\n", None),
        ("bool-0", "bool", b"0", 0, b"0\n", None),
        ("bool-2", "bool", b"2", 67, b"", "out_of_range"),
        ("bool-neg", "bool", b"-1", 67, b"", "out_of_range"),
        ("eof-empty", "u64", b"", 67, b"", "eof"),
        ("eof-spaces", "u64", b"  \n\t", 67, b"", "eof"),
        ("eof-second", "u64", b"7 ", 67, b"", "eof"),
        ("invalid-alpha", "u64", b"abc", 67, b"", "invalid_token"),
        ("invalid-trailing", "u64", b"12x", 67, b"", "invalid_token"),
        ("invalid-plus", "u64", b"+12", 67, b"", "invalid_token"),
        ("invalid-dash-only", "i64", b"-", 67, b"", "invalid_token"),
        ("invalid-double-dash", "i64", b"--1", 67, b"", "invalid_token"),
        ("invalid-overflow-then-alpha", "u64", b"99999999999999999999999999x",
         67, b"", "invalid_token"),
        ("overflow-token", "u64", b"99999999999999999999999999", 67, b"", "out_of_range"),
        ("leading-zeros", "u64", b"00012", 0, b"12\n", None),
        ("leading-space", "u64", b" \n\t 42", 0, b"42\n", None),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_native_types_boundaries_and_failures(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-input-") as directory:
            work = Path(directory)
            for name, kind, stdin, code, stdout, reason in self.CASES:
                with self.subTest(case=name):
                    if kind == "bool":
                        source = program(
                            f'<input name="v" type="bool"/><if test="v">'
                            '<print value="1"/><else><print value="0"/></else></if><halt/>')
                    else:
                        source = program(
                            f'<input name="v" type="{kind}"/>'
                            '<print value="v"/><halt/>')
                    if name == "eof-second":
                        source = program(
                            '<input name="a" type="u64"/><input name="b" type="u64"/>'
                            '<print value="b"/><halt/>')
                        expected_stdout = b""
                    else:
                        expected_stdout = stdout
                    observed = run_native(source, work, (), stdin)
                    stderr = b"" if reason is None else ERROR_MARKERS[reason]
                    assert_same(self, observed, code, expected_stdout, stderr)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_arg_tokens_handle_whitespace_and_failures(self):
        source = program('<input name="v" type="u64" arg="1"/>'
                         '<print value="v"/><halt/>')
        cases = [
            (("42",), 0, b"42\n", b""),
            ((" 42\t",), 0, b"42\n", b""),
            (("",), 67, b"", ERROR_MARKERS["invalid_token"]),
            (("   ",), 67, b"", ERROR_MARKERS["invalid_token"]),
            (("12 34",), 67, b"", ERROR_MARKERS["invalid_token"]),
            (("-5",), 67, b"", ERROR_MARKERS["out_of_range"]),
        ]
        with tempfile.TemporaryDirectory(prefix="htmlk-input-arg-") as directory:
            work = Path(directory)
            for argv, code, stdout, stderr in cases:
                with self.subTest(argv=argv):
                    observed = run_native(source, work, argv)
                    assert_same(self, observed, code, stdout, stderr)
            missing = run_native(source, work, ())
            assert_same(self, missing, 67, b"", ERROR_MARKERS["missing_arg"])

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_every_case(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-input-diff-") as directory:
            work = Path(directory)
            for name, kind, stdin, _code, _stdout, _reason in self.CASES:
                with self.subTest(case=name):
                    if kind == "bool":
                        source = program(
                            f'<input name="v" type="bool"/><if test="v">'
                            '<print value="1"/><else><print value="0"/></else></if><halt/>')
                    else:
                        source = program(
                            f'<input name="v" type="{kind}"/>'
                            '<print value="v"/><halt/>')
                    if name == "eof-second":
                        source = program(
                            '<input name="a" type="u64"/><input name="b" type="u64"/>'
                            '<print value="b"/><halt/>')
                    native = run_native(source, work, (), stdin)
                    oracle = run_c(source, work, (), stdin)
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (oracle.returncode, oracle.stdout, oracle.stderr))

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_arg_tokens(self):
        source = program('<input name="v" type="u64" arg="1"/>'
                         '<print value="v"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-input-arg-diff-") as directory:
            work = Path(directory)
            for argv in (("42",), (" 42\t",), ("",), ("   ",), ("12 34",),
                         ("-5",), (), ("abc",)):
                with self.subTest(argv=argv):
                    native = run_native(source, work, argv)
                    oracle = run_c(source, work, argv)
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (oracle.returncode, oracle.stdout, oracle.stderr))


class InputPlacementTests(unittest.TestCase):
    """<input> works inside loops, branches, entry and functions."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_input_in_loop_reads_several_tokens_into_an_array(self):
        source = program(
            '<input name="count" type="u64"/>'
            '<array name="values" type="u64" length="8"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; count">'
            '<input name="v" type="u64"/>'
            '<store name="values" index="i" value="v"/>'
            '<set name="i" value="i + 1"/>'
            '</while>'
            '<let name="total" type="u64" value="0"/>'
            '<for name="j" from="0" to="4">'
            '<set name="total" value="total + values[j]"/>'
            '</for>'
            '<print value="total"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-input-loop-") as directory:
            work = Path(directory)
            observed = run_native(source, work, (), b"5 1 2 3 4 5\n")
            assert_same(self, observed, 0, b"15\n", b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_input_in_function_with_arg_and_stdin(self):
        functions = (
            '<function name="pick" params="k:u64" returns="u64">'
            '<input name="n" type="u64" arg="2"/>'
            '<input name="m" type="u64"/>'
            '<return value="n + m + k"/></function>')
        source = program(
            '<input name="k" type="u64" arg="1"/>'
            '<print value="pick(k)"/><halt/>', functions)
        with tempfile.TemporaryDirectory(prefix="htmlk-input-fn-") as directory:
            work = Path(directory)
            observed = run_native(source, work, ("5", "37"), b"8\n")
            assert_same(self, observed, 0, b"50\n", b"")
            missing = run_native(source, work, ("5",), b"8\n")
            assert_same(self, missing, 67, b"", ERROR_MARKERS["missing_arg"])

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_input_in_if_else_and_repeat(self):
        source = program(
            '<input name="mode" type="u64"/>'
            '<let name="out" type="u64" value="0"/>'
            '<if test="mode == 1">'
            '<input name="a" type="u64"/><set name="out" value="a"/>'
            '<else><input name="b" type="u64"/><set name="out" value="b + 1"/></else></if>'
            '<repeat times="3"><input name="r" type="u64"/>'
            '<set name="out" value="out + r"/></repeat>'
            '<print value="out"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-input-branch-") as directory:
            work = Path(directory)
            observed = run_native(source, work, (), b"2 10 1 2 3\n")
            assert_same(self, observed, 0, b"17\n", b"")

    def test_arg_errors_are_rejected_at_compile_time(self):
        for arg in ("0", "-1", "1 + 1", "x", "01", "2147483648", ""):
            with self.subTest(arg=arg):
                source = program(
                    f'<input name="n" type="u64" arg="{arg}"/>'
                    '<print value="n"/><halt/>')
                with self.assertRaisesRegex(CompileError, "input> arg must be"):
                    compile_html(source, target="linux")

    def test_html_form_habits_get_actionable_diagnostics(self):
        habits = [
            ('<input name="n" type="number"/>', "HK202_TYPE", "type=\"number\""),
            ('<input name="n" type="text"/>', "HK202_TYPE", "u32, u64, i32, i64, bool"),
            ('<input name="n" type="u64" placeholder="name"/>', "HK102_ATTRS",
             "placeholder"),
            ('<input name="n" type="u64" value="5"/>', "HK102_ATTRS", "Allowed attributes"),
            ('<input name="n"/>', "HK102_ATTRS", "name, type"),
        ]
        for element, code, fragment in habits:
            with self.subTest(element=element):
                report = diagnostics.check(
                    program(element + '<print value="1"/><halt/>'),
                    target="linux", file="form.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], code)
                self.assertIn(fragment, diagnostic["hint"] + " " + diagnostic["message"])

    def test_input_is_refused_on_kernel_and_user_targets(self):
        kernel_source = ('<kernel arch="x86_64"><onboot>'
                         '<input name="n" type="u64"/>'
                         '<print value="n"/><halt/></onboot></kernel>')
        user_source = program('<input name="n" type="u64"/>'
                              '<print value="n"/><halt/>')
        for target, source in (("kernel", kernel_source), ("user", user_source)):
            with self.subTest(target=target):
                report = diagnostics.check(source, target=target, file="input.html")
                self.assertFalse(report["ok"])
                self.assertEqual(report["diagnostics"][0]["code"], "HK211_TARGET")
                self.assertIn("only supported on the Linux target",
                              report["diagnostics"][0]["message"])
                with self.assertRaisesRegex(CompileError,
                                            "only supported on the Linux target"):
                    compile_html(source, target=target)


class LoopCapTests(unittest.TestCase):
    """Linux lifts the 64-iteration and 20,000-step caps; kernel keeps them."""

    def test_linux_accepts_large_loops_and_caps_output_still_apply(self):
        for source in (
            program('<let name="n" value="0"/>'
                    '<repeat times="100"><set name="n" value="n + 1"/></repeat>'
                    '<print value="n"/><halt/>'),
            program('<let name="n" value="0"/>'
                    '<for name="i" from="0" to="99"><set name="n" value="n + i"/></for>'
                    '<print value="n"/><halt/>'),
            program('<let name="i" value="0"/>'
                    '<while test="i &lt; 100" max="100">'
                    '<set name="i" value="i + 1"/></while><print value="i"/><halt/>'),
            program('<let name="i" value="0"/>'
                    '<while test="i &lt; 100">'
                    '<set name="i" value="i + 1"/></while><print value="i"/><halt/>'),
        ):
            with self.subTest(source=source):
                text = compile_html(source, target="linux")
                self.assertIn("int main(void)", text)
        # The same shapes are still refused on the kernel target.
        kernel = ('<kernel><onboot><let name="n" value="0"/>'
                  '<repeat times="100"><set name="n" value="n + 1"/></repeat>'
                  '<print value="n"/><halt/></onboot></kernel>')
        with self.assertRaisesRegex(CompileError, "64"):
            compile_html(kernel, target="kernel")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_direct_backend_runs_the_lifted_loops(self):
        cases = [
            (program('<let name="n" value="0"/>'
                     '<repeat times="100"><set name="n" value="n + 1"/></repeat>'
                     '<print value="n"/><halt/>'), b"100\n"),
            (program('<let name="n" value="0"/>'
                     '<for name="i" from="0" to="99"><set name="n" value="n + i"/></for>'
                     '<print value="n"/><halt/>'), b"4950\n"),
            (program('<let name="i" value="0"/>'
                     '<while test="i &lt; 100" max="100">'
                     '<set name="i" value="i + 1"/></while><print value="i"/><halt/>'),
             b"100\n"),
            (program('<let name="i" value="0"/>'
                     '<while test="i &lt; 100">'
                     '<set name="i" value="i + 1"/></while><print value="i"/><halt/>'),
             b"100\n"),
        ]
        with tempfile.TemporaryDirectory(prefix="htmlk-loops-") as directory:
            work = Path(directory)
            for source, expected in cases:
                with self.subTest(expected=expected):
                    assert_same(self, run_native(source, work), 0, expected, b"")

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_generated_c_and_native_agree_on_lifted_loops(self):
        source = program(
            '<let name="i" value="0"/>'
            '<while test="i &lt; 1000">'
            '<set name="i" value="i + 1"/></while>'
            '<let name="n" value="0"/>'
            '<for name="k" from="0" to="99"><set name="n" value="n + k"/></for>'
            '<print value="i"/><print value="n"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-loops-diff-") as directory:
            work = Path(directory)
            native = run_native(source, work)
            oracle = run_c(source, work)
            assert_same(self, native, 0, b"1000\n4950\n", b"")
            self.assertEqual(
                (native.returncode, native.stdout, native.stderr),
                (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_linux_accepts_program_over_the_step_budget(self):
        body = ('<repeat times="64"><repeat times="64">'
                + '<set name="n" value="n + 1"/>' * 5
                + '</repeat></repeat>')
        linux_source = program('<let name="n" value="0"/>' + body
                               + '<print value="n"/><halt/>')
        # Linux accepts it: no 20,000-step refusal there.
        self.assertIn("int main(void)",
                      compile_html(linux_source, target="linux"))
        parsed = parse(linux_source, target="linux")
        self.assertEqual(parsed.statements[-1].tag, "halt")


class CliRunStdinTests(unittest.TestCase):
    """`scripts/htmlk.py run` passes piped stdin through to the Linux program."""

    SOURCE = program(
        '<input name="a" type="u64"/><input name="b" type="u64"/>'
        '<print value="a + b"/><halt/>')
    EOF_MARKER = ERROR_MARKERS["eof"]

    def invoke(self, source: Path, *extra: str,
               stdin: bytes = b"") -> subprocess.CompletedProcess:
        command = [sys.executable, str(ROOT / "scripts/htmlk.py"), "run",
                   *extra, str(source)]
        return subprocess.run(command, input=stdin, capture_output=True,
                              timeout=60, check=False)

    def write_source(self, work: Path) -> Path:
        source = work / "stdin.html"
        source.write_text(self.SOURCE, encoding="utf-8")
        return source

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_native_run_receives_piped_stdin(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-cli-stdin-") as directory:
            source = self.write_source(Path(directory))
            observed = self.invoke(source, "--native", stdin=b"5 7\n")
            assert_same(self, observed, 0, b"12\n", b"")

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_generated_c_run_receives_piped_stdin(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-cli-stdin-c-") as directory:
            source = self.write_source(Path(directory))
            observed = self.invoke(source, stdin=b"5 7\n")
            assert_same(self, observed, 0, b"12\n", b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_cli_run_empty_stdin_still_reports_clean_eof(self):
        """An empty pipe or /dev/null stdin keeps the exit-67 EOF contract."""
        with tempfile.TemporaryDirectory(prefix="htmlk-cli-eof-") as directory:
            source = self.write_source(Path(directory))
            for flags in (("--native",), ()):
                if not flags and not (GCC and HOST):
                    continue
                with self.subTest(flags=flags, stdin="empty-pipe"):
                    observed = self.invoke(source, *flags, stdin=b"")
                    assert_same(self, observed, 67, b"", self.EOF_MARKER)
                with self.subTest(flags=flags, stdin="devnull"):
                    command = [sys.executable, str(ROOT / "scripts/htmlk.py"),
                               "run", *flags, str(source)]
                    observed = subprocess.run(command, stdin=subprocess.DEVNULL,
                                              capture_output=True, timeout=60,
                                              check=False)
                    assert_same(self, observed, 67, b"", self.EOF_MARKER)


if __name__ == "__main__":
    unittest.main()
