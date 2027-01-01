"""Linux target: large numeric arrays in static .bss and array reference params.

On Linux only, a top-level numeric ``<array>`` may hold 1..134,217,728 elements
with up to 65,536 declarations per program, all top-level arrays together
within one 1 GiB static budget (owner decision 2026-12-31; 65,536 elements and
64 declarations before), and arrays above 64 elements live in static memory
(``static`` in generated C, a zero-file-size RW ``.bss`` PT_LOAD in the direct
x86-64 image) instead of the stack. Function and nested-block arrays stay on the
stack at 1..65,536 elements. Numeric arrays can be passed to
functions by reference with ``params="a:u64[]"``; the caller's capacity travels
with the array so every access inside the function is checked exactly as in the
caller (exit 66 ``HTMLK_ARRAY_BOUNDS``). Kernel and Ring3 keep 64 elements, 16
declarations and refuse array reference parameters.
"""
from __future__ import annotations

import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import ArrayType, CallIR, VarIR, lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402
from compiler.native_x86 import BSS_SIZE  # noqa: E402

EXAMPLES = ROOT / "examples"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
SORT_EXAMPLE = EXAMPLES / "sort-input.html"
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"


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


def elf_programs(elf: bytes) -> list[tuple[int, int, int, int, int, int, int, int]]:
    e_phoff = struct.unpack_from("<Q", elf, 32)[0]
    e_phentsize = struct.unpack_from("<H", elf, 54)[0]
    e_phnum = struct.unpack_from("<H", elf, 56)[0]
    return [struct.unpack_from("<IIQQQQQQ", elf, e_phoff + i * e_phentsize)
            for i in range(e_phnum)]


def elf_sections(elf: bytes) -> dict[str, tuple[int, int]]:
    """Section name -> (size, flags) for a 64-bit little-endian ELF."""
    e_shoff = struct.unpack_from("<Q", elf, 40)[0]
    e_shentsize = struct.unpack_from("<H", elf, 58)[0]
    e_shnum = struct.unpack_from("<H", elf, 60)[0]
    e_shstrndx = struct.unpack_from("<H", elf, 62)[0]
    raw = [struct.unpack_from("<IIQQQQIIQQ", elf, e_shoff + i * e_shentsize)
           for i in range(e_shnum)]
    names_at = raw[e_shstrndx][4]
    sections: dict[str, tuple[int, int]] = {}
    for entry in raw:
        name_index, _type, flags, _addr, _offset, size = entry[:6]
        end = elf.index(b"\0", names_at + name_index)
        name = elf[names_at + name_index:end].decode("ascii", "replace")
        sections[name] = (size, flags)
    return sections


class PairMixin:
    """Run one source through N2 and, when available, the generated-C oracle."""

    def check_native(self, source: str, *, code: int = 0, stdout: bytes = b"",
                     stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-large-ref-") as directory:
            observed = run_native(source, Path(directory), stdin)
            self.assertEqual(result_of(observed), (code, stdout, stderr))

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-large-ref-diff-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            self.assertEqual(result_of(native), (code, stdout, stderr))
            if GCC:
                oracle = run_c(source, work, stdin)
                self.assertEqual(result_of(oracle), result_of(native))


class SortExampleTests(unittest.TestCase, PairMixin):
    """examples/sort-input.html: stdin N=50000 heap sort through an array ref."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_n50000_sort_is_byte_identical_and_fast(self):
        values = [((i * 1103515245 + 12345) % 100000003) for i in range(50000)]
        payload = (str(len(values)) + "\n" + "\n".join(map(str, values)) + "\n").encode()
        expected = ("\n".join(map(str, sorted(values))) + "\n").encode()
        source = SORT_EXAMPLE.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-sort-") as directory:
            work = Path(directory)
            started = time.perf_counter()
            native = run_native(source, work, payload)
            native_seconds = time.perf_counter() - started
            self.assertEqual(result_of(native), (0, expected, b""))
            if GCC:
                started = time.perf_counter()
                oracle = run_c(source, work, payload)
                c_seconds = time.perf_counter() - started
                self.assertEqual(result_of(oracle), result_of(native))
                self.assertLess(c_seconds, 30)
            self.assertLess(native_seconds, 30)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_small_edge_sizes(self):
        source = SORT_EXAMPLE.read_text(encoding="utf-8")
        for payload, expected in ((b"0\n", b""), (b"1\n42\n", b"42\n"),
                                  (b"5\n3 1 4 1 5\n", b"1\n1\n3\n4\n5\n")):
            with self.subTest(stdin=payload):
                self.check_native(source, stdout=expected, stdin=payload)


class StaticBssTests(unittest.TestCase):
    """Large Linux arrays live in static .bss with a tiny executable file."""

    LARGE_SOURCE = program(
        "",
        '<array name="items" type="u64" length="65536"/>'
        '<store name="items" index="65535" value="99"/>'
        '<print value="items[0] + items[65535]"/><halt/>')

    def test_native_elf_uses_zero_file_size_bss_and_stays_small(self):
        image = native_x86.compile_source(self.LARGE_SOURCE)
        self.assertLess(len(image.elf), 8 * 1024)
        rw = [h for h in elf_programs(image.elf) if h[0] == 1 and h[1] == 6]
        self.assertEqual(len(rw), 1)
        _, _, _, _, _, filesz, memsz, _ = rw[0]
        self.assertEqual(filesz, 0)
        self.assertEqual(memsz, BSS_SIZE + 8 * 65536)
        self.assertLess(len(image.text) + len(image.data), 4 * 1024)

    def test_generated_c_uses_static_storage_and_bss_not_the_stack(self):
        source = self.LARGE_SOURCE
        c_text = compile_html(source, target="linux")
        self.assertIn("static uint64_t htmlk_v_items[65536] = {0};", c_text)
        self.assertNotIn("\n  uint64_t htmlk_v_items[65536]", c_text)
        if not (GCC and HOST):
            self.skipTest("needs host gcc to inspect the built ELF")
        with tempfile.TemporaryDirectory(prefix="htmlk-large-c-") as directory:
            work = Path(directory)
            (work / "p.c").write_text(c_text, encoding="utf-8")
            binary = work / "program"
            built = subprocess.run(
                ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(work / "p.c"), "-o", str(binary)],
                capture_output=True, text=True, timeout=60, check=False)
            self.assertEqual(built.returncode, 0, built.stderr)
            self.assertLess(binary.stat().st_size, 128 * 1024)
            sections = elf_sections(binary.read_bytes())
            self.assertGreaterEqual(sections[".bss"][0], 8 * 65536)
            executed = subprocess.run([str(binary)], capture_output=True,
                                      timeout=20, check=False)
            self.assertEqual(result_of(executed), (0, b"99\n", b""))

    def test_two_large_arrays_share_the_bss_area_and_stay_zero_initialised(self):
        source = program(
            "",
            '<array name="a" type="u64" length="65"/>'
            '<array name="b" type="u32" length="1000"/>'
            '<store name="a" index="64" value="7"/>'
            '<store name="b" index="999" value="u32(8)"/>'
            '<print value="a[0] + u64(b[0]) + a[64] + u64(b[999])"/><halt/>')
        image = native_x86.compile_source(source)
        rw = [h for h in elf_programs(image.elf) if h[0] == 1 and h[1] == 6][0]
        self.assertEqual(rw[6], BSS_SIZE + 8 * 65 + 8 * 1000)
        with tempfile.TemporaryDirectory(prefix="htmlk-large-ref-") as directory:
            observed = run_native(source, Path(directory))
            self.assertEqual(result_of(observed), (0, b"15\n", b""))

    def test_small_arrays_keep_their_existing_stack_layout(self):
        source = program("", '<array name="a" type="u64" length="64"/>'
                             '<print value="a[0]"/><halt/>')
        c_text = compile_html(source, target="linux")
        self.assertIn("uint64_t htmlk_v_a[64] = {0};", c_text)
        self.assertNotIn("static uint64_t htmlk_v_a[64]", c_text)
        image = native_x86.compile_source(source)
        rw = [h for h in elf_programs(image.elf) if h[0] == 1 and h[1] == 6][0]
        self.assertEqual(rw[6], BSS_SIZE)


class ArrayRefSemanticsTests(unittest.TestCase, PairMixin):
    """Zero-copy mutation, capacity travel, nested forwarding and bounds."""

    FUNCTIONS = """
      <function name="fill" params="a:u64[],base:u64,n:u64" returns="u64">
        <let name="i" type="u64" value="0"/>
        <while test="i &lt; n">
          <store name="a" index="i" value="base + i"/>
          <set name="i" value="i + 1"/>
        </while>
        <return value="n"/>
      </function>
      <function name="bump" params="a:u64[],i:u64,d:u64" returns="u64">
        <store name="a" index="i" value="a[i] + d"/>
        <return value="a[i]"/>
      </function>
      <function name="inner" params="a:u64[],i:u64" returns="u64">
        <store name="a" index="i" value="a[i] * 2"/>
        <return value="a[i]"/>
      </function>
      <function name="outer" params="a:u64[],i:u64" returns="u64">
        <let name="r" type="u64" value="bump(a, i, 1)"/>
        <return value="r + inner(a, i)"/>
      </function>
      <function name="put32" params="a:u32[],i:u64,v:u32" returns="u32">
        <store name="a" index="i" value="v"/>
        <return value="a[i]"/>
      </function>
      <function name="signed64" params="a:i64[],i:u64" returns="i64">
        <store name="a" index="i" value="i64(-7)"/>
        <return value="a[i]"/>
      </function>
    """

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_mutation_is_visible_in_caller_for_different_capacities(self):
        body = (
            '<array name="small" type="u64" length="8"/>'
            '<array name="large" type="u64" length="1000"/>'
            '<let name="a" type="u64" value="fill(small, 10, 8)"/>'
            '<let name="b" type="u64" value="fill(large, 100, 65)"/>'
            '<let name="r1" type="u64" value="outer(small, 3)"/>'
            '<let name="r2" type="u64" value="outer(large, 64)"/>'
            '<print value="r1"/>'
            '<print value="small[3]"/>'
            '<print value="r2"/>'
            '<print value="large[64]"/>'
            '<print value="a + b"/>'
            '<halt/>')
        source = program(self.FUNCTIONS, body)
        # small[3] = 13+1 = 14 then *2 = 28; outer returns 14 + 28 = 42.
        # large[64] = 164+1 = 165 then *2 = 330; outer returns 165 + 330 = 495.
        expected = b"42\n28\n495\n330\n73\n"
        self.check_both(source, stdout=expected)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_nested_forwarding_and_same_function_uses_each_callers_capacity(self):
        functions = self.FUNCTIONS + """
          <function name="read" params="a:u64[],i:u64" returns="u64">
            <return value="a[i]"/>
          </function>
          <function name="write" params="a:u64[],i:u64" returns="u64">
            <store name="a" index="i" value="55"/>
            <return value="a[i]"/>
          </function>
          <function name="at2" params="a:u64[]" returns="u64">
            <return value="a[2]"/>
          </function>
        """
        body = (
            '<array name="small" type="u64" length="3"/>'
            '<array name="large" type="u64" length="1000"/>'
            '<store name="small" index="2" value="11"/>'
            '<store name="large" index="2" value="77"/>'
            '<store name="large" index="999" value="88"/>'
            '<print value="read(small, 2)"/>'
            '<print value="read(large, 999)"/>'
            '<print value="write(large, 999)"/>'
            '<print value="large[999]"/>'
            '<print value="at2(small)"/>'
            '<print value="at2(large)"/>'
            '<halt/>')
        self.check_both(program(functions, body),
                        stdout=b"11\n88\n55\n55\n11\n77\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_u32_and_i64_element_types_travel_by_reference(self):
        body = (
            '<array name="words" type="u32" length="4"/>'
            '<array name="signed" type="i64" length="4"/>'
            '<print value="put32(words, 1, u32(4294967295))"/>'
            '<print value="words[1]"/>'
            '<print value="signed64(signed, 2)"/>'
            '<print value="signed[2]"/>'
            '<halt/>')
        self.check_both(program(self.FUNCTIONS, body),
                        stdout=b"4294967295\n4294967295\n-7\n-7\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_literal_index_inside_function_is_checked_at_runtime_against_capacity(self):
        functions = """
          <function name="at3" params="a:u64[]" returns="u64">
            <return value="a[3]"/>
          </function>
          <function name="set3" params="a:u64[]" returns="u64">
            <store name="a" index="3" value="9"/>
            <return value="a[3]"/>
          </function>
        """
        ok = program(functions, '<array name="large" type="u64" length="4"/>'
                     '<print value="at3(large)"/><print value="set3(large)"/><halt/>')
        self.check_both(ok, stdout=b"0\n9\n")
        bad = program(functions, '<array name="small" type="u64" length="3"/>'
                      '<print value="at3(small)"/><halt/>')
        self.check_both(bad, code=66, stdout=b"", stderr=BOUNDS_MARKER)
        bad_store = program(functions, '<array name="small" type="u64" length="3"/>'
                            '<print value="set3(small)"/><halt/>')
        self.check_both(bad_store, code=66, stdout=b"", stderr=BOUNDS_MARKER)


class ArrayRefBoundsTests(unittest.TestCase, PairMixin):
    """Capacity travels with the parameter: OOB inside a function exits 66."""

    FUNCTIONS = """
      <function name="read" params="a:u64[],i:u64" returns="u64">
        <return value="a[i]"/>
      </function>
      <function name="write" params="a:u64[],i:u64" returns="u64">
        <store name="a" index="i" value="65"/>
        <return value="a[i]"/>
      </function>
      <function name="inner" params="a:u64[]" returns="u64">
        <return value="a[3]"/>
      </function>
      <function name="outer" params="a:u64[]" returns="u64">
        <return value="inner(a)"/>
      </function>
    """

    def fault_source(self, call: str) -> str:
        return program(self.FUNCTIONS,
                       '<array name="small" type="u64" length="3"/>'
                       f'<print value="{call}"/><halt/>')

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_out_of_bounds_inside_function_exits_66(self):
        cases = {
            "read-runtime": self.fault_source("read(small, 3)"),
            "write-runtime": self.fault_source("write(small, 3)"),
            "read-u64-max": self.fault_source("read(small, 18446744073709551615)"),
            "nested-forward": self.fault_source("outer(small)"),
        }
        for name, source in cases.items():
            with self.subTest(case=name):
                self.check_both(source, code=66, stdout=b"", stderr=BOUNDS_MARKER)


class EvaluationOrderTests(unittest.TestCase, PairMixin):
    """C and N2 both evaluate operands, arguments and store indexes left to right."""

    FUNCTIONS = """
      <function name="idx" params="a:u64[]" returns="u64">
        <store name="a" index="1" value="1"/><return value="1"/>
      </function>
      <function name="val" params="a:u64[]" returns="u64">
        <return value="a[1]"/>
      </function>
      <function name="pair" params="x:u64, y:u64" returns="u64">
        <return value="x * 10 + y"/>
      </function>
    """

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_arguments_operators_indexes_and_stores_evaluate_left_to_right(self):
        array = '<array name="a" type="u64" length="4"/>'
        cases = {
            "arguments": (array + '<print value="pair(val(a), idx(a))"/>'
                                 '<print value="a[1]"/><halt/>', b"1\n1\n"),
            "binary-operands": (array + '<print value="val(a) + idx(a) * 0 + val(a)"/>'
                                       '<print value="a[1]"/><halt/>', b"1\n1\n"),
            "store-index-before-value": (array + '<store name="a" index="idx(a)" value="val(a)"/>'
                                                '<print value="a[1]"/><halt/>', b"1\n"),
            "load-index-before-value": (array + '<print value="a[idx(a)]"/>'
                                               '<print value="a[1]"/><halt/>', b"1\n1\n"),
            "comparison-operands": (array + '<if test="val(a) == idx(a)"><print>1</print>'
                                            '<else><print>0</print></else></if>'
                                            '<print value="a[1]"/><halt/>', b"0\n1\n"),
            "short-circuit": (array + '<if test="val(a) == 1 and idx(a) == 1"><print>1</print>'
                                     '<else><print>0</print></else></if>'
                                     '<print value="a[1]"/><halt/>', b"0\n0\n"),
        }
        for name, (body, expected) in cases.items():
            with self.subTest(case=name):
                self.check_both(program(self.FUNCTIONS, body), stdout=expected)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_evaluation_order_is_the_same_for_each_element_type(self):
        for typ in ("u32", "i64", "i32"):
            with self.subTest(type=typ):
                functions = (
                    f'<function name="idx" params="a:{typ}[]" returns="u64">'
                    f'<store name="a" index="1" value="{typ}(7)"/><return value="1"/></function>'
                    f'<function name="val" params="a:{typ}[]" returns="{typ}">'
                    f'<return value="a[1]"/></function>')
                body = (f'<array name="a" type="{typ}" length="4"/>'
                        '<store name="a" index="idx(a)" value="val(a)"/>'
                        '<print value="a[1]"/><halt/>')
                self.check_both(program(functions, body), stdout=b"7\n")


class ReferenceAliasTests(unittest.TestCase, PairMixin):
    """Aliasing a numeric array through two reference parameters stays defined.

    Both parameters name the caller's one storage (no copy), and arguments are
    evaluated left to right, so a write through one parameter is visible through
    the other immediately. These are the deterministic counterparts of the
    fuzzer's ``alias`` scene; generated C and N2 must produce the same bytes.
    """

    FUNCTIONS = """
      <function name="alias" params="x:u64[],y:u64[],i:u64" returns="u64">
        <store name="x" index="i" value="y[i] + 5"/>
        <return value="x[i] * 10 + y[i]"/>
      </function>
      <function name="bump" params="a:u64[],d:u64" returns="u64">
        <store name="a" index="1" value="a[1] + d"/>
        <return value="a[1]"/>
      </function>
      <function name="pair" params="x:u64,y:u64" returns="u64">
        <return value="x * 10 + y"/>
      </function>
    """

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_two_reference_parameters_may_alias_one_array(self):
        body = ('<array name="a" type="u64" length="4"/>'
                '<store name="a" index="1" value="2"/>'
                '<print value="alias(a, a, 1)"/>'
                '<print value="a[1]"/><halt/>')
        self.check_both(program(self.FUNCTIONS, body), stdout=b"77\n7\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_left_to_right_arguments_observe_earlier_alias_writes(self):
        body = ('<array name="a" type="u64" length="4"/>'
                '<store name="a" index="1" value="2"/>'
                '<print value="pair(bump(a, 3), bump(a, 10))"/>'
                '<print value="a[1]"/><halt/>')
        self.check_both(program(self.FUNCTIONS, body), stdout=b"65\n15\n")


class TopLevelImplicitProgramTests(unittest.TestCase, PairMixin):
    """Short <program> form and leading-zero decimal lengths are accepted."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_short_alias_implicit_entrypoint_allows_a_large_top_level_array(self):
        source = ('<program><array name="a" type="u64" length="100"/>'
                  '<store name="a" index="99" value="5"/>'
                  '<print value="a[99]"/></program>')
        self.check_both(source, stdout=b"5\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_leading_zero_array_lengths_are_accepted(self):
        cases = {
            "main-local": (
                '<program><main><array name="a" type="u64" length="0000004"/>'
                '<store name="a" index="3" value="9"/><print value="a[3]"/></main></program>',
                b"9\n"),
            "implicit-large": (
                '<program><array name="a" type="u64" length="000100"/>'
                '<store name="a" index="99" value="8"/><print value="a[99]"/></program>',
                b"8\n"),
        }
        for name, (source, expected) in cases.items():
            with self.subTest(case=name):
                self.assertTrue(diagnostics.check(source, target="linux",
                                                  file="a.html")["ok"])
                self.check_both(source, stdout=expected)


class CompileTimeTests(unittest.TestCase):
    """Limits, target gates and argument checks for Linux arrays/references."""

    def test_linux_top_level_limits_and_rejections(self):
        ok65 = program("", '<array name="a" type="u64" length="65"/>'
                           '<store name="a" index="64" value="5"/>'
                           '<print value="a[64]"/><halt/>')
        self.assertIn("static uint64_t htmlk_v_a[65]",
                      compile_html(ok65, target="linux"))
        self.assertTrue(diagnostics.check(ok65, target="linux", file="a.html")["ok"])
        too_big = program("", '<array name="a" type="u64" length="134217729"/>'
                              '<print value="a[0]"/><halt/>')
        with self.assertRaisesRegex(
                CompileError, r"array length must be a decimal integer between 1 and 134217728"):
            compile_html(too_big, target="linux")
        diagnostic = diagnostics.check(too_big, target="linux", file="a.html")["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
        self.assertIn("1 over the 134217728 limit", diagnostic["hint"])

    def test_linux_array_declaration_count_is_no_longer_64(self):
        # Owner decision 2026-12-31: the count is a 65536 resource ceiling.
        for count, ok in ((64, True), (65, True), (1000, True)):
            source = program("", "".join(f'<array name="a{i}" type="u64" length="1"/>'
                                         for i in range(count))
                             + '<print value="a0[0]"/><halt/>')
            report = diagnostics.check(source, target="linux", file="a.html")
            self.assertEqual(report["ok"], ok, (count, report["diagnostics"]))
            if not ok:
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
                self.assertIn("at most 64", diagnostic["message"])

    def test_function_and_nested_block_arrays_keep_a_stack_cap(self):
        def cases(length):
            return {
                "function": program(
                    '<function name="f" params="n:u64" returns="u64">'
                    f'<array name="a" type="u64" length="{length}"/>'
                    '<return value="a[0]"/></function>',
                    '<print value="f(1)"/><halt/>'),
                "nested-block": program(
                    "", '<if test="1 == 1">'
                        f'<array name="a" type="u64" length="{length}"/>'
                        '<print value="a[0]"/></if><halt/>'),
            }
        for source in cases(65536).values():  # was capped at 64 before 2026-12-31
            compile_html(source, target="linux")
        for name, source in cases(65537).items():
            with self.subTest(case=name):
                with self.assertRaisesRegex(
                        CompileError,
                        r"array length inside a function, a nested block or of struct "
                        r"elements must be between 1 and 65536 .*top-level numeric Linux <array>"):
                    compile_html(source, target="linux")
                with self.assertRaisesRegex(CompileError, "top-level numeric Linux <array>"):
                    lower(source, target="linux")
                report = diagnostics.check(source, target="linux", file="a.html")
                self.assertEqual(report["diagnostics"][0]["code"], "HK301_BOUNDS")

    def test_kernel_and_user_keep_64_elements_and_16_declarations(self):
        long_kernel = ('<kernel arch="x86_64"><onboot>'
                       '<array name="a" type="u64" length="65"/>'
                       '<print value="a[0]"/></onboot></kernel>')
        long_user = ('<program><main><array name="a" type="u64" length="65"/>'
                     '<print value="a[0]"/><halt/></main></program>')
        for target, source in (("kernel", long_kernel), ("user", long_user)):
            with self.subTest(target=target):
                with self.assertRaisesRegex(
                        CompileError, r"array length must be a decimal integer between 1 and 64"):
                    compile_html(source, target=target)
        arrays17 = "".join(f'<array name="a{i}" type="u64" length="1"/>' for i in range(17))
        kernel17 = (f'<kernel arch="x86_64"><onboot>{arrays17}'
                    '<print value="a0[0]"/></onboot></kernel>')
        user17 = (f'<program><main>{arrays17}'
                  '<print value="a0[0]"/><halt/></main></program>')
        for target, source in (("kernel", kernel17), ("user", user17)):
            with self.subTest(target=target, case="17 arrays"):
                with self.assertRaisesRegex(CompileError, "at most 16"):
                    compile_html(source, target=target)

    def test_kernel_and_user_refuse_array_reference_parameters_with_hk211(self):
        sources = {
            "kernel": ('<kernel><onboot><print>ok</print></onboot>'
                       '<function name="f" params="a:u64[]" returns="u64">'
                       '<return value="a[0]"/></function></kernel>'),
            "user": ('<program><function name="f" params="a:u64[]" returns="u64">'
                     '<return value="a[0]"/></function>'
                     '<main><print>ok</print><halt/></main></program>'),
        }
        for target, source in sources.items():
            with self.subTest(target=target):
                report = diagnostics.check(source, target=target, file="array-ref.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK211_TARGET")
                self.assertIn("array reference parameters are only supported on the Linux target",
                              diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                with self.assertRaisesRegex(
                        CompileError, "array reference parameters are only supported on the Linux target"):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(
                        CompileError, "array reference parameters are only supported on the Linux target"):
                    lower(source, target=target)

    def test_wrong_argument_types_are_refused_identically_in_c_and_ir(self):
        cases = [
            ("scalar",
             program('<function name="f" params="a:u64[]" returns="u64">'
                     '<return value="a[0]"/></function>',
                     '<let name="x" type="u64" value="1"/>'
                     '<print value="f(x)"/><halt/>'),
             "function 'f' parameter 'a' requires a u64 array; 'x' is u64, not a u64 array",
             "HK202_TYPE"),
            ("different-element",
             program('<function name="f" params="a:u64[]" returns="u64">'
                     '<return value="a[0]"/></function>',
                     '<array name="x" type="u32" length="4"/>'
                     '<print value="f(x)"/><halt/>'),
             "function 'f' parameter 'a' requires a u64 array; 'x' holds u32 elements, not u64",
             "HK202_TYPE"),
            ("literal",
             program('<function name="f" params="a:u64[]" returns="u64">'
                     '<return value="a[0]"/></function>',
                     '<print value="f(1)"/><halt/>'),
             "function 'f' parameter 'a' requires a u64 array variable; pass an array name",
             "HK202_TYPE"),
            ("element",
             program('<function name="f" params="a:u64[]" returns="u64">'
                     '<return value="a[0]"/></function>',
                     '<array name="x" type="u64" length="4"/>'
                     '<print value="f(x[0])"/><halt/>'),
             "function 'f' parameter 'a' requires a u64 array variable; pass an array name",
             "HK202_TYPE"),
            ("array-to-scalar",
             program('<function name="g" params="n:u64" returns="u64">'
                     '<return value="n"/></function>',
                     '<array name="x" type="u64" length="2"/>'
                     '<print value="g(x)"/><halt/>'),
             "array 'x' requires an indexed element; use x[index]",
             "HK203_ARRAY_SCALAR"),
        ]
        for name, source, expected, code in cases:
            with self.subTest(case=name):
                with self.assertRaisesRegex(CompileError, re.escape(expected)):
                    compile_html(source, target="linux")
                with self.assertRaisesRegex(CompileError, re.escape(expected)):
                    lower(source, target="linux")
                report = diagnostics.check(source, target="linux", file="a.html")
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], code)

    def test_array_reference_return_is_refused(self):
        source = program('<function name="f" params="" returns="u64[]">'
                         '<return value="0"/></function>',
                         '<print>ok</print><halt/>')
        with self.assertRaises(CompileError):
            compile_html(source, target="linux")
        with self.assertRaises(CompileError):
            lower(source, target="linux")


class IRShapeTests(unittest.TestCase):
    def test_array_parameter_is_a_reference_binding_and_call_argument(self):
        source = program(
            '<function name="f" params="a:u64[],i:u64" returns="u64">'
            '<store name="a" index="i" value="65"/><return value="a[i]"/></function>',
            '<array name="buf" type="u64" length="100"/>'
            '<print value="f(buf, 1)"/><halt/>')
        ir = lower(source, target="linux")
        function = ir.functions[0]
        self.assertEqual(len(function.params), 2)
        self.assertIsInstance(function.params[0].type, ArrayType)
        self.assertIsNone(function.params[0].type.length)
        self.assertEqual(function.params[0].type.element.value, "u64")
        static_binding = ir.entry[0].binding
        self.assertIsInstance(static_binding.type, ArrayType)
        self.assertEqual(static_binding.type.length, 100)
        calls = [expr for expr in ir.expressions() if isinstance(expr, CallIR)]
        self.assertEqual(len(calls), 1)
        argument = calls[0].args[0]
        self.assertIsInstance(argument, VarIR)
        self.assertIsInstance(argument.type, ArrayType)
        self.assertEqual(argument.type.length, 100)
        self.assertTrue(diagnostics.check(source, target="linux", file="a.html")["ok"])


if __name__ == "__main__":
    unittest.main()
