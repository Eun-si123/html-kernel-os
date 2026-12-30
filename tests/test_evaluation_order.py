"""Linux generated C and N2 evaluate call arguments, operands and stores left to right.

Generated C used to bind operands to ``htmlk_seq_*`` temporaries only when a
call had a ``bytes`` or array reference parameter.  Calls that can still fault
(division by zero, array bounds) were emitted as plain C expressions, so GCC's
unspecified operand order could pick a different fault than N2's documented
left-to-right order.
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
from compiler.htmlk import compile_html  # noqa: E402

GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
DIV_ZERO = b"HTMLK_DIVIDE_BY_ZERO\n"
BOUNDS = b"HTMLK_ARRAY_BOUNDS\n"

HELPERS = (
    '<function name="d" params="a:u64,b:u64" returns="u64">'
    '<return value="a / b"/></function>'
    '<function name="g" params="x:u64,y:u64" returns="u64">'
    '<return value="x+y"/></function>'
    '<function name="h" params="x:u64" returns="u64">'
    '<return value="x"/></function>'
)


def program(body: str, functions: str = HELPERS) -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path) -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], capture_output=True, timeout=30, check=False)


def run_c(source: str, work: Path, opt: str) -> subprocess.CompletedProcess:
    c_path = work / f"program{opt}.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / f"cprogram{opt}"
    built = subprocess.run(
        ["gcc", "-std=c11", opt, "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary)], capture_output=True, timeout=30, check=False)


class EvaluationOrderParityTests(unittest.TestCase):
    def check_both(self, source: str, code: int, marker: bytes) -> str:
        with tempfile.TemporaryDirectory(prefix="htmlk-order-") as directory:
            work = Path(directory)
            observed = run_native(source, work)
            self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                             (code, b"", marker))
            generated = compile_html(source, target="linux")
            if GCC:
                for opt in ("-O0", "-O2"):
                    with self.subTest(opt=opt):
                        built = run_c(source, work, opt)
                        self.assertEqual(
                            (built.returncode, built.stdout, built.stderr),
                            (observed.returncode, observed.stdout, observed.stderr))
            return generated

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_call_arguments_evaluate_left_to_right(self):
        prelude = ('<let name="z" type="u64" value="0"/>'
                   '<let name="bad" type="u64" value="99"/>'
                   '<array name="a" type="u64" length="4"/>')
        cases = {
            "divide-first": ("g(d(1, z), a[bad])", 65, DIV_ZERO),
            "bounds-first": ("g(a[bad], d(1, z))", 66, BOUNDS),
            "nested-arguments": ("h(g(a[bad], d(1, z)))", 66, BOUNDS),
        }
        for name, (call, code, marker) in cases.items():
            with self.subTest(case=name):
                generated = self.check_both(program(prelude + f'<print value="{call}"/>'
                                                    '<halt/>'), code, marker)
                self.assertIn("htmlk_seq_", generated)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_store_index_before_value(self):
        prelude = ('<let name="z" type="u64" value="0"/>'
                   '<let name="bad" type="u64" value="99"/>'
                   '<let name="buf" type="bytes" length="4"/>'
                   '<array name="a" type="u64" length="4"/>')
        cases = {
            "bytes-index-call": (
                '<store name="buf" index="d(1, z)" value="a[bad]"/>'
                '<print value="buf[0]"/>', 65, DIV_ZERO),
            "array-index-call": (
                '<store name="a" index="d(1, z)" value="a[bad]"/>'
                '<print value="a[0]"/>', 65, DIV_ZERO),
            "array-index-guard": (
                '<let name="i" type="u64" value="5"/>'
                '<store name="a" index="i" value="1 / z"/>'
                '<print value="a[0]"/>', 66, BOUNDS),
        }
        for name, (body, code, marker) in cases.items():
            with self.subTest(case=name):
                generated = self.check_both(program(prelude + body + '<halt/>'),
                                            code, marker)
                self.assertIn("htmlk_seq_", generated)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_function_body_store_and_set_index_before_value(self):
        functions = HELPERS + (
            '<function name="t" params="z:u64,bad:u64" returns="u64">'
            '<array name="a" type="u64" length="4"/>'
            '<store name="a" index="d(1, z)" value="a[bad]"/>'
            '<return value="a[0]"/></function>'
            '<struct name="Point"><field name="x" type="u64"/></struct>'
            '<function name="s" params="z:u64,bad:u64" returns="u64">'
            '<array name="pts" type="Point" length="2"/>'
            '<set name="pts[bad].x" value="d(1, z)"/>'
            '<return value="pts[0].x"/></function>'
        )
        cases = {
            "function-store": ('<print value="t(0, 99)"/>', 65, DIV_ZERO),
            "function-set": ('<print value="s(0, 99)"/>', 66, BOUNDS),
        }
        for name, (body, code, marker) in cases.items():
            with self.subTest(case=name):
                generated = self.check_both(program(body + '<halt/>', functions),
                                            code, marker)
                self.assertIn("htmlk_seq_", generated)


if __name__ == "__main__":
    unittest.main()
