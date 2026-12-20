"""DX features: void functions + <call>, signed i32/i64 indexes, Linux 6 params.

Covers the three ergonomics gaps found while writing HTMLK by hand:

* ``returns="void"`` functions and the ``<call value="fn(a, b)"/>`` statement
  (a scalar-returning call may also discard its result; existing ``<let>``
  calls are unchanged).
* ``i32``/``i64`` array and bytes indexes: a constant out-of-range index is
  still a compile error, while a signed runtime value that is negative or at
  or above the length faults with exit 66 and ``HTMLK_ARRAY_BOUNDS`` exactly
  like a too-large unsigned index, in generated C and the direct backend.
* On the Linux target only, functions accept up to six parameters through the
  System V registers rdi, rsi, rdx, rcx, r8, r9; kernel and Ring3 keep four.
"""
from __future__ import annotations

import platform
import random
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
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import Type, lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402

EXAMPLES = ROOT / "examples"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
BOUNDS = b"HTMLK_ARRAY_BOUNDS\n"
OVERFLOW = b"HTMLK_STACK_OVERFLOW\n"
QUICKSORT = EXAMPLES / "quicksort-input.html"


def program(functions: str, body: str) -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=60, check=False)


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
                          timeout=60, check=False)


class PairMixin:
    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-dx-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            expected = (code, stdout, stderr)
            self.assertEqual((native.returncode, native.stdout, native.stderr), expected)
            if GCC:
                oracle = run_c(source, work, stdin)
                self.assertEqual(
                    (oracle.returncode, oracle.stdout, oracle.stderr), expected)


class CallStatementTests(unittest.TestCase, PairMixin):
    VOID_FILL = (
        '<function name="fill" params="a:u64[],n:u64" returns="void">'
        '<let name="i" type="u64" value="0"/>'
        '<while test="i &lt; n"><store name="a" index="i" value="i * 3 + 1"/>'
        '<set name="i" value="i + 1"/></while></function>')

    def test_void_function_and_call_statement(self):
        source = program(
            self.VOID_FILL,
            '<array name="xs" type="u64" length="4"/><call value="fill(xs, u64(4))"/>'
            '<print value="xs[0]"/><print value="xs[3]"/><halt/>')
        self.check_both(source, stdout=b"1\n10\n")

    def test_call_statement_may_discard_a_scalar_result(self):
        source = program(
            '<function name="twice" params="x:u64" returns="u64">'
            '<return value="x * 2"/></function>',
            '<let name="n" type="u64" value="5"/><call value="twice(n)"/>'
            '<call value="twice(twice(n))"/><print value="n"/><halt/>')
        self.check_both(source, stdout=b"5\n")

    def test_call_statement_inside_function_and_void_recursion(self):
        source = program(
            '<function name="emit" params="a:u64[],n:u64" returns="void">'
            '<if test="n &gt; 0"><store name="a" index="n - 1" value="n"/>'
            '<call value="emit(a, n - 1)"/></if></function>',
            '<array name="xs" type="u64" length="4"/><call value="emit(xs, u64(4))"/>'
            '<print value="xs[0] + xs[3]"/><halt/>')
        self.check_both(source, stdout=b"5\n")

    def test_void_function_mistakes_are_positions_and_shared_by_both_fronts(self):
        cases = [
            (program('<function name="v" params="" returns="void">'
                     '<return value="1"/></function>', '<print>ok</print><halt/>'),
             "has no value to return"),
            (program('<function name="v" params="" returns="void"/>',
                     '<let name="x" type="u64" value="v()"/><print value="x"/><halt/>'),
             "returns void and has no value"),
            (program('<function name="v" params="" returns="void"/>',
                     '<print value="v()"/><halt/>'),
             "returns void and has no value"),
            (program('<function name="f" params="x:u64" returns="u64">'
                     '<return value="x"/></function>',
                     '<call value="u64(1)"/><print>ok</print><halt/>'),
             "<call> takes one function call expression"),
            (program('<function name="f" params="x:u64" returns="u64">'
                     '<return value="x"/></function>',
                     '<call value="f(1) + 1"/><print>ok</print><halt/>'),
             "<call> takes one function call expression"),
            (program('<struct name="P"><field name="x" type="u64"/></struct>'
                     '<function name="mk" params="" returns="P"><let name="p" type="P"/>'
                     '<return value="p"/></function>',
                     '<call value="mk()"/><print>ok</print><halt/>'),
             "struct-returning function produces a value"),
        ]
        for source, fragment in cases:
            with self.subTest(fragment=fragment):
                with self.assertRaisesRegex(CompileError, fragment):
                    compile_html(source, target="linux")
                with self.assertRaisesRegex(CompileError, fragment):
                    lower(source, target="linux")

    def test_let_call_form_is_unchanged(self):
        source = program(
            '<function name="inc" params="x:u64" returns="u64">'
            '<return value="x + 1"/></function>',
            '<let name="y" type="u64" value="inc(41)"/><print value="y"/><halt/>')
        self.assertIn("uint64_t htmlk_v_y = htmlk_fn_inc(UINT64_C(41));",
                      compile_html(source, target="linux"))
        self.check_both(source, stdout=b"42\n")

    def test_quicksort_example_sorts_random_input_c_and_n2_identically(self):
        if not HOST:
            self.skipTest("the direct x86-64 backend runs on x86-64 Linux only")
        random.seed(20261221)
        values = [random.randint(-1000, 1000) for _ in range(600)]
        payload = (str(len(values)) + "\n" + "\n".join(map(str, values)) + "\n").encode()
        expected = "".join(f"{value}\n" for value in sorted(values)).encode()
        self.check_both(QUICKSORT.read_text(encoding="utf-8"),
                        stdout=expected, stdin=payload)

    def test_quicksort_example_sorted_20000_is_bounded_stack_overflow(self):
        if not HOST:
            self.skipTest("the direct x86-64 backend runs on x86-64 Linux only")
        payload = (str(20000) + "\n" + "\n".join(map(str, range(20000))) + "\n").encode()
        self.check_both(QUICKSORT.read_text(encoding="utf-8"),
                        code=68, stderr=OVERFLOW, stdin=payload)


class SignedIndexTests(unittest.TestCase, PairMixin):
    def test_i64_and_i32_indexes_are_checked_at_runtime(self):
        for kind, index in (("i64", "1"), ("i32", "1"), ("i64", "-1"),
                            ("i32", "-1"), ("i64", "4"), ("i32", "4")):
            with self.subTest(kind=kind, index=index):
                source = program(
                    "",
                    f'<array name="a" type="u64" length="4"/>'
                    f'<store name="a" index="1" value="42"/>'
                    f'<let name="i" type="{kind}" value="{index}"/>'
                    f'<print value="a[i]"/><halt/>')
                if index == "1":
                    self.check_both(source, stdout=b"42\n")
                else:
                    self.check_both(source, code=66, stderr=BOUNDS)

    def test_signed_expression_index_and_bytes_read_write(self):
        source = program(
            '<function name="peek" params="b:bytes,i:i64" returns="u64">'
            '<return value="b[i]"/></function>',
            '<let name="s" type="bytes" length="4" text="abcd"/>'
            '<let name="hi" type="i64" value="4"/>'
            '<print value="peek(s, hi - 1)"/>'
            '<let name="one" type="i32" value="1"/>'
            '<store name="s" index="one" value="90"/>'
            '<print value="s[one]"/><halt/>')
        self.check_both(source, stdout=b"100\n90\n")

    def test_signed_bytes_index_negative_faults(self):
        source = program(
            '',
            '<let name="s" type="bytes" length="4" text="abcd"/>'
            '<let name="i" type="i64" value="0 - 1"/>'
            '<print value="s[i]"/><halt/>')
        self.check_both(source, code=66, stderr=BOUNDS)

    def test_signed_index_struct_array_field_and_store(self):
        source = program(
            '<struct name="P"><field name="x" type="i64"/></struct>',
            '<array name="pts" type="P" length="3"/>'
            '<let name="i" type="i64" value="2"/>'
            '<set name="pts[i].x" value="-7"/>'
            '<print value="pts[2].x"/><halt/>')
        self.check_both(source, stdout=b"-7\n")

    def test_signed_struct_array_index_negative_faults(self):
        source = program(
            '<struct name="P"><field name="x" type="i64"/></struct>',
            '<array name="pts" type="P" length="3"/>'
            '<let name="i" type="i64" value="0 - 1"/>'
            '<set name="pts[i].x" value="1"/><print>unreachable</print><halt/>')
        self.check_both(source, code=66, stderr=BOUNDS)

    def test_constant_negative_literal_stays_a_compile_error_in_both_fronts(self):
        cases = [
            (program("", '<array name="a" type="u64" length="2"/><print value="a[-1]"/><halt/>'),
             r"array index -1 out of bounds for length 2"),
            (program("", '<let name="s" type="bytes" length="4"/><print value="s[-1]"/><halt/>'),
             r"bytes index -1 out of bounds for length 4"),
            (program("", '<array name="a" type="u64" length="2"/>'
                         '<let name="f" type="bool" value="1 == 1"/>'
                         '<print value="a[f]"/><halt/>'),
             "array index must be u32/u64/i32/i64 or an integer literal"),
        ]
        for source, fragment in cases:
            with self.subTest(fragment=fragment):
                with self.assertRaisesRegex(CompileError, fragment):
                    compile_html(source, target="linux")
                with self.assertRaisesRegex(CompileError, fragment):
                    lower(source, target="linux")

    def test_constant_folded_signed_index_in_range_is_accepted(self):
        source = program(
            "",
            '<array name="a" type="u64" length="4"/><store name="a" index="1" value="9"/>'
            '<let name="i" type="i64" value="0"/>'
            '<print value="a[i64(i + 1)]"/><halt/>')
        self.check_both(source, stdout=b"9\n")


class SixParameterTests(unittest.TestCase, PairMixin):
    SIX = "a:u64,b:u64,c:u64,d:u64,e:u64,f:u64"
    SIX_FUNCTION = (
        f'<function name="mix" params="{SIX}" returns="u64">'
        '<return value="a + b*2 + c*3 + d*4 + e*5 + f*6"/></function>')

    def test_six_parameters_linux_c_and_n2(self):
        source = program(
            self.SIX_FUNCTION,
            '<print value="mix(1,2,3,4,5,6)"/><halt/>')
        self.check_both(source, stdout=b"91\n")

    def test_six_parameters_recursion_and_array_reference(self):
        source = program(
            '<function name="rec" params="n:u64,p:u64,q:u64,r:u64,s:u64,t:u64" '
            'returns="u64" max_depth="100"><if test="n &lt;= 1">'
            '<return value="p + q + r + s + t"/></if>'
            '<return value="rec(n - 1, q, r, s, t, p) + n"/></function>'
            '<function name="fill" params="a:u64[],x:u64,y:u64,z:u64,w:u64,v:u64" '
            'returns="u64"><store name="a" index="0" value="x + y + z + w + v"/>'
            '<return value="a[0]"/></function>',
            '<array name="arr" type="u64" length="4"/>'
            '<print value="fill(arr, 1, 2, 3, 4, 5)"/><print value="arr[0]"/>'
            '<print value="rec(5, 1, 2, 3, 4, 5)"/><halt/>')
        self.check_both(source, stdout=b"15\n15\n29\n")

    def test_six_input_parameters_for_real_sysv_registers(self):
        source = program(
            f'<function name="sub" params="{self.SIX}" returns="u64">'
            '<return value="a - b - c - d - e - f"/></function>',
            '<print value="sub(100, 1, 2, 3, 4, 5)"/><halt/>')
        self.check_both(source, stdout=b"85\n")

    def test_six_parameters_mixed_struct_bytes_and_array_reference(self):
        source = program(
            '<struct name="P"><field name="x" type="i64"/><field name="y" type="i64"/></struct>'
            '<function name="mix" params="p:P,buf:bytes,a:u64[],x:u64,y:u64,z:u64" returns="u64">'
            '<store name="buf" index="0" value="65"/>'
            '<store name="a" index="1" value="x + y + z + u64(p.x) + u64(p.y) + buf[0]"/>'
            '<return value="a[1]"/></function>'
            '<function name="late" params="a:u64,b:u64,c:u64,d:u64,buf:bytes,arr:u64[]" returns="u64">'
            '<store name="buf" index="0" value="a"/>'
            '<store name="arr" index="2" value="b + c + d + buf[0]"/>'
            '<return value="arr[2]"/></function>',
            '<let name="p" type="P"/><set name="p.x" value="10"/><set name="p.y" value="-3"/>'
            '<let name="buf" type="bytes" length="4"/><array name="arr" type="u64" length="4"/>'
            '<print value="mix(p, buf, arr, 1, 2, 3)"/>'
            '<let name="buf2" type="bytes" length="4"/><array name="arr2" type="u64" length="4"/>'
            '<print value="late(1, 2, 3, 4, buf2, arr2)"/>'
            '<print value="buf[0]"/><print value="arr[1]"/><print value="arr2[2]"/><halt/>')
        self.check_both(source, stdout=b"78\n10\n65\n78\n10\n")

    def test_ir_carries_six_parameters(self):
        source = program(self.SIX_FUNCTION, '<print value="mix(1,2,3,4,5,6)"/><halt/>')
        lowered = lower(source, target="linux")
        fn = lowered.function("mix")
        self.assertEqual(len(fn.params), 6)
        self.assertIs(fn.return_type, Type.U64)

    def test_seventh_parameter_rejected_on_linux(self):
        source = program(
            f'<function name="f" params="{self.SIX},g:u64" returns="u64">'
            '<return value="a"/></function>',
            '<print value="f(1,2,3,4,5,6,7)"/><halt/>')
        for front in (lambda: compile_html(source, target="linux"),
                      lambda: lower(source, target="linux")):
            with self.assertRaisesRegex(CompileError, "parameters exceed limit of 6"):
                front()

    def test_kernel_and_user_keep_four_parameter_limit(self):
        signature = "a:u64,b:u64,c:u64,d:u64,e:u64"
        five_function = (f'<function name="f" params="{signature}" returns="u64">'
                         '<return value="a"/></function>')
        kernel_source = (f'<kernel arch="x86_64">{five_function}'
                         '<onboot><print value="1"/></onboot></kernel>')
        user_source = (f'<program>{five_function}<main><print value="1"/><halt/>'
                       '</main></program>')
        with self.assertRaisesRegex(CompileError, "parameters exceed limit of 4"):
            compile_html(kernel_source, target="kernel")
        with self.assertRaisesRegex(CompileError, "parameters exceed limit of 4"):
            compile_html(user_source, target="user")
        with self.assertRaisesRegex(CompileError, "parameters exceed limit of 4"):
            lower(user_source, target="user")

    def test_four_parameters_still_work_on_kernel_and_user(self):
        four = ('<function name="f" params="a:u64,b:u64,c:u64,d:u64" returns="u64">'
                '<return value="a + b + c + d"/></function>')
        kernel_source = (f'<kernel arch="x86_64">{four}'
                         '<onboot><print value="f(1,2,3,4)"/></onboot></kernel>')
        user_source = (f'<program>{four}<main><print value="f(1,2,3,4)"/><halt/>'
                       '</main></program>')
        self.assertIn("uint64_t htmlk_fn_f(uint64_t htmlk_v_a, uint64_t htmlk_v_b, "
                      "uint64_t htmlk_v_c, uint64_t htmlk_v_d)",
                      compile_html(kernel_source, target="kernel"))
        self.assertIn("uint64_t htmlk_fn_f(uint64_t htmlk_v_a, uint64_t htmlk_v_b, "
                      "uint64_t htmlk_v_c, uint64_t htmlk_v_d)",
                      compile_html(user_source, target="user"))
        native_x86.compile_kernel_source(kernel_source)
        native_x86.compile_user_source(user_source)


if __name__ == "__main__":
    unittest.main()
