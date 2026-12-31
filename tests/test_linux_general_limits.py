"""Linux target: general-purpose program sizes (owner decision 2026-12-31).

A Linux program is an ordinary process, so the small Kernel/Ring3 counts (16
structs of 8 slots, 32 functions, call chains of 8, 16 nesting levels, 64 switch
cases, 1024 AST nodes, 64-element stack arrays, 16 bytes buffers) do not apply
to it. Linux keeps generous compiler-resource ceilings plus the real memory
limits: 1 GiB of static storage for top-level arrays, a 2 MiB static frame
budget along the deepest non-recursive call path, and the 4 MiB recursion
budget. Every program here runs through the generated C oracle and the direct
x86-64 backend and must produce identical bytes; Kernel and Ring3 must still
refuse at their old limits.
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

from compiler import diagnostics, language, native_x86, numeric_types  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402

GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


def program(functions: str, body: str, structs: str = "") -> str:
    return f"<program>{structs}{functions}<main>{body}</main></program>"


def kernel(functions: str, body: str, structs: str = "") -> str:
    return f"<kernel>{structs}{functions}<onboot>{body}<halt/></onboot></kernel>"


def struct_decl(name: str, count: int) -> str:
    fields = "".join(f'<field name="f{i}" type="u64"/>' for i in range(count))
    return f'<struct name="{name}">{fields}</struct>'


def chain_functions(count: int) -> str:
    return "".join(
        f'<function name="g{i}" params="x:u64" returns="u64"><return value="'
        f'{f"g{i + 1}(x + 1)" if i < count - 1 else "x"}"/></function>'
        for i in range(count))


def elseif_chain(count: int) -> str:
    return (f'<let name="x" value="{count - 1}"/><if test="x == 0"><print>zero</print>'
            + "".join(f'<elseif test="x == {i}"><print value="x"/></elseif>'
                      for i in range(1, count)) + "</if>")


def nested_ifs(depth: int) -> str:
    return ('<let name="x" value="1"/>' + '<if test="x == 1">' * depth
            + "<print>deep</print>" + "</if>" * depth)


#: name -> (source, expected stdout). Each stays far above a Kernel/Ring3 count.
ACCEPTED = {
    "struct with 100 slots, passed and returned by value": (
        program('<function name="bump" params="s:S" returns="S"><let name="t" type="S" '
                'value="s"/><set name="t.f99" value="s.f99 + 1"/><return value="t"/>'
                '</function>',
                '<let name="a" type="S"/><set name="a.f99" value="41"/><set name="a.f50" '
                'value="7"/><let name="b" type="S" value="bump(a)"/><print value="b.f99"/>'
                '<print value="b.f50"/><if test="a != b"><print>differ</print></if>',
                struct_decl("S", 100)),
        b"42\n7\ndiffer\n"),
    "struct array with 40-slot elements": (
        program("", '<array name="ps" type="S" length="300"/><set name="ps[299].f39" '
                'value="9"/><let name="i" type="u64" value="299"/><print value="ps[i].f39"/>'
                '<print value="ps[0].f39"/>', struct_decl("S", 40)),
        b"9\n0\n"),
    "40 structs nested 6 deep": (
        program("", '<let name="v" type="L5"/><set name="v.n.n.n.n.n.f0" value="5"/>'
                '<print value="v.n.n.n.n.n.f0"/>',
                struct_decl("L0", 2) + "".join(
                    f'<struct name="L{i}"><field name="n" type="L{i - 1}"/>'
                    f'<field name="k" type="u64"/></struct>' for i in range(1, 6))
                + "".join(struct_decl(f"Extra{i}", 1) for i in range(34))),
        b"5\n"),
    "100 functions in one non-recursive chain": (
        program(chain_functions(100), '<print value="g0(0)"/>'), b"99\n"),
    "40 element nesting levels": (program("", nested_ifs(40)), b"deep\n"),
    "1500-branch elseif chain": (program("", elseif_chain(1500)), b"1499\n"),
    "300 switch cases": (
        program("", '<let name="x" value="257"/><switch expr="x">' + "".join(
            f'<case value="{i}"><print value="x + {i}"/></case>' for i in range(300))
            + "<default><print>none</print></default></switch>"),
        b"514\n"),
    "100 arrays and 20 bytes buffers": (
        program("", "".join(f'<array name="a{i}" type="u64" length="3"/>' for i in range(100))
                + "".join(f'<let name="s{i}" type="bytes" length="8" text="ab"/>'
                          for i in range(20))
                + '<store name="a99" index="2" value="7"/><print value="a99[2]"/>'
                  '<print value="s19" length="2"/>'),
        b"7\nab\n"),
    "8-million-element static array": (
        program("", '<array name="big" type="u64" length="8000000"/>'
                    '<store name="big" index="7999999" value="3"/>'
                    '<print value="big[7999999] + big[0]"/>'),
        b"3\n"),
    "65536-element stack array in a function and a nested block": (
        program('<function name="f" params="k:u64" returns="u64"><array name="b" type="u64" '
                'length="65536"/><store name="b" index="k" value="k + 1"/><return value="b[k]"/>'
                "</function>",
                '<print value="f(65535)"/><if test="true"><array name="c" type="i32" '
                'length="1000" /><store name="c" index="999" value="-3"/><print value="c[999]"/>'
                "</if>"),
        b"65536\n-3\n"),
    "array value list above 64": (
        program("", '<array name="v" values="' + ",".join(str(i) for i in range(200))
                + '"/><print value="v[199]"/>'),
        b"199\n"),
    "5000-byte print text": (program("", "<print>" + "x" * 5000 + "</print>"),
                             b"x" * 5000 + b"\n"),
}


class LinuxAcceptsGeneralPurposeSizes(unittest.TestCase):
    def test_every_program_compiles_for_linux(self):
        for name, (source, _expected) in ACCEPTED.items():
            with self.subTest(name):
                compile_html(source, target="linux")
                lower(source, target="linux")

    @unittest.skipUnless(HOST and GCC, "needs x86-64 Linux and gcc to run both backends")
    def test_generated_c_and_direct_backend_agree(self):
        for name, (source, expected) in ACCEPTED.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as raw:
                work = Path(raw)
                (work / "p.c").write_text(compile_html(source, target="linux"), encoding="utf-8")
                built = subprocess.run(
                    ["gcc", "-std=c11", "-O1", "-Wall", "-Wextra", "-Werror",
                     str(work / "p.c"), "-o", str(work / "c")],
                    capture_output=True, text=True, timeout=120, check=False)
                self.assertEqual(built.returncode, 0, built.stderr[-2000:])
                c_run = subprocess.run([str(work / "c")], capture_output=True,
                                       timeout=60, check=False)
                native_x86.compile_source(source).write(work / "n")
                n_run = subprocess.run([str(work / "n")], capture_output=True,
                                       timeout=60, check=False)
                self.assertEqual((c_run.returncode, c_run.stdout), (0, expected))
                self.assertEqual((n_run.returncode, n_run.stdout, n_run.stderr),
                                 (c_run.returncode, c_run.stdout, c_run.stderr))


class BoundedTargetsKeepTheirLimits(unittest.TestCase):
    """Kernel and Ring3 still refuse at the old counts, with the same codes."""

    CASES = {
        "9 struct fields": (kernel("", "<print>x</print>", struct_decl("S", 9)),
                            r"<struct> supports at most 8 fields"),
        "17 structs": (kernel("", "<print>x</print>",
                              "".join(struct_decl(f"S{i}", 1) for i in range(17))),
                       r"at most 16 <struct> definitions"),
        "33 functions": (kernel("".join(
            f'<function name="q{i}" params="" returns="u64"><return value="1"/></function>'
            for i in range(33)), "<print>x</print>"), r"at most 32 functions"),
        "call depth 9": (kernel(chain_functions(9), '<print value="g0(0)"/>'),
                         r"function call depth exceeds 8"),
        "17 nesting levels": (kernel("", nested_ifs(17)),
                              r"deeply nested elements \(element nesting is limited to 16"),
        "65 switch cases": (kernel("", '<let name="x" value="1"/><switch expr="x">' + "".join(
            f'<case value="{i}"><print>c</print></case>' for i in range(65)) + "</switch>"),
            r"at most 64 <case>"),
        "17 arrays": (kernel("", "".join(f'<array name="a{i}" type="u64" length="1"/>'
                                         for i in range(17)) + "<print>x</print>"),
                      r"at most 16 bounded arrays"),
        "65-element array": (kernel("", '<array name="a" type="u64" length="65"/>'
                                        "<print>x</print>"),
                             r"between 1 and 64"),
    }

    def test_kernel_and_user_refuse(self):
        for target in ("kernel", "user"):
            for name, (source, pattern) in self.CASES.items():
                with self.subTest(target=target, case=name):
                    with self.assertRaisesRegex(CompileError, pattern):
                        compile_html(source, target=target)
                    result = diagnostics.check(source, target=target, file="t.html")
                    expected = "HK110_SWITCH" if "switch" in name else "HK301_BOUNDS"
                    self.assertEqual(result["diagnostics"][0]["code"], expected)

    def test_the_same_struct_compiles_for_linux(self):
        compile_html(program("", '<let name="p" type="S"/><print value="p.f8"/>',
                             struct_decl("S", 9)), target="linux")


class LinuxMemoryLimitsStayReal(unittest.TestCase):
    def assert_bounds(self, source: str, pattern: str) -> None:
        with self.assertRaisesRegex(CompileError, pattern):
            compile_html(source, target="linux")
        result = diagnostics.check(source, target="linux", file="t.html")
        self.assertEqual(result["diagnostics"][0]["code"], "HK301_BOUNDS")
        self.assertTrue(result["diagnostics"][0]["hint"])

    def test_static_arrays_share_one_gib(self):
        self.assert_bounds(
            program("", f'<array name="a" type="u64" length="{language.MAX_LINUX_ARRAY_LENGTH}"/>'
                        '<array name="b" type="u64" length="65"/><print value="a[0]"/>'),
            r"over the 1073741824-byte \(1 GiB\) static budget")

    def test_stack_arrays_stay_bounded(self):
        self.assert_bounds(
            program("", '<if test="true"><array name="c" type="u64" length="65537"/>'
                        '<print value="c[0]"/></if>'),
            r"because it lives on the stack")

    def test_deep_chain_of_large_frames_is_refused(self):
        frames = "".join(
            f'<function name="h{i}" params="k:u64" returns="u64"><array name="b" type="u64" '
            f'length="65536"/><return value="{f"h{i + 1}(k)" if i < 4 else "b[k]"} + b[k]"/>'
            f"</function>" for i in range(5))
        self.assert_bounds(program(frames, '<print value="h0(1)"/>'),
                           r"main -> h0 -> h1 -> h2 -> h3 -> h4 needs about [0-9]+ bytes "
                           r"of stack, over the 2097152-byte \(2 MiB\) static frame budget")

    def test_recursive_frame_larger_than_the_recursion_budget(self):
        structs = struct_decl("S", 4096)
        fn = ('<function name="r" params="n:u64" returns="u64"><array name="b" type="S" '
              'length="200"/><if test="n == 0"><return value="0"/></if>'
              '<return value="r(n - 1)"/></function>')
        self.assert_bounds(program(fn, '<print value="r(1)"/>', structs),
                           r"larger than the whole 4 MiB recursion stack budget|static frame budget|lives on the stack")

    def test_runaway_nesting_is_a_located_error_not_a_crash(self):
        old = numeric_types.COMPILER_RECURSION_LIMIT
        numeric_types.COMPILER_RECURSION_LIMIT = 1200
        try:
            with self.assertRaisesRegex(CompileError, "nests too deeply for the compiler"):
                native_x86.compile_source(program("", elseif_chain(3000)))
        finally:
            numeric_types.COMPILER_RECURSION_LIMIT = old
        result = diagnostics.diagnostic_from(CompileError(language.DEEP_NESTING_ERROR),
                                             source=None, target="linux")
        self.assertEqual(result.code, "HK301_BOUNDS")


class DescribePublishesLinuxLimits(unittest.TestCase):
    def test_limits_block(self):
        limits = diagnostics.describe()["limits"]
        self.assertEqual(limits["struct_slots"], 8)
        self.assertEqual(limits["linux_struct_slots"], language.MAX_LINUX_STRUCT_FIELDS)
        self.assertEqual(limits["linux_functions"], language.MAX_LINUX_FUNCTIONS)
        self.assertEqual(limits["linux_static_array_bytes"], 1 << 30)
        self.assertEqual(limits["linux_chain_stack_budget"], 2 * 1024 * 1024)
        self.assertGreater(limits["linux_ast_nodes"], limits["ast_nodes"])


if __name__ == "__main__":
    unittest.main()
