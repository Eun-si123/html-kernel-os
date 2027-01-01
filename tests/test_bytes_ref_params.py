"""Linux target: ``bytes`` buffers passed to functions by reference (zero copy).

A function parameter spelled ``buf:bytes`` receives the caller's buffer by
reference and its capacity travels with it, so reads, stores, raw prints and
``<read>`` inside the function are bounds-checked against the actual caller
buffer in both generated C and the direct x86-64 backend (N2). The exact same
exit-66 ``HTMLK_ARRAY_BOUNDS`` and exit-67 ``HTMLK_INPUT_ERROR`` contracts apply
as for a caller-owned buffer.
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
from compiler.ir import BytesType, CallIR, VarIR, lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402

EXAMPLES = ROOT / "examples"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
EXAMPLE = EXAMPLES / "bytes-ref-param.html"
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"


def program(functions: str, body: str) -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def run_c(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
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


def result_of(process: subprocess.CompletedProcess) -> tuple[int, bytes, bytes]:
    return process.returncode, process.stdout, process.stderr


class PairMixin:
    """Run one source through N2 and, when available, the generated-C oracle."""

    def check_native(self, source: str, *, code: int = 0, stdout: bytes = b"",
                     stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-ref-") as directory:
            observed = run_native(source, Path(directory), stdin)
            self.assertEqual(result_of(observed), (code, stdout, stderr))

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-ref-diff-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            self.assertEqual(result_of(native), (code, stdout, stderr))
            if GCC:
                oracle = run_c(source, work, stdin)
                self.assertEqual(result_of(oracle), result_of(native))


class ExampleTests(unittest.TestCase, PairMixin):
    """examples/bytes-ref-param.html: to_upper on two differently sized buffers."""

    EXPECTED = b"ABCDE\nABCDEFGHIJKLMNOPQRST\n25\n"

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_direct_backend_runs_the_example(self):
        source = EXAMPLE.read_text(encoding="utf-8")
        self.check_native(source, stdout=self.EXPECTED)

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_generated_c_matches_the_direct_backend(self):
        source = EXAMPLE.read_text(encoding="utf-8")
        self.check_both(source, stdout=self.EXPECTED)


TO_UPPER = """
  <function name="to_upper" params="buf:bytes,n:u64" returns="u64">
    <let name="i" type="u64" value="0"/>
    <while test="i &lt; n">
      <if test="buf[i] &gt;= 97">
        <store name="buf" index="i" value="buf[i] - 32"/>
      </if>
      <set name="i" value="i + 1"/>
    </while>
    <return value="n"/>
  </function>
  <function name="fill" params="buf:bytes,base:u64,n:u64" returns="u64">
    <let name="i" type="u64" value="0"/>
    <while test="i &lt; n">
      <store name="buf" index="i" value="base + (i % 26)"/>
      <set name="i" value="i + 1"/>
    </while>
    <return value="n"/>
  </function>
"""


class SemanticsTests(unittest.TestCase, PairMixin):
    """Zero-copy mutation, capacity travel, nested calls and function I/O."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_mutation_is_visible_in_caller_for_different_capacities(self):
        body = (
            '<let name="small" type="bytes" length="8"/>'
            '<let name="big" type="bytes" length="64"/>'
            '<let name="a" type="u64" value="fill(small, 97, 8)"/>'
            '<let name="b" type="u64" value="fill(big, 97, 40)"/>'
            '<let name="u" type="u64" value="to_upper(small, a)"/>'
            '<let name="v" type="u64" value="to_upper(big, b)"/>'
            '<print value="small" length="8" newline="false"/>'
            '<print value="big" length="40" newline="false"/>'
            '<print value="u + v"/>'
            '<print value="small[7] + big[39]"/>'
            '<halt/>')
        source = program(TO_UPPER, body)
        small = bytes(65 + i for i in range(8))
        big = bytes(65 + (i % 26) for i in range(40))
        expected = small + big + b"48\n" + b"150\n"
        self.check_both(source, stdout=expected)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_nested_forwarding_and_two_bytes_parameters(self):
        functions = """
          <function name="bump" params="buf:bytes,delta:u64" returns="u64">
            <store name="buf" index="0" value="buf[0] + delta"/>
            <return value="buf[0]"/>
          </function>
          <function name="inner" params="buf:bytes" returns="u64">
            <store name="buf" index="1" value="buf[0] * 2"/>
            <return value="buf[1]"/>
          </function>
          <function name="outer" params="buf:bytes" returns="u64">
            <let name="a" type="u64" value="bump(buf, 1)"/>
            <let name="b" type="u64" value="inner(buf)"/>
            <return value="a + b"/>
          </function>
          <function name="move_first" params="dst:bytes,src:bytes" returns="u64">
            <store name="dst" index="0" value="src[0]"/>
            <store name="src" index="0" value="0"/>
            <return value="dst[0] + src[0]"/>
          </function>
        """
        body = (
            '<let name="a" type="bytes" length="4"/>'
            '<let name="b" type="bytes" length="16"/>'
            '<store name="a" index="0" value="10"/>'
            '<store name="b" index="0" value="40"/>'
            '<print value="outer(a)"/>'
            '<print value="move_first(a, b)"/>'
            '<print value="a[0]"/>'
            '<print value="a[1]"/>'
            '<print value="b[0]"/>'
            '<halt/>')
        source = program(functions, body)
        expected = b"33\n40\n40\n22\n0\n"
        self.check_both(source, stdout=expected)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_the_same_buffer_may_be_passed_to_two_bytes_reference_parameters(self):
        functions = """
          <function name="alias" params="x:bytes,y:bytes,i:u64" returns="u64">
            <store name="x" index="i" value="y[i] + 1"/>
            <return value="x[i] * 10 + y[i]"/>
          </function>
        """
        body = ('<let name="b" type="bytes" length="4"/>'
                '<store name="b" index="0" value="10"/>'
                '<print value="alias(b, b, 0)"/>'
                '<print value="b[0]"/>'
                '<halt/>')
        self.check_both(program(functions, body), stdout=b"121\n11\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_print_param_bytes_with_and_without_newline(self):
        functions = """
          <function name="emit" params="buf:bytes,n:u64" returns="u64">
            <print value="buf" length="n" newline="false"/>
            <print value="buf" length="n"/>
            <return value="n"/>
          </function>
        """
        body = (
            '<let name="t" type="bytes" length="4" text="AB"/>'
            '<let name="n" type="u64" value="2"/>'
            '<let name="r" type="u64" value="emit(t, n)"/>'
            '<print value="r"/>'
            '<halt/>')
        source = program(functions, body)
        self.check_both(source, stdout=b"ABAB\n2\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_read_into_param_line_and_word_with_eof_flag(self):
        functions = """
          <function name="read_line_into" params="buf:bytes" returns="u64">
            <let name="n" type="u64" value="0"/>
            <read into="buf" count="n" mode="line"/>
            <print value="buf" length="n"/>
            <return value="n"/>
          </function>
          <function name="read_word_into" params="buf:bytes" returns="u64">
            <let name="n" type="u64" value="0"/>
            <read into="buf" count="n" mode="word"/>
            <store name="buf" index="n" value="33"/>
            <print value="buf" length="n + 1" newline="false"/>
            <return value="n"/>
          </function>
          <function name="eof_probe" params="buf:bytes" returns="u64">
            <let name="n" type="u64" value="0"/>
            <let name="done" type="bool" value="false"/>
            <read into="buf" count="n" mode="word" eof="done"/>
            <if test="done"><return value="99"/></if>
            <return value="n"/>
          </function>
        """
        line_body = (
            '<let name="buf" type="bytes" length="8"/>'
            '<print value="read_line_into(buf)"/>'
            '<halt/>')
        word_body = (
            '<let name="buf" type="bytes" length="16"/>'
            '<print value="read_word_into(buf)"/>'
            '<halt/>')
        eof_body = (
            '<let name="buf" type="bytes" length="16"/>'
            '<print value="eof_probe(buf)"/>'
            '<halt/>')
        self.check_both(program(functions, line_body), stdout=b"hello\n5\n",
                        stdin=b"hello\n")
        self.check_both(program(functions, word_body), stdout=b"hi!2\n",
                        stdin=b"hi there")
        self.check_both(program(functions, eof_body), stdout=b"99\n", stdin=b"")
        self.check_both(program(functions, eof_body), stdout=b"2\n", stdin=b"hi there")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_read_into_param_eof_and_overflow_faults(self):
        line_body = (
            '<let name="buf" type="bytes" length="4"/>'
            '<print value="read_line_into(buf)"/>'
            '<halt/>')
        functions = """
          <function name="read_line_into" params="buf:bytes" returns="u64">
            <let name="n" type="u64" value="0"/>
            <read into="buf" count="n" mode="line"/>
            <return value="n"/>
          </function>
          <function name="read_word_into" params="buf:bytes" returns="u64">
            <let name="n" type="u64" value="0"/>
            <read into="buf" count="n" mode="word"/>
            <return value="n"/>
          </function>
        """
        self.check_both(program(functions, line_body), code=67, stdout=b"",
                        stderr=b"HTMLK_INPUT_ERROR: EOF\n", stdin=b"")
        self.check_both(program(functions, line_body), code=67, stdout=b"",
                        stderr=b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n",
                        stdin=b"hello\n")
        word_body = (
            '<let name="buf" type="bytes" length="3"/>'
            '<print value="read_word_into(buf)"/>'
            '<halt/>')
        self.check_both(program(functions, word_body), code=67, stdout=b"",
                        stderr=b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n",
                        stdin=b"abcd")


class EvaluationOrderTests(unittest.TestCase, PairMixin):
    """Mutating bytes arguments evaluate left to right identically in C and N2."""

    FUNCTIONS = """
      <function name="idxb" params="b:bytes" returns="u64">
        <store name="b" index="1" value="65"/><return value="1"/>
      </function>
      <function name="valb" params="b:bytes" returns="u64">
        <return value="b[1]"/>
      </function>
      <function name="pair" params="x:u64, y:u64" returns="u64">
        <return value="x * 10 + y"/>
      </function>
    """

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_bytes_arguments_stores_and_comparisons_evaluate_left_to_right(self):
        buffer = '<let name="b" type="bytes" length="4"/>'
        cases = {
            "arguments": (buffer + '<print value="pair(valb(b), idxb(b))"/>'
                                  '<print value="b[1]"/><halt/>', b"1\n65\n"),
            "binary-operands": (buffer + '<print value="valb(b) + idxb(b)"/>'
                                        '<print value="b[1]"/><halt/>', b"1\n65\n"),
            "store-index-before-value": (buffer + '<store name="b" index="idxb(b)" value="valb(b)"/>'
                                                 '<print value="b[1]"/><halt/>', b"65\n"),
            "load-index-before-value": (buffer + '<print value="b[idxb(b)]"/>'
                                                '<print value="b[1]"/><halt/>', b"65\n65\n"),
            "comparison-operands": (buffer + '<if test="valb(b) == idxb(b)"><print>1</print>'
                                             '<else><print>0</print></else></if>'
                                             '<print value="b[1]"/><halt/>', b"0\n65\n"),
            "short-circuit": (buffer + '<if test="valb(b) == 1 and idxb(b) == 1"><print>1</print>'
                                      '<else><print>0</print></else></if>'
                                      '<print value="b[1]"/><halt/>', b"0\n0\n"),
        }
        for name, (body, expected) in cases.items():
            with self.subTest(case=name):
                self.check_both(program(self.FUNCTIONS, body), stdout=expected)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_leading_zero_bytes_length_is_accepted(self):
        source = program("", '<let name="b" type="bytes" length="000004"/>'
                             '<store name="b" index="1" value="65"/>'
                             '<print value="b[1]"/><halt/>')
        self.check_both(source, stdout=b"65\n")


class BoundsTests(unittest.TestCase, PairMixin):
    """Capacity travels with the parameter: the caller's length guards every access."""

    FUNCTIONS = """
      <function name="read" params="b:bytes,i:u64" returns="u64">
        <return value="b[i]"/>
      </function>
      <function name="write" params="b:bytes,i:u64" returns="u64">
        <store name="b" index="i" value="65"/>
        <return value="b[i]"/>
      </function>
      <function name="raw" params="b:bytes,n:u64" returns="u64">
        <print value="b" length="n" newline="false"/>
        <return value="n"/>
      </function>
      <function name="inner" params="b:bytes" returns="u64">
        <return value="b[3]"/>
      </function>
      <function name="outer" params="b:bytes" returns="u64">
        <return value="inner(b)"/>
      </function>
    """

    def fault_source(self, call: str) -> str:
        body = (
            '<let name="small" type="bytes" length="3"/>'
            '<let name="big" type="bytes" length="8"/>'
            f'<print value="{call}"/>'
            '<halt/>')
        return program(self.FUNCTIONS, body)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_out_of_bounds_inside_function_exits_66(self):
        cases = {
            "read-runtime": self.fault_source("read(small, 3)"),
            "write-runtime": self.fault_source("write(small, 3)"),
            "read-u64-max": self.fault_source("read(small, 18446744073709551615)"),
            "print-count": self.fault_source("raw(small, 4)"),
            "nested-forward": self.fault_source("outer(small)"),
        }
        for name, source in cases.items():
            with self.subTest(case=name):
                self.check_both(source, code=66, stdout=b"", stderr=BOUNDS_MARKER)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_same_function_uses_each_callers_own_capacity(self):
        body = (
            '<let name="small" type="bytes" length="3"/>'
            '<let name="big" type="bytes" length="8"/>'
            '<store name="small" index="2" value="11"/>'
            '<store name="big" index="3" value="77"/>'
            '<print value="read(big, 3)"/>'
            '<print value="read(big, 7)"/>'
            '<print value="write(big, 7)"/>'
            '<print value="raw(big, 8)"/>'
            '<halt/>')
        source = program(self.FUNCTIONS, body)
        # big[3]=77, big[7] set to 65; raw(8) prints 8 raw bytes, then the
        # outer print value= prints raw's return count 8 with a newline.
        expected = (b"77\n0\n65\n" + b"\x00" * 3 + b"\x4d" + b"\x00" * 3
                    + b"A8\n")
        self.check_both(source, stdout=expected)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_compile_time_constant_in_function_is_checked_at_runtime_against_capacity(self):
        functions = """
          <function name="at3" params="b:bytes" returns="u64">
            <return value="b[3]"/>
          </function>
        """
        # b[3] is legal for the 8-byte buffer but out of range for the 3-byte one.
        ok = program(functions, '<let name="big" type="bytes" length="8"/>'
                     '<store name="big" index="3" value="9"/>'
                     '<print value="at3(big)"/><halt/>')
        self.check_both(ok, stdout=b"9\n")
        bad = program(functions, '<let name="small" type="bytes" length="3"/>'
                      '<print value="at3(small)"/><halt/>')
        self.check_both(bad, code=66, stdout=b"", stderr=BOUNDS_MARKER)


class CompileTimeTests(unittest.TestCase):
    """Static argument checks, read target checks and non-Linux HK211_TARGET."""

    CASES = [
        ("scalar-to-bytes",
         program('<function name="f" params="b:bytes" returns="u64">'
                 '<return value="b[0]"/></function>',
                 '<let name="x" type="u64" value="1"/>'
                 '<print value="f(x)"/><halt/>'),
         "function 'f' parameter 'b' requires a bytes buffer; 'x' is u64, not bytes"),
        ("literal-to-bytes",
         program('<function name="f" params="b:bytes" returns="u64">'
                 '<return value="0"/></function>',
                 '<print value="f(5)"/><halt/>'),
         "function 'f' parameter 'b' requires a bytes buffer variable; pass a bytes buffer name"),
        ("subscript-to-bytes",
         program('<function name="f" params="b:bytes" returns="u64">'
                 '<return value="0"/></function>',
                 '<let name="b" type="bytes" length="4"/>'
                 '<print value="f(b[0])"/><halt/>'),
         "function 'f' parameter 'b' requires a bytes buffer variable; pass a bytes buffer name"),
        ("bytes-to-scalar",
         program('<function name="g" params="n:u64" returns="u64">'
                 '<return value="n"/></function>',
                 '<let name="b" type="bytes" length="4"/>'
                 '<print value="g(b)"/><halt/>'),
         "function 'g' parameter 'n' requires u64; pass a u64 value, not bytes buffer 'b'"),
        ("read-into-scalar-param",
         program('<function name="g" params="x:u64" returns="u64">'
                 '<let name="n" type="u64" value="0"/>'
                 '<read into="x" count="n" mode="line"/>'
                 '<return value="x"/></function>',
                 '<print value="g(1)"/><halt/>'),
         "<read> into= must name a declared bytes buffer; 'x' is u64, not a bytes buffer"),
    ]

    def test_wrong_argument_and_read_targets_are_refused(self):
        for name, source, expected in self.CASES:
            with self.subTest(case=name):
                with self.assertRaisesRegex(CompileError, re.escape(expected)):
                    compile_html(source, target="linux")
                with self.assertRaisesRegex(CompileError, re.escape(expected)):
                    lower(source, target="linux")

    def test_bytes_parameter_is_refused_on_kernel_and_user_with_hk211_target(self):
        sources = {
            "kernel": ('<kernel arch="x86_64"><onboot><print>ok</print></onboot>'
                       '<function name="f" params="b:bytes" returns="u64">'
                       '<return value="0"/></function></kernel>'),
            "user": ('<program><function name="f" params="b:bytes" returns="u64">'
                     '<return value="0"/></function>'
                     '<main><print>ok</print><halt/></main></program>'),
        }
        for target, source in sources.items():
            with self.subTest(target=target):
                report = diagnostics.check(source, target=target, file="bytes-ref.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK211_TARGET")
                self.assertIn("bytes is only supported on the Linux target",
                              diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                with self.assertRaisesRegex(CompileError,
                                            "bytes is only supported on the Linux target"):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            "bytes is only supported on the Linux target"):
                    lower(source, target=target)

    def test_bytes_return_is_still_refused(self):
        source = program('<function name="f" params="" returns="bytes">'
                         '<return value="0"/></function>', '<print>ok</print><halt/>')
        with self.assertRaisesRegex(CompileError, "bytes is not a function return type"):
            compile_html(source, target="linux")
        with self.assertRaisesRegex(CompileError, "bytes is not a function return type"):
            lower(source, target="linux")


class IRShapeTests(unittest.TestCase):
    def test_bytes_parameter_is_a_reference_binding_and_call_argument(self):
        source = program(
            '<function name="f" params="b:bytes" returns="u64">'
            '<store name="b" index="0" value="65"/><return value="b[0]"/></function>',
            '<let name="buf" type="bytes" length="4"/>'
            '<print value="f(buf)"/><halt/>')
        ir = lower(source, target="linux")
        function = ir.functions[0]
        self.assertEqual(len(function.params), 1)
        self.assertIsInstance(function.params[0].type, BytesType)
        self.assertIsNone(function.params[0].type.length)
        calls = [expr for expr in ir.expressions() if isinstance(expr, CallIR)]
        self.assertEqual(len(calls), 1)
        argument = calls[0].args[0]
        self.assertIsInstance(argument, VarIR)
        self.assertIsInstance(argument.type, BytesType)
        self.assertEqual(argument.type.length, 4)
        self.assertTrue(diagnostics.check(source, target="linux", file="b.html")["ok"])


if __name__ == "__main__":
    unittest.main()
