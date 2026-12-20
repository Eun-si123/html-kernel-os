"""DX Wave 2: void early return, Linux <halt code>, Linux <print stream="stderr">.

* ``returns="void"`` functions accept a bare ``<return/>`` (no ``value=``) to
  return early in generated C, the N2 direct x86-64 backend and the browser
  backend (``site/live/x86.mjs``). ``<return value="..."/>`` is refused in a
  void function and a bare ``<return/>`` is refused in a value-returning one.
* On the Linux target, a final ``<halt code="N"/>`` (decimal literal 0..255)
  flushes buffered stdout and exits with N (or 1 when that stdout write fails,
  like an ordinary Linux exit); the kernel target refuses ``code=`` with
  ``HK211_TARGET``. The Ring3 user target's existing ``<halt code="N"/>`` is
  unchanged.
* On the Linux target only, ``<print stream="stderr">`` writes text, a number
  or raw bytes to stderr after flushing buffered stdout, so interleaved
  stdout/stderr bytes match between generated C and the direct backend.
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

from compiler import native_x86  # noqa: E402
from compiler.diagnostics import check  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402

GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


def program(functions: str, body: str) -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, *, merge: bool = False) -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    if merge:
        return subprocess.run([str(binary)], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=60, check=False)
    return subprocess.run([str(binary)], capture_output=True, timeout=60, check=False)


def run_c(source: str, work: Path, *, merge: bool = False) -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    if merge:
        return subprocess.run([str(binary)], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=60, check=False)
    return subprocess.run([str(binary)], capture_output=True, timeout=60, check=False)


class PairMixin:
    def setUp(self) -> None:
        if not HOST:
            self.skipTest("the direct x86-64 backend runs on x86-64 Linux only")

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-wave2-") as directory:
            work = Path(directory)
            native = run_native(source, work)
            expected = (code, stdout, stderr)
            self.assertEqual((native.returncode, native.stdout, native.stderr), expected)
            if GCC:
                oracle = run_c(source, work)
                self.assertEqual(
                    (oracle.returncode, oracle.stdout, oracle.stderr), expected)

    def check_merged(self, source: str, *, code: int = 0, merged: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-wave2-") as directory:
            work = Path(directory)
            native = run_native(source, work, merge=True)
            self.assertEqual(native.returncode, code)
            self.assertEqual(native.stdout, merged)
            if GCC:
                oracle = run_c(source, work, merge=True)
                self.assertEqual(oracle.returncode, code)
                self.assertEqual(oracle.stdout, merged)


class VoidEarlyReturnTests(unittest.TestCase, PairMixin):
    RECURSIVE = (
        '<function name="fill" params="a:u64[],n:u64" returns="void">'
        '<if test="n == 0"><return/></if>'
        '<store name="a" index="n - 1" value="n * 2"/>'
        '<call value="fill(a, n - 1)"/></function>')

    def test_void_recursive_early_bare_return(self):
        source = program(
            self.RECURSIVE,
            '<array name="xs" type="u64" length="4"/>'
            '<call value="fill(xs, u64(4))"/>'
            '<print value="xs[0]"/><print value="xs[3]"/><halt/>')
        self.check_both(source, stdout=b"2\n8\n")
        self.assertIn("return;", compile_html(source, target="linux"))

    def test_void_early_return_in_while_and_trailing_bare_return(self):
        scan = (
            '<function name="scan" params="a:u64[],out:u64[]" returns="void">'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 5">'
            '<if test="a[i] == 7"><store name="out" index="0" value="i"/>'
            '<return/></if>'
            '<set name="i" value="i + 1"/></while>'
            '<store name="out" index="0" value="99"/>'
            '<return/></function>')
        source = program(
            scan,
            '<array name="hit" values="1,2,7,4,5"/><array name="miss" values="1,2,3,4,5"/>'
            '<array name="out" type="u64" length="1"/>'
            '<call value="scan(hit, out)"/><print value="out[0]"/>'
            '<call value="scan(miss, out)"/><print value="out[0]"/><halt/>')
        self.check_both(source, stdout=b"2\n99\n")

    def test_void_early_return_diagnostics(self):
        cases = [
            (program('<function name="v" params="" returns="void">'
                     '<return value="1"/></function>', '<print>ok</print><halt/>'),
             "has no value to return"),
            (program('<function name="f" params="" returns="u64">'
                     '<return/></function>', '<print value="f()"/><halt/>'),
             "must return one"),
            (program('<function name="f" params="" returns="bool">'
                     '<return/></function>', '<print value="f()"/><halt/>'),
             "must return one"),
            (program('<struct name="P"><field name="x" type="u64"/></struct>'
                     '<function name="f" params="" returns="P">'
                     '<return/></function>', '<print>ok</print><halt/>'),
             "must return one"),
        ]
        for source, fragment in cases:
            with self.subTest(fragment=fragment):
                for front in (lambda: compile_html(source, target="linux"),
                              lambda: lower(source, target="linux")):
                    with self.assertRaisesRegex(CompileError, fragment):
                        front()
                result = check(source, target="linux", file="fixture.html")
                self.assertFalse(result["ok"])
                self.assertEqual(result["diagnostics"][0]["code"], "HK202_TYPE")


class LinuxHaltCodeTests(unittest.TestCase, PairMixin):
    def test_halt_code_after_print_flushes_stdout_and_sets_status(self):
        source = program(
            "", '<print>before halt</print><print value="123456789012345"/>'
                '<halt code="42"/>')
        self.check_both(source, code=42, stdout=b"before halt\n123456789012345\n")

    def test_halt_code_values_zero_one_255_and_leading_zero(self):
        for value in ("0", "1", "7", "255", "007"):
            with self.subTest(code=value):
                source = program("", f'<print>x</print><halt code="{value}"/>')
                self.check_both(source, code=int(value), stdout=b"x\n")

    def test_halt_code_flushes_large_buffered_stdout(self):
        source = program(
            "",
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 20000"><print value="i"/>'
            '<set name="i" value="i + 1"/></while><halt code="42"/>')
        expected = "".join(f"{i}\n" for i in range(20000)).encode()
        self.assertGreater(len(expected), 65536)
        self.check_both(source, code=42, stdout=expected)

    def test_halt_code_targets_and_diagnostics(self):
        kernel_source = ('<kernel arch="x86_64"><onboot><print>x</print>'
                         '<halt code="7"/></onboot></kernel>')
        with self.assertRaisesRegex(
                CompileError, "halt code is only valid on the Linux and native Ring3"):
            compile_html(kernel_source, target="kernel")
        result = check(kernel_source, target="kernel", file="fixture.html")
        self.assertFalse(result["ok"])
        self.assertEqual(result["diagnostics"][0]["code"], "HK211_TARGET")
        self.assertIn("Linux", result["diagnostics"][0]["hint"])
        # User keeps its existing bounded exit status.
        user = program("", '<print>ok</print><halt code="3"/>')
        self.assertIn("htmlk_user_call(UINT64_C(1), UINT64_C(3))",
                      compile_html(user, target="user"))
        # Linux source with no code keeps the original generated exit line.
        self.assertIn("ferror(stdout) ? 1 : 0",
                      compile_html(program("", "<print>ok</print><halt/>"),
                                   target="linux"))


class StderrPrintTests(unittest.TestCase, PairMixin):
    def test_stderr_text_number_bytes_both_backends(self):
        source = program(
            "",
            '<let name="u" value="42"/>'
            '<let name="neg" type="i64" value="-9223372036854775808"/>'
            '<let name="s" type="bytes" length="5" text="bytes"/>'
            '<print>out1</print>'
            '<print stream="stderr">err1</print>'
            '<print value="u"/>'
            '<print stream="stderr" value="u"/>'
            '<print stream="stderr" value="neg"/>'
            '<print stream="stderr" value="neg" newline="false"/>'
            '<print stream="stderr" value="s" length="5"/>'
            '<print stream="stderr" value="s" length="2" newline="false"/>'
            '<print>out2</print>'
            '<halt/>')
        self.check_both(
            source,
            stdout=b"out1\n42\nout2\n",
            stderr=b"err1\n42\n-9223372036854775808\n"
                   b"-9223372036854775808bytes\nby")

    def test_stderr_merged_ordering_matches_c_and_n2(self):
        source = program(
            "",
            '<print>a</print>'
            '<print stream="stderr">E1</print>'
            '<print value="7"/>'
            '<print stream="stderr" value="8"/>'
            '<print stream="stderr" newline="false">x</print>'
            '<print>b</print><halt/>')
        self.check_merged(source, merged=b"a\nE1\n7\n8\nxb\n")

    def test_stderr_bytes_inside_function_with_void_early_return(self):
        dump = (
            '<function name="dump" params="b:bytes,n:u64" returns="void">'
            '<print stream="stderr" value="b" length="n"/>'
            '<if test="n == 0"><return/></if>'
            '<print stream="stderr" value="b" length="n" newline="false"/>'
            '</function>')
        source = program(
            dump,
            '<let name="s" type="bytes" length="4" text="hi"/>'
            '<print>before</print>'
            '<call value="dump(s, u64(2))"/>'
            '<print value="7"/>'
            '<call value="dump(s, u64(0))"/>'
            '<print>after</print><halt/>')
        self.check_both(source, stdout=b"before\n7\nafter\n", stderr=b"hi\nhi\n")

    def test_stderr_interleaves_after_large_stdout(self):
        source = program(
            "",
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 12000"><print value="i"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print stream="stderr">mid</print>'
            '<print>tail</print><halt/>')
        expected_stdout = "".join(f"{i}\n" for i in range(12000)).encode() + b"tail\n"
        expected_merged = expected_stdout[:len(expected_stdout) - len(b"tail\n")] + b"mid\n" + b"tail\n"
        self.check_merged(source, merged=expected_merged)

    def test_stream_diagnostics_and_stdout_default(self):
        for target, source in (
                ("kernel", '<kernel arch="x86_64"><onboot>'
                           '<print stream="stderr">x</print></onboot></kernel>'),
                ("user", program("", '<print stream="stderr">x</print><halt/>'))):
            with self.subTest(target=target):
                result = check(source, target=target, file="fixture.html")
                self.assertFalse(result["ok"])
                self.assertEqual(result["diagnostics"][0]["code"], "HK211_TARGET")
                with self.assertRaisesRegex(
                        CompileError, r'stream="stderr" is only supported on the Linux target'):
                    compile_html(source, target=target)
        bad = program("", '<print stream="err">x</print><halt/>')
        self.assertEqual(check(bad, target="linux", file="fixture.html")["diagnostics"][0]["code"],
                         "HK102_ATTRS")
        # stream="stdout" is the default and changes no generated output.
        for target, default_source, marked_source in (
                ("kernel",
                 '<kernel arch="x86_64"><onboot><print>x</print></onboot></kernel>',
                 '<kernel arch="x86_64"><onboot>'
                 '<print stream="stdout">x</print></onboot></kernel>'),
                ("user",
                 program("", '<print>ok</print><halt/>'),
                 program("", '<print stream="stdout">ok</print><halt/>'))):
            with self.subTest(default_target=target):
                self.assertEqual(compile_html(default_source, target=target),
                                 compile_html(marked_source, target=target))


if __name__ == "__main__":
    unittest.main()
