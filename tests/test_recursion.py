"""Linux target: bounded recursion on <function> (Step 3).

Linux allows direct and mutual recursion with one shared 4 MiB stack budget.
Both generated C and the direct N2 x86-64 backend enforce the same per-function
``max_depth`` (default ``min(16384, 4194304 // frame_size)``): exceeding it
flushes stdout first, writes ``HTMLK_STACK_OVERFLOW\\n`` to stderr and exits 68.
Kernel and Ring3 keep refusing cycles and ``max_depth=`` by name.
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

from compiler import diagnostics, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.language import (  # noqa: E402
    CompileError, MAX_DEFAULT_DEPTH, MAX_STACK_BUDGET, parse,
)

GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
EXAMPLE = ROOT / "examples" / "recursion-fib.html"
OVERFLOW = b"HTMLK_STACK_OVERFLOW\n"


def program(functions: str, body: str) -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=30, check=False)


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
                          timeout=30, check=False)


def result_of(process: subprocess.CompletedProcess) -> tuple[int, bytes, bytes]:
    return process.returncode, process.stdout, process.stderr


class PairMixin:
    """Run one source through N2 and, when available, the generated-C oracle."""

    def check_native(self, source: str, *, code: int = 0, stdout: bytes = b"",
                     stderr: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-recursion-") as directory:
            observed = run_native(source, Path(directory))
            self.assertEqual(result_of(observed), (code, stdout, stderr))

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-recursion-diff-") as directory:
            work = Path(directory)
            native = run_native(source, work)
            self.assertEqual(result_of(native), (code, stdout, stderr))
            if GCC:
                oracle = run_c(source, work)
                self.assertEqual(result_of(oracle), result_of(native))


FIB = """
  <function name="fib" params="n:u64" returns="u64">
    <if test="n &lt; 2"><return value="n"/></if>
    <return value="fib(n - 1) + fib(n - 2)"/>
  </function>
"""

SUM_TO = """
  <function name="sum_to" params="n:u64" returns="u64">
    <if test="n == 0"><return value="0"/></if>
    <return value="n + sum_to(n - 1)"/>
  </function>
"""

EVEN_ODD = """
  <function name="is_even" params="n:u64" returns="bool" max_depth="{limit}">
    <if test="n == 0"><return value="true"/></if>
    <return value="is_odd(n - 1)"/>
  </function>
  <function name="is_odd" params="n:u64" returns="bool" max_depth="{limit}">
    <if test="n == 0"><return value="false"/></if>
    <return value="is_even(n - 1)"/>
  </function>
"""


class ExampleTests(unittest.TestCase, PairMixin):
    EXPECTED = b"832040\n12502500\n"

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_direct_backend_runs_the_example(self):
        self.check_native(EXAMPLE.read_text(encoding="utf-8"), stdout=self.EXPECTED)

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_generated_c_matches_the_direct_backend(self):
        self.check_both(EXAMPLE.read_text(encoding="utf-8"), stdout=self.EXPECTED)


class CompletionBarTests(unittest.TestCase, PairMixin):
    """Recursive fib(30), default-depth sum_to(5000), overflow at N+1."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_recursive_fibonacci_30(self):
        source = program(FIB, '<print value="fib(30)"/><halt/>')
        self.check_both(source, stdout=b"832040\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_depth_5000_recursive_sum_uses_default_max_depth(self):
        source = program(SUM_TO, '<print value="sum_to(5000)"/><halt/>')
        parsed = parse(source, target="linux")
        function = parsed.functions["sum_to"]
        self.assertTrue(function.recursive)
        self.assertEqual(function.frame_size, 80)
        self.assertEqual(function.max_depth,
                         min(MAX_DEFAULT_DEPTH, MAX_STACK_BUDGET // function.frame_size))
        self.assertGreaterEqual(function.max_depth, 5000)
        self.check_both(source, stdout=b"12502500\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_custom_max_depth_succeeds_at_n_and_exits_68_at_n_plus_one(self):
        functions = """
          <function name="count" params="n:u64" returns="u64" max_depth="64">
            <if test="n == 0"><return value="1"/></if>
            <return value="count(n - 1) + 1"/>
          </function>
        """
        # count(63) makes 64 active calls (n = 63..0): exactly max_depth.
        ok = program(functions, '<print value="count(63)"/><halt/>')
        self.check_both(ok, stdout=b"64\n")
        # count(64) enters call 65: stdout printed before the overflow is flushed.
        overflow = program(
            functions,
            '<print value="count(63)"/><print>before</print>'
            '<print value="count(64)"/><halt/>')
        self.check_both(overflow, code=68, stdout=b"64\nbefore\n", stderr=OVERFLOW)


class MutualRecursionTests(unittest.TestCase, PairMixin):
    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_is_even_and_is_odd_normal_calls(self):
        body = (
            '<let name="r" type="u64" value="0"/>'
            '<if test="is_even(10)"><set name="r" value="r + 1"/></if>'
            '<if test="is_odd(10)"><set name="r" value="r + 2"/></if>'
            '<if test="is_even(7)"><set name="r" value="r + 4"/></if>'
            '<if test="is_odd(7)"><set name="r" value="r + 8"/></if>'
            '<print value="r"/><halt/>')
        source = program(EVEN_ODD.format(limit=MAX_DEFAULT_DEPTH), body)
        self.check_both(source, stdout=b"9\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_mutual_recursion_overflow_exits_68_and_flushes_stdout(self):
        functions = EVEN_ODD.format(limit=20)
        body = (
            '<let name="r" type="u64" value="0"/>'
            '<if test="is_even(10)"><set name="r" value="1"/></if>'
            '<print value="r"/><print>before</print>'
            '<if test="is_even(50)"><set name="r" value="2"/></if>'
            '<print value="r"/><halt/>')
        # max_depth=20: is_even(10) needs 11 calls (succeeds); is_even(50)
        # crosses the shared counter on call 21 (exit 68).
        self.check_both(program(functions, body), code=68,
                        stdout=b"1\nbefore\n", stderr=OVERFLOW)


class ReferenceParameterRecursionTests(unittest.TestCase, PairMixin):
    REF_FUNCTIONS = """
      <function name="bsearch" params="a:u64[],lo:u64,hi:u64,target:u64" returns="u64">
        <if test="lo &gt;= hi"><return value="0"/></if>
        <let name="mid" value="lo + (hi - lo) / 2"/>
        <if test="a[mid] == target"><return value="mid + 1"/></if>
        <if test="a[mid] &lt; target"><return value="bsearch(a, mid + 1, hi, target)"/></if>
        <return value="bsearch(a, lo, mid, target)"/>
      </function>
      <function name="fill_desc" params="buf:bytes,n:u64" returns="u64">
        <if test="n == 0"><return value="0"/></if>
        <store name="buf" index="n - 1" value="65 + ((n - 1) % 26)"/>
        <return value="fill_desc(buf, n - 1)"/>
      </function>
      <function name="byte_sum" params="buf:bytes,n:u64" returns="u64">
        <if test="n == 0"><return value="0"/></if>
        <return value="buf[n - 1] + byte_sum(buf, n - 1)"/>
      </function>
    """

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_recursive_binary_search_and_bytes_transform(self):
        body = (
            '<array name="vals" values="1,3,5,7,9,11,13,15"/>'
            '<let name="buf" type="bytes" length="10"/>'
            '<let name="ignored" type="u64" value="fill_desc(buf, 10)"/>'
            '<print value="bsearch(vals, 0, 8, 13)"/>'
            '<print value="bsearch(vals, 0, 8, 8)"/>'
            '<print value="bsearch(vals, 0, 8, 1)"/>'
            '<print value="buf" length="10" newline="false"/>'
            '<print value="byte_sum(buf, 10)"/>'
            '<halt/>')
        source = program(self.REF_FUNCTIONS, body)
        # byte_sum sums the ASCII bytes of "ABCDEFGHIJ".
        total = sum(b"ABCDEFGHIJ")
        self.check_both(source, stdout=b"7\n0\n1\nABCDEFGHIJ" + str(total).encode() + b"\n")

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_locals_and_orders_before_and_after_recursive_calls(self):
        functions = """
          <function name="mix" params="n:u64" returns="u64">
            <if test="n == 0"><return value="0"/></if>
            <let name="u" type="u64" value="n * 2"/>
            <let name="a" value="n + mix(n - 1)"/>
            <let name="b" value="mix(n - 1) + n"/>
            <return value="u + a + b"/>
          </function>
        """

        def mix(n: int) -> int:
            return 0 if n == 0 else 2 * n + (n + mix(n - 1)) + (mix(n - 1) + n)

        body = '<print value="mix(5)"/><print value="mix(12)"/><halt/>'
        self.check_both(program(functions, body),
                        stdout=f"{mix(5)}\n{mix(12)}\n".encode())


class BoundaryAndDiagnosticTests(unittest.TestCase):
    def compile_error(self, source: str, target: str = "linux") -> CompileError:
        with self.assertRaises(CompileError) as raised:
            compile_html(source, target=target)
        with self.assertRaises(CompileError):
            lower(source, target=target)
        return raised.exception

    def test_parse_and_ir_carry_the_same_recursion_limit(self):
        source = program(SUM_TO, '<print value="sum_to(5000)"/><halt/>')
        function = parse(source, target="linux").functions["sum_to"]
        ir_function = lower(source, target="linux").function("sum_to")
        self.assertEqual(function.frame_size % 16, 0)
        self.assertEqual(function.max_depth,
                         min(MAX_DEFAULT_DEPTH, MAX_STACK_BUDGET // function.frame_size))
        self.assertTrue(ir_function.recursive)
        self.assertEqual(ir_function.frame_size, function.frame_size)
        self.assertEqual(ir_function.max_depth, function.max_depth)

        explicit = program(
            SUM_TO.replace('returns="u64">', 'returns="u64" max_depth="5000">'),
            '<print value="sum_to(5000)"/><halt/>')
        chosen = parse(explicit, target="linux").functions["sum_to"]
        self.assertEqual(chosen.max_depth, 5000)
        self.assertEqual(lower(explicit, target="linux").function("sum_to").max_depth, 5000)

    def test_explicit_max_depth_over_4_mib_budget_is_a_compile_error(self):
        source = program(
            SUM_TO.replace('returns="u64">', 'returns="u64" max_depth="100000">'),
            '<print value="sum_to(1)"/><halt/>')
        frame = parse(program(SUM_TO, '<print value="sum_to(1)"/><halt/>'),
                      target="linux").functions["sum_to"].frame_size
        allowed = MAX_STACK_BUDGET // frame
        error = self.compile_error(source)
        message = str(error)
        self.assertIn("4 MiB", message)
        self.assertIn(str(MAX_STACK_BUDGET), message)
        self.assertIn(f"frame size is {frame}", message)
        self.assertIn("max_depth=100000", message)
        self.assertIn(f"maximum max_depth is {allowed}", message)
        report = diagnostics.check(source, target="linux", file="recursion.html")
        self.assertFalse(report["ok"])
        self.assertEqual(report["diagnostics"][0]["code"], "HK301_BOUNDS")
        self.assertIn("4 MiB", report["diagnostics"][0]["hint"])

    def test_exact_max_depth_budget_boundary_is_accepted(self):
        frame = parse(program(SUM_TO, '<print value="sum_to(1)"/><halt/>'),
                      target="linux").functions["sum_to"].frame_size
        allowed = MAX_STACK_BUDGET // frame
        ok = program(
            SUM_TO.replace('returns="u64">', f'returns="u64" max_depth="{allowed}">'),
            '<print value="sum_to(1)"/><halt/>')
        compile_html(ok, target="linux")
        self.assertEqual(lower(ok, target="linux").function("sum_to").max_depth, allowed)
        over = program(
            SUM_TO.replace('returns="u64">', f'returns="u64" max_depth="{allowed + 1}">'),
            '<print value="sum_to(1)"/><halt/>')
        self.assertIn("maximum max_depth", str(self.compile_error(over)))

    def test_invalid_max_depth_literals_are_refused(self):
        for value in ("0", "00", "-1", "abc", "", "1.5", " 12", "+5"):
            with self.subTest(value=value):
                source = program(
                    SUM_TO.replace('returns="u64">',
                                   f'returns="u64" max_depth="{value}">'),
                    '<print value="sum_to(1)"/><halt/>')
                error = self.compile_error(source)
                self.assertIn("max_depth must be a positive decimal integer literal",
                              str(error))
                report = diagnostics.check(source, target="linux", file="recursion.html")
                self.assertEqual(report["diagnostics"][0]["code"], "HK102_ATTRS")

    def test_large_local_buffer_lowers_the_default_depth_within_budget(self):
        source = program("""
          <function name="deep" params="n:u64" returns="u64">
            <let name="buf" type="bytes" length="1024"/>
            <if test="n == 0"><return value="0"/></if>
            <return value="deep(n - 1)"/>
          </function>
        """, '<print value="deep(1)"/><halt/>')
        function = parse(source, target="linux").functions["deep"]
        self.assertLess(function.max_depth, MAX_DEFAULT_DEPTH)
        self.assertEqual(function.max_depth, MAX_STACK_BUDGET // function.frame_size)
        self.assertLessEqual(function.max_depth * function.frame_size, MAX_STACK_BUDGET)
        compile_html(source, target="linux")
        native_x86.compile_source(source)

    def test_kernel_and_user_refuse_recursion_and_max_depth_with_hk211(self):
        recursive = FIB.replace('returns="u64">', 'returns="u64">')
        cases = {
            "kernel": (
                '<kernel><onboot><print value="fib(2)"/><halt/></onboot>'
                + recursive + "</kernel>",
                '<kernel><onboot><print>ok</print></onboot>'
                '<function name="f" params="n:u64" returns="u64" max_depth="10">'
                '<return value="0"/></function></kernel>',
            ),
            "user": (
                '<program>' + recursive
                + '<main><print value="fib(2)"/><print>ok</print><halt/></main></program>',
                '<program><function name="f" params="n:u64" returns="u64" max_depth="10">'
                '<return value="0"/></function>'
                '<main><print value="f(2)"/><print>ok</print><halt/></main></program>',
            ),
        }
        for target, (recursion_source, depth_source) in cases.items():
            with self.subTest(target=target, case="recursion"):
                error = self.compile_error(recursion_source, target=target)
                self.assertIn("recursive function calls", str(error))
                report = diagnostics.check(recursion_source, target=target,
                                           file="recursion.html")
                self.assertEqual(report["diagnostics"][0]["code"], "HK211_TARGET")
                self.assertTrue(report["diagnostics"][0]["hint"])
                if target == "kernel":
                    with self.assertRaises(CompileError):
                        native_x86.compile_kernel_source(recursion_source)
                else:
                    with self.assertRaises(CompileError):
                        native_x86.compile_user_source(recursion_source)
            with self.subTest(target=target, case="max_depth"):
                error = self.compile_error(depth_source, target=target)
                self.assertIn("max_depth is only supported on the Linux target",
                              str(error))
                report = diagnostics.check(depth_source, target=target,
                                           file="recursion.html")
                self.assertEqual(report["diagnostics"][0]["code"], "HK211_TARGET")
                self.assertTrue(report["diagnostics"][0]["hint"])


if __name__ == "__main__":
    unittest.main()
