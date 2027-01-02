"""N2 performance passes: R14 recursion depth, branchless conditional increment,
multiply-high constant division, call-free array-view register caching, block-
local loop counter homes, direct homed compares and byte addressing, rotated
unbounded <while> loops, byte RMW, and pooled magic reciprocal constants.

Every transformation is Linux-only and must keep the exact language semantics:
unsigned wrap, signed comparisons, fault order, overflow exit 68 with flushed
stdout, and byte-identical Ring3/kernel output. The tests below check the
encoding, the arithmetic over boundary values, and the observable behaviour.
"""
from __future__ import annotations

from pathlib import Path
import platform
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import native_x86  # noqa: E402
from compiler.ir import CompareIR, ConvertIR, IfIR, LetIR, lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    BSS_CALL_DEPTH, RAX, RBX, RCX, RDX, RDI, RSI, R8, R9, R10, R12, R13, R14,
    R15, RBP,
    TWO_DIGIT_TABLE, U64_DIV10_MAGIC, U64_DIV10_SHIFT, U64_DIV100_MAGIC,
    _ALU, _ALU_RM, _Assembler, _CodeGen,
    _loop_variable_homes, _make_frame, _register_locals,
    _unsigned_magic_divisor, compile_kernel_source, compile_source,
    compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
OVERFLOW = b"HTMLK_STACK_OVERFLOW\n"
DIVIDE_MARKER = b"HTMLK_DIVIDE_BY_ZERO\n"
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
UINT64_MAX = (1 << 64) - 1
UINT32_MAX = (1 << 32) - 1


def native_program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, argv: tuple[str, ...] = (),
               stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    compile_source(source).write(binary)
    return subprocess.run([str(binary), *argv], input=stdin, capture_output=True,
                          timeout=30, check=False)


def generated(source: str, **kwargs):
    ir = lower(source, target="linux")
    gen = _CodeGen(ir, **kwargs)
    gen.run()
    return gen


def function_region(gen, name: str):
    """Emitted bytes and branch kinds for one generated function."""
    code = bytes(gen.asm.code)
    labels = gen.asm._labels
    start = labels[gen._function_labels[name]]
    helper_positions = [labels[item] for item in gen._helper_labels.values()]
    after = [pos for pos in helper_positions if pos > start]
    end = min(after) if after else len(code)
    region = bytearray(code[start:end])
    branches = [(offset - start, kind) for offset, kind in gen.asm.branches
                if start <= offset < end]
    return bytes(region), branches


def encoded(action) -> bytes:
    """Bytes of one instruction encoded the way the optimized Linux emitter does."""
    asm = _Assembler(compact_frame=True, compact_immediates=True, relax_branches=True)
    action(asm)
    return bytes(asm.code)


class MagicDivisionMathTests(unittest.TestCase):
    def test_eligible_and_fallback_divisors(self) -> None:
        for d in (3, 5, 6, 9, 10, 11, 12, 15, 20, 26, 65535, 100000003):
            self.assertIsNotNone(_unsigned_magic_divisor(d), d)
        for d in (1, 2, 4, 8, 16, 7, 14, 21, 23, 25, 100, 127, 1000, 2 ** 31 - 1):
            self.assertIsNone(_unsigned_magic_divisor(d), d)

    def test_formula_matches_floor_for_boundaries_and_samples(self) -> None:
        rng = random.Random(20261220)
        divisors = [d for d in range(2, 400) if _unsigned_magic_divisor(d)] + [
            65535, 100000003, 2 ** 31 - 1]
        common = {0, 1, 2, 3, 9, 10, 11, 99, 100, 101, 2 ** 31 - 1, 2 ** 31,
                  2 ** 32 - 1, 2 ** 32, 2 ** 32 + 1, 2 ** 63 - 1, 2 ** 63,
                  2 ** 64 - 2, 2 ** 64 - 1}
        for d in divisors:
            magic = _unsigned_magic_divisor(d)
            if magic is None:
                continue
            M, s = magic
            self.assertLess(M, 1 << 64)
            points = set(common)
            points.update({d - 1, d, d + 1, 2 * d - 1, 2 * d,
                           (1 << 64) // d * d - 1, (1 << 64) // d * d,
                           (1 << 64) // d * d + 1})
            points.update(rng.randrange(0, 1 << 64) for _ in range(64))
            for x in points:
                if not 0 <= x < 1 << 64:
                    continue
                self.assertEqual((x * M) >> (64 + s), x // d, (d, M, s, x))

    def test_decimal_printer_reciprocal_matches_floor(self) -> None:
        for x in (0, 1, 9, 10, 11, 99, 100, 101, 10 ** 18,
                  2 ** 63 - 1, 2 ** 63, UINT64_MAX - 1, UINT64_MAX):
            self.assertEqual((x * U64_DIV10_MAGIC) >> (64 + U64_DIV10_SHIFT), x // 10)


class MagicDivisionEncodingTests(unittest.TestCase):
    def test_unsigned_constant_division_uses_multiply_high_without_div(self) -> None:
        for width, value in (("u64", "123456789"), ("u32", "123456")):
            for op in ("/", "%"):
                with self.subTest(width=width, op=op):
                    source = native_program(
                        f'<let name="x" type="{width}" value="{value}"/>'
                        f'<print value="x {op} 26"/>')
                    image = compile_source(source)
                    self.assertIn(bytes.fromhex("48 f7 e1"), image.text)   # MUL RCX
                    self.assertNotIn(bytes.fromhex("48 f7 f1"), image.text)  # no DIV RCX
                    self.assertNotIn(DIVIDE_MARKER, image.data)

    def test_fallback_divisors_and_signed_division_keep_div_or_idiv(self) -> None:
        u64_fallback = compile_source(native_program(
            '<let name="x" type="u64" value="123456789"/>'
            '<print value="x % 7"/>'))
        self.assertIn(bytes.fromhex("48 f7 f1"), u64_fallback.text)     # DIV RCX
        wide_fallback = compile_source(native_program(
            '<let name="x" type="u64" value="123456789"/>'
            '<print value="x / 2147483649"/>'))
        self.assertIn(bytes.fromhex("48 f7 f1"), wide_fallback.text)
        signed = compile_source(native_program(
            '<let name="x" type="i64" value="-123456789"/>'
            '<print value="x / 26"/>'))
        self.assertIn(bytes.fromhex("48 f7 f9"), signed.text)           # IDIV RCX

    def test_print_helper_uses_the_decimal_reciprocal(self) -> None:
        image = compile_source(native_program('<let name="x" type="u64" value="5"/>'
                                              '<print value="x"/>'))
        # N2.55: the reciprocal is one .data word named by MUL's memory operand
        # instead of a ten-byte MOVABS into RCX.  A print outside any loop keeps
        # the one-digit helper (N2.70's two-digit table is loop-only).
        self.assertIn(bytes.fromhex("48 f7 25"), image.text)            # MUL [RIP+disp]
        self.assertIn(U64_DIV10_MAGIC.to_bytes(8, "little"), image.data)
        self.assertNotIn(TWO_DIGIT_TABLE, image.data)
        self.assertNotIn(bytes.fromhex("48 b9 cd cc cc cc cc cc cc cc"), image.text)
        self.assertNotIn(bytes.fromhex("48 f7 f1"), image.text)         # no DIV RCX


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class MagicDivisionExecutionTests(unittest.TestCase):
    @staticmethod
    def truncating(a: int, b: int) -> int:
        q = abs(a) // abs(b)
        return -q if (a < 0) != (b < 0) else q

    def test_u64_u32_boundaries_match_exact_arithmetic(self) -> None:
        values = [0, 1, 2, 3, 4, 5, 6, 9, 10, 11, 25, 26, 27, 51, 52, 53,
                  99, 100, 101, 127, 128, 255, 256,
                  2147483647, 2147483648, 2147483649,
                  4294967295, 4294967296, 4294967297,
                  9223372036854775807, 9223372036854775808,
                  18446744073709551614, UINT64_MAX]
        divisors = (3, 5, 10, 26, 100000003, 7)
        body = ['<let name="x" type="u64" value="0"/>']
        expected: list[str] = []
        for x in values:
            body.append(f'<set name="x" value="{x}"/>')
            for d in divisors:
                if d == 100000003 and x not in (0, 1, 2 ** 63, UINT64_MAX):
                    continue
                body.append(f'<print value="x / {d}"/>')
                body.append(f'<print value="x % {d}"/>')
                expected.append(str(x // d))
                expected.append(str(x % d))
        source = native_program("".join(body) + "<halt/>")
        with tempfile.TemporaryDirectory(prefix="htmlk-magic-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual(observed.returncode, 0, observed.stderr)
        self.assertEqual(observed.stderr, b"")
        self.assertEqual(observed.stdout.decode().splitlines(), expected)

        u32_values = [0, 1, 25, 26, 27, 51, 52, 99, 100, 101,
                      2147483647, 2147483648, 4294967294, UINT32_MAX]
        body = ['<let name="w" type="u32" value="0"/>']
        expected = []
        for w in u32_values:
            body.append(f'<set name="w" value="{w}"/>')
            for d in (3, 26):
                body.append(f'<print value="w / {d}"/>')
                body.append(f'<print value="w % {d}"/>')
                expected.extend((str(w // d), str(w % d)))
        source = native_program("".join(body) + "<halt/>")
        with tempfile.TemporaryDirectory(prefix="htmlk-magic-u32-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual(observed.returncode, 0, observed.stderr)
        self.assertEqual(observed.stdout.decode().splitlines(), expected)

    def test_signed_and_zero_divisor_paths_are_unchanged(self) -> None:
        values = [0, 1, -1, 7, -7, 25, -25, 26, -26, 27, -27,
                  2 ** 31 - 1, -(2 ** 31), 2 ** 63 - 1, -(2 ** 63)]
        body = ['<let name="x" type="i64" value="0"/>']
        expected: list[str] = []
        for x in values:
            body.append(f'<set name="x" value="{x}"/>')
            for d in (3, 26):
                body.append(f'<print value="x / {d}"/>')
                body.append(f'<print value="x % {d}"/>')
                expected.extend((str(self.truncating(x, d)), str(x - self.truncating(x, d) * d)))
        source = native_program("".join(body) + "<halt/>")
        with tempfile.TemporaryDirectory(prefix="htmlk-magic-signed-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual(observed.returncode, 0, observed.stderr)
        self.assertEqual(observed.stdout.decode().splitlines(), expected)

        zero = native_program('<let name="x" type="u64" value="5"/>'
                              '<let name="z" type="u64" value="0"/>'
                              '<print value="x % z"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-magic-zero-") as directory:
            fault = run_native(zero, Path(directory))
        self.assertEqual((fault.returncode, fault.stdout, fault.stderr),
                         (65, b"", DIVIDE_MARKER))


class ConditionalIncrementTests(unittest.TestCase):
    LOOP = ('<program><function name="mix" params="x:u64" returns="u64">'
            '<let name="v" value="x"/><repeat times="64">'
            '<if test="(v &amp; 1) == 0"><set name="v" value="v + {delta}"/></if>'
            '</repeat><return value="v"/></function>'
            '<main><print value="mix(20261212)"/><halt/></main></program>')

    def test_single_increment_if_has_setcc_and_no_data_branch(self) -> None:
        for delta in (1, 2, 4, 8):
            with self.subTest(delta=delta):
                gen = generated(self.LOOP.format(delta=delta))
                region, branches = function_region(gen, "mix")
                # Repeat count-down has one conditional back edge and no JMP.
                self.assertEqual([kind for _, kind in branches], ["jcc"])
                self.assertIn(bytes.fromhex("0f 94"), region)          # SETE
                # AND spare, 1 with any byte-register encoding (REX optional).
                self.assertTrue(any(region[i] == 0x83
                                    and (region[i + 1] & 0xF8) == 0xE0
                                    and region[i + 2] == 1
                                    for i in range(len(region) - 2)))

    def test_non_qualifying_shapes_keep_their_branch(self) -> None:
        shapes = [
            self.LOOP.format(delta=3),
            self.LOOP.format(delta=16),
            ('<program><function name="mix" params="x:u64" returns="u64">'
             '<let name="v" type="u32" value="u32(x)"/><repeat times="64">'
             '<if test="(v &amp; 1) == 0"><set name="v" value="v + 1"/></if>'
             '</repeat><return value="u64(v)"/></function>'
             '<main><print value="mix(20261212)"/><halt/></main></program>'),
            ('<program><function name="mix" params="x:u64" returns="u64">'
             '<let name="v" value="x"/><repeat times="64">'
             '<if test="(v &amp; 1) == 0"><set name="v" value="v + 1"/>'
             '<set name="v" value="v + 1"/></if>'
             '</repeat><return value="v"/></function>'
             '<main><print value="mix(20261212)"/><halt/></main></program>'),
            ('<program><function name="mix" params="x:u64" returns="u64">'
             '<let name="v" value="x"/><let name="w" value="1"/><repeat times="64">'
             '<if test="(v &amp; 1) == 0"><set name="v" value="w + 1"/></if>'
             '</repeat><return value="v + w"/></function>'
             '<main><print value="mix(20261212)"/><halt/></main></program>'),
        ]
        for source in shapes:
            _, branches = function_region(generated(source), "mix")
            self.assertGreaterEqual(sum(1 for _, kind in branches if kind == "jcc"), 2)

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_mixed_homes_slots_signed_unsigned_and_wrap(self) -> None:
        source = native_program(
            '<let name="s0" type="u64" value="0"/>'
            '<let name="s1" type="u64" value="0"/>'
            '<let name="s2" type="u64" value="0"/>'
            '<let name="s3" type="u64" value="0"/>'
            '<let name="s4" type="u64" value="0"/>'
            '<let name="a" type="i64" value="-5"/>'
            '<let name="b" type="i64" value="-3"/>'
            '<let name="u" type="u64" value="18446744073709551615"/>'
            '<for name="i" from="0" to="20">'
            '<if test="(i &amp; 1) == 0"><set name="s0" value="s0 + 1"/></if>'
            '<if test="i &gt; 10"><set name="s1" value="s1 + 2"/></if>'
            '<if test="i &lt; 5"><set name="s2" value="s2 + 4"/></if>'
            '<if test="i &gt;= 15"><set name="s3" value="s3 + 8"/></if>'
            '<if test="i != 7"><set name="s4" value="s4 + 1"/></if>'
            '</for>'
            '<if test="a &lt; b"><set name="a" value="a + 8"/></if>'
            '<if test="a &lt; b"><set name="a" value="a + 8"/></if>'
            '<if test="u &gt; 1"><set name="u" value="u + 1"/></if>'
            '<if test="u &gt; 1"><set name="u" value="u + 1"/></if>'
            '<print value="s0"/><print value="s1"/><print value="s2"/>'
            '<print value="s3"/><print value="s4"/><print value="a"/>'
            '<print value="u"/><halt/>')
        # <for from="0" to="20"> includes both endpoints (0..20).
        ticks = range(0, 21)
        expected = [str(sum(1 for i in ticks if i % 2 == 0)),
                    str(2 * sum(1 for i in ticks if i > 10)),
                    str(4 * sum(1 for i in ticks if i < 5)),
                    str(8 * sum(1 for i in ticks if i >= 15)),
                    str(sum(1 for i in ticks if i != 7)),
                    "3", "0"]
        with tempfile.TemporaryDirectory(prefix="htmlk-cond-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual(observed.returncode, 0, observed.stderr)
        self.assertEqual(observed.stdout.decode().splitlines(), expected)

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_compare_operand_order_and_faults(self) -> None:
        functions = (
            '<function name="left" params="t:u64[]" returns="u64">'
            '<store name="t" index="1" value="1"/>'
            '<store name="t" index="0" value="10"/>'
            '<return value="1"/></function>'
            '<function name="right" params="t:u64[]" returns="u64">'
            '<store name="t" index="0" value="20"/>'
            '<return value="2"/></function>')
        source = native_program(
            '<array name="t" type="u64" length="2"/>'
            '<let name="x" type="u64" value="5"/>'
            '<if test="left(t) &lt; right(t)"><set name="x" value="x + 4"/></if>'
            '<print value="x"/>'
            '<for name="j" from="0" to="1"><print value="t[j]"/></for>'
            '<halt/>', functions)
        with tempfile.TemporaryDirectory(prefix="htmlk-cond-order-") as directory:
            observed = run_native(source, Path(directory))
        # left writes t[1]=1,t[0]=10; right then writes t[0]=20. A reversed
        # evaluation order would leave t[0]=10 instead of 20.
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"9\n20\n1\n", b""))

        bounds = native_program(
            '<array name="a" values="1,2,3"/>'
            '<let name="x" type="u64" value="0"/>'
            '<let name="i" type="u64" value="9"/>'
            '<if test="a[i] &lt; a[0]"><set name="x" value="x + 1"/></if>'
            '<print value="x"/>')
        divide = native_program(
            '<let name="x" type="u64" value="5"/>'
            '<let name="z" type="u64" value="0"/>'
            '<if test="(x / z) &lt; 1"><set name="x" value="x + 1"/></if>'
            '<print value="x"/>')
        for source, code, marker in ((bounds, 66, BOUNDS_MARKER),
                                     (divide, 65, DIVIDE_MARKER)):
            with self.subTest(code=code), \
                    tempfile.TemporaryDirectory(prefix="htmlk-cond-fault-") as directory:
                fault = run_native(source, Path(directory))
                self.assertEqual((fault.returncode, fault.stdout, fault.stderr),
                                 (code, b"", marker))

        # The right operand still faults after a side-effect-free left operand.
        right_fault = native_program(
            '<array name="a" values="1,2,3"/>'
            '<let name="x" type="u64" value="0"/>'
            '<let name="i" type="u64" value="9"/>'
            '<if test="a[0] &lt; a[i]"><set name="x" value="x + 1"/></if>'
            '<print value="x"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-cond-right-") as directory:
            fault = run_native(right_fault, Path(directory))
        self.assertEqual((fault.returncode, fault.stdout, fault.stderr),
                         (66, b"", BOUNDS_MARKER))


class ViewCacheTests(unittest.TestCase):
    SOURCE = (
        '<program><function name="bump" params="a:u64[],n:u64" returns="u64">'
        '<let name="s" type="u64" value="0"/>'
        '<for name="i" from="0" to="3">'
        '<store name="a" index="i" value="a[i] + i"/>'
        '<set name="s" value="s + a[i]"/>'
        '</for><return value="s"/></function>'
        '<main><array name="v" values="1,2,3,4"/>'
        '<print value="bump(v,4)"/>'
        '<for name="j" from="0" to="3"><print value="v[j]"/></for>'
        '<halt/></main></program>')

    def test_call_free_array_ref_frame_caches_view_in_two_registers(self) -> None:
        ir = lower(self.SOURCE, target="linux")
        fn = ir.functions[0]
        frame = _make_frame(fn.body, fn.params, register_locals=True, call_free=True,
                            compact_layout=True)
        self.assertIsNotNone(frame.views)
        pair = frame.views[fn.params[0].id]
        self.assertEqual(len(pair), 2)
        self.assertTrue(set(pair) <= set(frame.homes()))
        for reg in pair:
            self.assertNotIn(reg, (frame.registers or {}).values())
        not_call_free = _make_frame(fn.body, fn.params, register_locals=True,
                                    call_free=False, compact_layout=True)
        self.assertIsNone(not_call_free.views)
        # A bytes reference parameter keeps its frame pair, not a view cache.
        bytes_fn = lower(
            '<program><function name="f" params="b:bytes" returns="u64">'
            '<return value="b[0]"/></function>'
            '<main><print value="1"/><halt/></main></program>', target="linux").functions[0]
        bytes_frame = _make_frame(bytes_fn.body, bytes_fn.params,
                                  register_locals=True, call_free=True,
                                  compact_layout=True)
        self.assertIsNone(bytes_frame.views)

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_view_reads_writes_and_bounds_fault(self) -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-view-") as directory:
            observed = run_native(self.SOURCE, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"16\n1\n3\n5\n7\n", b""))
        fault_source = self.SOURCE.replace('from="0" to="3"', 'from="0" to="4"')
        with tempfile.TemporaryDirectory(prefix="htmlk-view-fault-") as directory:
            fault = run_native(fault_source, Path(directory))
        self.assertEqual((fault.returncode, fault.stdout, fault.stderr),
                         (66, b"", BOUNDS_MARKER))


class RecursionRegisterTests(unittest.TestCase):
    FIB = (
        '<program><function name="fib" params="n:u64" returns="u64">'
        '<if test="n &lt; 2"><return value="n"/></if>'
        '<return value="fib(n - 1) + fib(n - 2)"/></function>'
        '<main><print value="fib(15)"/><halt/></main></program>')
    WALK = (
        '<program><function name="walk" params="n:u64,a:u64,b:u64,c:u64" '
        'returns="u64" max_depth="30">'
        '<let name="x" value="a + b"/><let name="y" value="b + c"/>'
        '<if test="n == 0"><return value="x + y"/></if>'
        '<return value="walk(n - 1, a + 1, b + 2, c + 3) + x + y"/>'
        '</function><main>{body}</main></program>')

    @staticmethod
    def walk(n: int, a: int, b: int, c: int) -> int:
        x, y = a + b, b + c
        if n == 0:
            return x + y
        return RecursionRegisterTests.walk(n - 1, a + 1, b + 2, c + 3) + x + y

    def test_recursive_program_reserves_r14_and_drops_bss_depth_access(self) -> None:
        gen = generated(self.FIB)
        self.assertIs(gen._depth_register, native_x86.R14)
        code = bytes(gen.asm.code)
        self.assertIn(bytes.fromhex("49 ff c6"), code)   # INC R14
        self.assertIn(bytes.fromhex("49 ff ce"), code)   # DEC R14
        self.assertFalse(any(fix.kind == "ripbss" and fix.data == BSS_CALL_DEPTH
                             for fix in gen.asm._fixups))
        plain = generated(native_program('<print value="1"/>'))
        self.assertIsNone(plain._depth_register)
        self.assertNotIn(bytes.fromhex("49 ff c6"), bytes(plain.asm.code))

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_walk_with_many_homes_and_arg_register_reservation(self) -> None:
        # <input arg> reserves R15 and recursion reserves R14; the recursive
        # function still has six live scalars competing for homes.
        source = self.WALK.format(
            body='<input name="n" type="u64" arg="1"/>'
                 '<print value="walk(n,1,2,3)"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-r14-walk-") as directory:
            ok = run_native(source, Path(directory), argv=("8",))
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(ok.stdout.decode().strip(), str(self.walk(8, 1, 2, 3)))

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_custom_max_depth_exact_boundary_and_overflow_flush(self) -> None:
        ok_source = self.WALK.format(
            body='<print value="walk(29,1,2,3)"/><halt/>')
        overflow_source = self.WALK.format(
            body='<print>before</print><print value="walk(30,1,2,3)"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-r14-depth-") as directory:
            work = Path(directory)
            ok = run_native(ok_source, work)
            self.assertEqual((ok.returncode, ok.stderr), (0, b""))
            self.assertEqual(ok.stdout.decode().strip(), str(self.walk(29, 1, 2, 3)))
            overflow = run_native(overflow_source, work)
        self.assertEqual((overflow.returncode, overflow.stdout, overflow.stderr),
                         (68, b"before\n", OVERFLOW))


class UnboundedWhileRotationTests(unittest.TestCase):
    """Rotated unbounded <while>: entry guard, bottom test, break/continue."""

    @staticmethod
    def run_native(source: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory(prefix="htmlk-rotate-") as directory:
            binary = Path(directory) / "native"
            compile_source(source).write(binary)
            return subprocess.run([str(binary)], capture_output=True, timeout=20,
                                  check=False)

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_break_continue_and_side_effect_test_evaluation(self):
        # step() counts every evaluation of the loop condition in calls[0].
        # Entry guard + one bottom test per non-break iteration = 5 calls;
        # continue reaches the bottom test, break skips it.
        source = native_program(
            '<array name="calls" type="u64" length="1"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="sum" type="u64" value="0"/>'
            '<while test="step(calls, i) &lt; 10">'
            '<set name="i" value="i + 1"/>'
            '<if test="i == 2"><continue/></if>'
            '<if test="i == 5"><break/></if>'
            '<set name="sum" value="sum + i"/>'
            '</while>'
            '<print value="sum"/><print value="i"/><print value="calls[0]"/>',
            '<function name="step" params="a:u64[],n:u64" returns="u64">'
            '<store name="a" index="0" value="a[0] + 1"/>'
            '<return value="n"/></function>')
        observed = self.run_native(source)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"8\n5\n5\n", b""))

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_nested_loops_bool_operators_and_not_at_the_bottom_branch(self):
        nested = native_program(
            '<let name="total" type="u64" value="0"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 4">'
            '<let name="j" type="u64" value="0"/>'
            '<while test="j &lt; 4">'
            '<set name="j" value="j + 1"/>'
            '<if test="j == 2"><continue/></if>'
            '<if test="j == 4"><break/></if>'
            '<set name="total" value="total + i * 10 + j"/>'
            '</while><set name="i" value="i + 1"/></while>'
            '<print value="total"/>')
        observed = self.run_native(nested)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"136\n", b""))
        conditions = native_program(
            '<let name="a" type="u64" value="0"/>'
            '<let name="b" type="u64" value="0"/>'
            '<let name="n" type="u64" value="0"/>'
            '<while test="a &lt; 3 and b &lt; 2">'
            '<set name="a" value="a + 1"/><set name="b" value="b + 1"/></while>'
            '<while test="not (n &gt;= 3)"><set name="n" value="n + 1"/></while>'
            '<print value="a"/><print value="b"/><print value="n"/>')
        observed = self.run_native(conditions)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"2\n2\n3\n", b""))


class BlockLocalCounterHomingTests(unittest.TestCase):
    """Block-local count-up <while> counters: selection, reuse, scoping."""

    POOL = (R12, R13, R14, R15, RBX)

    def test_sequential_counters_reuse_one_register_and_nested_take_another(self):
        source = native_program(
            '<repeat times="1">'
            '<let name="a" type="u64" value="0"/>'
            '<while test="a &lt; 2"><set name="a" value="a + 1"/></while>'
            '<let name="b" type="u64" value="0"/>'
            '<while test="b &lt; 2"><set name="b" value="b + 1"/></while>'
            '<let name="c" type="u64" value="0"/>'
            '<while test="c &lt; 2">'
            '<let name="d" type="u64" value="0"/>'
            '<while test="d &lt; 2"><set name="d" value="d + 1"/></while>'
            '<set name="c" value="c + 1"/></while>'
            '</repeat><print value="1"/>')
        body = lower(source, target="linux").entry[0].body
        homes = _loop_variable_homes(body, {R12}, self.POOL)
        a, b, c, d = (body[0].binding.id, body[2].binding.id,
                      body[4].binding.id, body[5].body[0].binding.id)
        self.assertEqual(homes[a], homes[b])
        self.assertEqual(homes[b], homes[c])
        self.assertNotEqual(homes[c], homes[d])
        self.assertNotIn(R12, homes.values())
        self.assertTrue(set(homes.values()) <= set(self.POOL))

    def test_referenced_non_count_up_multiply_written_and_struct_read_counters_stay_in_slots(self):
        source = native_program(
            '<repeat times="1">'
            '<let name="post" type="u64" value="0"/>'
            '<while test="post &lt; 2"><set name="post" value="post + 1"/></while>'
            '<print value="post"/>'
            '<let name="down" type="u64" value="4"/>'
            '<while test="down &lt; 8"><set name="down" value="down - 1"/></while>'
            '<let name="step2" type="u64" value="0"/>'
            '<while test="step2 &lt; 8"><set name="step2" value="step2 + 2"/></while>'
            '<let name="twice" type="u64" value="0"/>'
            '<while test="twice &lt; 8">'
            '<set name="twice" value="twice + 1"/><set name="twice" value="twice + 1"/></while>'
            '</repeat>')
        body = lower(source, target="linux").entry[0].body
        self.assertEqual(_loop_variable_homes(body, set(), self.POOL), {})
        # A struct field write after the loop reads the counter: fail closed.
        struct_source = (
            '<program><struct name="P"><field name="x" type="u64"/></struct><main>'
            '<let name="p" type="P"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 2"><set name="i" value="i + 1"/></while>'
            '<set name="p.x" value="i"/><print value="p.x"/></main></program>')
        entry = lower(struct_source, target="linux").entry
        self.assertEqual(_loop_variable_homes(entry, set(), self.POOL), {})

    def test_a_top_level_counter_already_homed_is_not_rebound(self):
        source = native_program(
            '<let name="s" type="u64" value="0"/>'
            '<let name="v" type="u64" value="0"/>'
            '<while test="v &lt; 2">'
            '<set name="s" value="s + 1"/><set name="v" value="v + 1"/></while>'
            '<print value="s"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        self.assertEqual(frame.registers, _register_locals(entry, (), self.POOL))
        v_id = next(node.binding.id for node in entry
                    if getattr(getattr(node, "binding", None), "name", None) == "v")
        self.assertEqual(_loop_variable_homes(entry, set(), self.POOL, frozenset({v_id})), {})

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_function_saves_a_block_local_counter_and_runs_correctly(self):
        functions = (
            '<function name="id" params="x:u64" returns="u64">'
            '<return value="x"/></function>'
            '<function name="f" params="x:u64" returns="u64">'
            '<let name="s" type="u64" value="0"/>'
            '<repeat times="2">'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 3">'
            '<set name="s" value="s + id(x) + i"/><set name="i" value="i + 1"/></while>'
            '</repeat><return value="s"/></function>')
        source = native_program('<print value="f(10)"/>', functions)
        ir = lower(source, target="linux")
        function = next(fn for fn in ir.functions if fn.name == "f")
        frame = _make_frame(function.body, function.params, register_locals=True)
        i_id = next(node.binding.id for node in function.body[1].body
                    if getattr(getattr(node, "binding", None), "name", None) == "i")
        self.assertIn(i_id, frame.registers)
        self.assertIn(frame.registers[i_id], frame.stored_registers())
        with tempfile.TemporaryDirectory(prefix="htmlk-counter-") as directory:
            binary = Path(directory) / "native"
            compile_source(source).write(binary)
            observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                      check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"66\n", b""))


class ByteRmwAndDirectCompareTests(unittest.TestCase):
    """Homed byte index addressing, byte RMW, bounds fault and direct CMP."""

    PROVEN = native_program(
        '<let name="text" type="bytes" length="4"/>'
        '<let name="i" type="u64" value="0"/>'
        '<while test="i &lt; 4"><store name="text" index="i" value="97"/>'
        '<set name="i" value="i + 1"/></while>'
        '<let name="j" type="u64" value="0"/>'
        '<while test="j &lt; 4"><store name="text" index="j" value="text[j] - 32"/>'
        '<set name="j" value="j + 1"/></while>'
        '<let name="sum" type="u64" value="0"/>'
        '<let name="k" type="u64" value="0"/>'
        '<while test="k &lt; 4"><set name="sum" value="sum + u64(text[k])"/>'
        '<set name="k" value="k + 1"/></while>'
        '<print value="text[0]"/><print value="text[3]"/><print value="sum"/>')
    GUARDED = native_program(
        '<let name="text" type="bytes" length="4"/>'
        '<store name="text" index="0" value="65"/>'
        '<let name="i" type="u64" value="0"/>'
        '<while test="i &lt; 5">'
        '<store name="text" index="i" value="text[i] - 32"/>'
        '<set name="i" value="i + 1"/></while>'
        '<print value="text[0]"/>')

    def test_proven_bytes_rmw_emits_sub_byte(self):
        image = compile_source(self.PROVEN)
        entry = lower(self.PROVEN, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        j_id = next(node.binding.id for node in entry
                    if isinstance(node, LetIR) and node.binding.name == "j")
        text_id = next(node.binding.id for node in entry
                       if getattr(getattr(node, "binding", None), "name", None) == "text")
        rmw = _Assembler(compact_frame=True, compact_immediates=True)
        rmw.alu8_mem_imm_indexed(5, frame.registers[j_id], 1,
                                 frame.slot(text_id), 0x20)
        self.assertIn(bytes(rmw.code), image.text)
        self.assertNotIn(b"\x80\x29\x20", image.text)   # no LEA RCX + SUBB [RCX]

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_proven_bytes_rmw_execution(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-") as directory:
            binary = Path(directory) / "native"
            compile_source(self.PROVEN).write(binary)
            observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                      check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"65\n65\n260\n", b""))

    def test_guarded_bytes_rmw_keeps_the_bounds_check(self):
        image = compile_source(self.GUARDED)
        rmw = _Assembler()
        rmw.alu8_mem_imm(5, RCX, 0x20)
        self.assertNotIn(bytes(rmw.code), image.text)

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_guarded_bytes_store_exits_66_with_bounds_marker(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-guard-") as directory:
            binary = Path(directory) / "native"
            compile_source(self.GUARDED).write(binary)
            observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                      check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (66, b"", BOUNDS_MARKER))

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_direct_cmp_of_homed_left_against_imm32(self):
        source = native_program(
            '<let name="v" type="u64" value="0"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 4"><set name="v" value="v + 1"/>'
            '<set name="i" value="i + 1"/></while><print value="v"/>')
        ir = lower(source, target="linux")
        frame = _make_frame(ir.entry, register_locals=True)
        i_id = next(node.binding.id for node in ir.entry
                    if getattr(getattr(node, "binding", None), "name", None) == "i")
        home = frame.registers[i_id]
        image = compile_source(source)
        cmp_imm = _Assembler()
        cmp_imm.alu_imm(7, home, 4)
        self.assertIn(bytes(cmp_imm.code), image.text)
        with tempfile.TemporaryDirectory(prefix="htmlk-cmp-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                      check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"4\n", b""))


class PooledMagicDivisionTests(unittest.TestCase):
    """Synthetic magic reciprocals in the constant pool and scratch modulo."""

    LOOP_FUNCTION = (
        '<function name="m" params="x:u64" returns="u64">'
        '<let name="i" type="u64" value="0"/>'
        '<let name="s" type="u64" value="0"/>'
        '<while test="i &lt; 2">'
        '<set name="s" value="s + x % 26"/><set name="i" value="i + 1"/></while>'
        '<return value="s"/></function>')
    PLAIN_FUNCTION = (
        '<function name="p" params="x:u64" returns="u64">'
        '<return value="x % 26"/></function>')
    EDGE_VALUES = (0, 1, 26, 1 << 32, 1 << 63, (1 << 64) - 1)

    def test_magic_reciprocal_is_pooled_only_inside_a_loop(self):
        M, _ = _unsigned_magic_divisor(26)
        loop_ir = lower(native_program('<print value="m(30)"/>', self.LOOP_FUNCTION),
                        target="linux")
        fn = loop_ir.functions[0]
        loop_frame = _make_frame(fn.body, fn.params, register_locals=True, call_free=True)
        self.assertIsNotNone(loop_frame.constant(M))
        plain_ir = lower(native_program('<print value="p(30)"/>', self.PLAIN_FUNCTION),
                         target="linux")
        fnp = plain_ir.functions[0]
        plain_frame = _make_frame(fnp.body, fnp.params, register_locals=True, call_free=True)
        self.assertIsNone(plain_frame.constant(M))
        image = compile_source(native_program('<print value="m(30)"/>', self.LOOP_FUNCTION))
        home = loop_frame.constant(M)
        mul = _Assembler()
        mul.unary_group3(4, home)
        movabs = _Assembler()
        movabs.mov_ri(RCX, M)
        self.assertIn(bytes(mul.code), image.text)
        self.assertNotIn(bytes(movabs.code), image.text)

    @staticmethod
    def edge_source() -> str:
        values = (0, 1, 26, 1 << 32, 1 << 63, (1 << 64) - 1)
        conditions = "".join(
            f'<if test="i == {index}"><set name="a" value="{value}"/></if>'
            for index, value in enumerate(values) if index > 0)
        return native_program(
            '<let name="a" type="u64" value="0"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 6">' + conditions +
            '<print value="a % 26"/><print value="a / 26"/>'
            '<set name="i" value="i + 1"/></while>')

    def test_pooled_mod_uses_scratch_instead_of_push_pop_rax(self):
        source = self.edge_source()
        pushed: list[int] = []
        pairs: list[tuple[int, int]] = []
        shadow: list[int | None] = []
        original_push = native_x86._Assembler.push
        original_pop = native_x86._Assembler.pop
        original_push_imm = native_x86._Assembler.push_imm

        def push(self, reg):
            pushed.append(reg)
            shadow.append(reg)
            original_push(self, reg)

        def push_imm(self, value):
            # N2.64's PUSH imm8; POP r64 for small constants is not a spill.
            shadow.append(None)
            original_push_imm(self, value)

        def pop(self, reg):
            item = shadow.pop() if shadow else None
            if item is not None:
                pairs.append((item, reg))
            original_pop(self, reg)

        with mock.patch.object(native_x86._Assembler, "push", push), \
                mock.patch.object(native_x86._Assembler, "pop", pop), \
                mock.patch.object(native_x86._Assembler, "push_imm", push_imm):
            image = compile_source(source)
        self.assertNotIn(RAX, pushed)
        self.assertNotIn((RAX, RAX), pairs)
        M, _ = _unsigned_magic_divisor(26)
        frame = _make_frame(lower(source, target="linux").entry, register_locals=True)
        home = frame.constant(M)
        self.assertIsNotNone(home)
        mul = _Assembler()
        mul.unary_group3(4, home)
        self.assertIn(bytes(mul.code), image.text)

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_pooled_magic_div_and_mod_match_edge_values(self):
        source = self.edge_source()
        expected = "\n".join(str(value)
                             for number in self.EDGE_VALUES
                             for value in (number % 26, number // 26)) + "\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-magic-edge-") as directory:
            binary = Path(directory) / "native"
            compile_source(source).write(binary)
            observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                      check=False)
        self.assertEqual((observed.returncode, observed.stderr),
                         (0, b""))
        self.assertEqual(observed.stdout.decode(), expected)


class LeafLetHomeTests(unittest.TestCase):
    """A leaf ``<let>`` loads straight into the destination's home (N2.18)."""

    SOURCE = native_program(
        '<let name="v0" type="u64" value="7"/>'
        '<repeat times="8"><set name="v0" value="(v0 ^ (v0 &gt;&gt; 7)) * 3 + 1"/></repeat>'
        '<let name="v1" type="u64" value="v0"/>'
        '<repeat times="8"><set name="v1" value="(v1 ^ (v1 &gt;&gt; 7)) * 3 + 1"/></repeat>'
        '<print value="v1"/><print value="v0"/>')

    def test_leaf_let_loads_from_the_source_home_without_rax(self):
        copies: list[tuple[int, int]] = []
        original = native_x86._Assembler.mov_rr

        def mov_rr(self, dst, src, **kwargs):
            if not kwargs.get("bits"):
                copies.append((dst, src))
            original(self, dst, src, **kwargs)

        with mock.patch.object(native_x86._Assembler, "mov_rr", mov_rr):
            compile_source(self.SOURCE)
        # ``v0`` and ``v1`` share the two caller-saved homes (r8, r9) in this
        # entry frame: the let must copy r8 into r9 directly, never through
        # RAX (``mov r9, rax``).
        # Entry-frame homes are the callee-saved r12/r13; the let copies
        # r12 into r13 directly and never through RAX (``mov r13, rax``).
        from compiler.native_x86 import R12, R13
        self.assertIn((R13, R12), copies)
        self.assertNotIn((R13, RAX), copies)

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_leaf_let_values_and_forwarded_load_invalidation(self):
        # ``b`` is a leaf let and is printed right after: the print must load
        # ``b``'s home, not reuse a stale "RAX holds it" fact.
        source = native_program(
            '<let name="a" type="u64" value="41"/>'
            '<let name="b" type="u64" value="a"/>'
            '<print value="b"/><print value="a"/>'
            '<let name="c" type="u64" value="b"/>'
            '<set name="c" value="c + 1"/>'
            '<print value="c"/><print value="b"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-leaf-let-") as directory:
            binary = Path(directory) / "native"
            compile_source(source).write(binary)
            observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                      check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"41\n41\n42\n41\n", b""))

    def test_a_converted_initializer_is_not_a_leaf_let(self):
        # ``u32(x)`` is a ConvertIR, not a VarIR: the shortcut must not skip
        # the width normalisation the general path performs.
        source = native_program(
            '<let name="x" type="u64" value="4294967296"/>'
            '<let name="v" type="u32" value="u32(x)"/>'
            '<print value="u64(v)"/>')
        entry = lower(source, target="linux").entry
        let = entry[1]
        self.assertEqual(type(let.value).__name__, "ConvertIR")
        if HOST:
            with tempfile.TemporaryDirectory(prefix="htmlk-leaf-conv-") as directory:
                binary = Path(directory) / "native"
                compile_source(source).write(binary)
                observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                          check=False)
            self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                             (0, b"0\n", b""))

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_a_static_array_element_leaf_let_uses_the_element_home(self):
        source = native_program(
            '<array name="a" type="u64" length="4"/>'
            '<store name="a" index="0" value="9"/>'
            '<store name="a" index="1" value="4"/>'
            '<let name="v" type="u64" value="a[1]"/>'
            '<print value="v"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-leaf-array-") as directory:
            binary = Path(directory) / "native"
            compile_source(source).write(binary)
            observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                      check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"4\n", b""))

    def test_leaf_let_never_runs_for_ring3_or_kernel(self):
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64" returns="u64">'
            '<let name="b" type="u64" value="a"/>'
            '<return value="b"/></function>'
            '<onboot><print value="mix(3)"/><halt/></onboot></kernel>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        expected_kernel = compile_kernel_source(kernel_source).obj
        expected_user = compile_user_source(user_source).image

        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2 lowering ran on a non-Linux target")

        with mock.patch.object(_CodeGen, "_emit_leaf_let", refuse):
            self.assertEqual(compile_kernel_source(kernel_source).obj, expected_kernel)
            self.assertEqual(compile_user_source(user_source).image, expected_user)
        linux_source = (
            '<program><function name="mix" params="a:u64" returns="u64">'
            '<let name="v0" type="u64" value="a"/>'
            '<repeat times="4"><set name="v0" value="(v0 ^ (v0 &gt;&gt; 7)) * 3 + 1"/></repeat>'
            '<let name="v1" type="u64" value="v0"/>'
            '<repeat times="4"><set name="v1" value="(v1 ^ (v1 &gt;&gt; 7)) * 3 + 1"/></repeat>'
            '<return value="v1"/></function>'
            '<main><print value="mix(3)"/></main></program>')
        with mock.patch.object(_CodeGen, "_emit_leaf_let", refuse):
            with self.assertRaises(AssertionError):
                compile_source(linux_source)


class LeafDestinationTests(unittest.TestCase):
    """N2.19: a leaf value goes straight to its destination, never via RAX."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n219-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_a_literal_let_uses_the_home_directly(self):
        source = native_program(
            '<let name="v" type="u64" value="0"/>'
            '<repeat times="4"><set name="v" value="(v ^ (v &gt;&gt; 7)) * 3 + 1"/></repeat>'
            '<print value="v"/>')
        image = compile_source(source)
        # The zero literal is the three-byte XOR idiom, not MOV EAX,0 +
        # MOV R12,RAX, and nothing copies R12 out of the accumulator.
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["xor"], R12, R12)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R12, RAX)), image.text)
        v = 0
        for _ in range(4):
            v = ((v ^ (v >> 7)) * 3 + 1) & UINT64_MAX
        self.check(image, f"{v}\n".encode())

    def test_a_literal_set_loads_straight_into_the_home(self):
        # No <else>: a two-arm if/else is a branchless select (N2.11), which
        # parks both arms; these are the plain branch's SetIR literal paths.
        source = native_program(
            '<let name="s" type="u64" value="2"/>'
            '<if test="s == 2"><set name="s" value="0"/></if>'
            '<if test="s == 0"><set name="s" value="7"/></if>'
            '<print value="s"/><print value="s"/>')
        with mock.patch("compiler.native_x86._test_truth", return_value=None):
            image = compile_source(source)
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["xor"], R12, R12)), image.text)
        self.assertIn(encoded(lambda a: a.mov_ri(R12, 7)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R12, RAX)), image.text)
        self.check(image, b"7\n7\n")

    def test_a_field_leaf_loads_straight_into_the_home(self):
        source = ('<program><struct name="P"><field name="a" type="u64"/>'
                  '<field name="b" type="u64"/></struct>'
                  '<main><let name="p" type="P"/><set name="p.a" value="7"/>'
                  '<set name="p.b" value="3"/>'
                  '<let name="t" type="u64" value="p.a"/><print value="t"/><print value="t"/>'
                  '</main></program>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        p = next(node.binding for node in entry
                 if getattr(getattr(node, "binding", None), "name", None) == "p")
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_load(R12, frame.field_slot(p.id, 0))), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R12, RAX)), image.text)
        self.check(image, b"7\n7\n")

    def test_an_element_home_takes_a_leaf_store_without_rax(self):
        source = native_program(
            '<array name="a" type="u64" length="2"/>'
            '<store name="a" index="0" value="123"/><store name="a" index="1" value="9"/>'
            '<store name="a" index="0" value="45"/>'
            '<print value="a[0]"/><print value="a[0]"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_ri(R12, 45)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R12, RAX)), image.text)
        self.check(image, b"45\n45\n")

    def test_an_element_update_is_in_place_and_sub_keeps_operands(self):
        commutative = native_program(
            '<array name="a" type="u64" length="2"/>'
            '<store name="a" index="0" value="12"/><store name="a" index="1" value="10"/>'
            '<repeat times="3"><store name="a" index="0" value="a[0] ^ a[1]"/></repeat>'
            '<print value="a[0]"/><print value="a[0]"/>')
        image = compile_source(commutative)
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["xor"], R12, R13)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R12, RAX)), image.text)
        self.check(image, b"6\n6\n")
        # ``a[0] = a[1] - a[0]``: the right operand is the destination, so the
        # non-commutative subtraction cannot overwrite it before reading it.
        reversed_sub = native_program(
            '<array name="a" type="u64" length="2"/>'
            '<store name="a" index="0" value="100"/><store name="a" index="1" value="7"/>'
            '<store name="a" index="0" value="a[1] - a[0]"/>'
            '<print value="a[0]"/><print value="a[0]"/>')
        expected = (7 - 100) % (1 << 64)
        self.check(compile_source(reversed_sub), f"{expected}\n{expected}\n".encode())

    def test_two_operand_leaf_forms_into_a_home(self):
        source = native_program(
            '<let name="x" type="u64" value="123"/>'
            '<let name="y" type="u64" value="7"/>'
            '<let name="shifted" type="u64" value="x &gt;&gt; 4"/>'
            '<let name="diff" type="u64" value="x - y"/>'
            '<let name="masked" type="u64" value="x &amp; y"/>'
            '<print value="shifted"/><print value="shifted"/>'
            '<print value="diff"/><print value="diff"/>'
            '<print value="masked"/><print value="masked"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        homes = {node.binding.name: frame.registers[node.binding.id]
                 for node in entry if isinstance(node, LetIR)}
        self.assertEqual(homes, {"x": R12, "y": R13, "shifted": R14,
                                 "diff": R15, "masked": RBX})
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_rr(R14, R12)), image.text)
        self.assertIn(encoded(lambda a: a.shift_imm(R14, left=False, count=4)), image.text)
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["sub"], R15, R13)), image.text)
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["and"], RBX, R13)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(RAX, R12)), image.text)
        self.check(image, b"7\n7\n116\n116\n3\n3\n")

    def test_a_homed_compare_uses_the_leaf_right_in_place(self):
        # N2.58 folds a compile-time constant bound into its immediate; keep a
        # runtime bound (an <input> value) so the right operand stays a leaf.
        source = native_program(
            '<let name="a" type="u64" value="3"/>'
            '<input name="b" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="n" type="u64" value="0"/>'
            '<while test="i &lt; b" max="10"><if test="a &lt;= i"><set name="n" value="n + 1"/></if>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="n"/>')
        image = compile_source(source)
        # i is the loop counter home R12 and b keeps its slot: the comparison
        # names the slot directly and compares R12 in place, never through RAX.
        self.assertIn(encoded(lambda a: a.alu_r64_rmem(_ALU_RM["cmp"], R12, -8)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(RAX, R12)), image.text)
        self.check(image, b"6\n", stdin=b"9\n")

    def test_print_loads_a_leaf_straight_into_rdi(self):
        source = native_program(
            '<let name="x" type="u64" value="42"/><print value="x"/><print value="x"/>'
            '<print value="7"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_rr(RDI, R12)), image.text)
        self.assertIn(encoded(lambda a: a.mov_ri(RDI, 7)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(RDI, RAX)), image.text)
        self.check(image, b"42\n42\n7\n")

    def test_leaf_call_arguments_load_straight_into_argument_registers(self):
        source = ('<program>'
                  '<function name="g" params="a:u64,b:u64,c:u64" returns="u64">'
                  '<let name="t" type="u64" value="a * 100"/>'
                  '<return value="t + (t - t) + b * 10 + c"/></function>'
                  '<function name="f" params="x:u64" returns="u64">'
                  '<let name="a" value="x"/><let name="b" value="3"/>'
                  '<return value="g(a, b, 7) + g(a, b, 2) + g(x + 1, 2, 3)"/></function>'
                  '<main><print value="f(4)"/></main></program>')
        image = compile_source(source)
        # f keeps x in R12, a in R13 and b in R14; g(a, b, 7) loads them
        # straight into RDI, RSI and RDX instead of PUSH/POP through RAX.
        self.assertIn(encoded(lambda a: a.mov_rr(RDI, R13)), image.text)
        self.assertIn(encoded(lambda a: a.mov_rr(RSI, R14)), image.text)
        self.assertIn(encoded(lambda a: a.mov_ri(RDX, 7)), image.text)
        self.check(image, b"1392\n")

    def test_a_forwarded_leaf_keeps_the_accumulator_copy(self):
        # x is stored and RAX still holds it: printing it copies RAX -> RDI
        # (3 bytes) instead of reloading the slot (4 bytes).
        source = native_program(
            '<let name="x" type="u64" value="9"/><print value="x"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_rr(RDI, RAX)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_load(RDI, -8)), image.text)
        self.check(image, b"9\n")


class CoalescedCopyTests(unittest.TestCase):
    """N2.19: ``<let name="b" value="a"/>`` shares a's home when a dies there."""

    def test_a_dead_copy_shares_the_source_home_and_emits_nothing(self):
        source = native_program(
            '<let name="a" type="u64" value="7"/>'
            '<repeat times="3"><set name="a" value="(a ^ (a &gt;&gt; 7)) * 3 + 1"/></repeat>'
            '<let name="b" type="u64" value="a"/>'
            '<repeat times="4"><set name="b" value="b * 3 + 1"/></repeat>'
            '<let name="c" type="u64" value="b"/>'
            '<repeat times="2"><set name="c" value="c + 1"/></repeat>'
            '<print value="c"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        homes = {node.binding.name: frame.registers[node.binding.id]
                 for node in entry if isinstance(node, LetIR)}
        self.assertEqual(set(homes.values()), {R12})
        copies: list[tuple[int, int]] = []
        original = native_x86._Assembler.mov_rr

        def mov_rr(self, dst, src, **kwargs):
            if not kwargs.get("bits"):
                copies.append((dst, src))
            original(self, dst, src, **kwargs)

        with mock.patch.object(native_x86._Assembler, "mov_rr", mov_rr):
            image = compile_source(source)
        locals_set = {R12, R13, R14, R15, RBX}
        self.assertEqual([pair for pair in copies
                          if pair[0] in locals_set and pair[1] in locals_set], [])
        a = 7
        for _ in range(3):
            a = ((a ^ (a >> 7)) * 3 + 1) & UINT64_MAX
        b = a
        for _ in range(4):
            b = (b * 3 + 1) & UINT64_MAX
        c = b + 2
        if HOST:
            with tempfile.TemporaryDirectory(prefix="htmlk-n219-copy-") as directory:
                binary = Path(directory) / "native"
                image.write(binary)
                observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                          check=False)
            self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                             (0, f"{c}\n".encode(), b""))

    def test_a_copy_of_a_still_live_source_keeps_its_own_home(self):
        source = native_program(
            '<let name="a" type="u64" value="11"/>'
            '<let name="b" type="u64" value="a"/>'
            '<repeat times="4"><set name="b" value="b + 1"/></repeat>'
            '<print value="a"/><print value="b"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        a, b = (node.binding.id for node in entry if isinstance(node, LetIR))
        self.assertNotEqual(frame.registers[a], frame.registers[b])
        image = compile_source(source)
        if HOST:
            with tempfile.TemporaryDirectory(prefix="htmlk-n219-live-") as directory:
                binary = Path(directory) / "native"
                image.write(binary)
                observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                          check=False)
            self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                             (0, b"11\n15\n", b""))


class TargetGateTests(unittest.TestCase):
    def test_loop_variable_homing_and_byte_rmw_never_run_off_gate(self) -> None:
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        kernel_source = (ROOT / "examples" / "kernel.html").read_text(encoding="utf-8")

        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2 lowering ran on a non-Linux target")

        with mock.patch.object(native_x86, "_loop_variable_homes", refuse), \
                mock.patch.object(native_x86._Assembler, "alu8_mem_imm", refuse):
            user = compile_user_source(user_source)
            kernel = compile_kernel_source(kernel_source)
        self.assertEqual(user.image, compile_user_source(user_source).image)
        self.assertEqual(kernel.obj, compile_kernel_source(kernel_source).obj)

    def test_new_lowerings_never_run_for_ring3_or_kernel(self) -> None:
        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2 lowering ran on a non-Linux target")

        target_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" value="a"/>'
            '<if test="a &lt; b"><set name="x" value="x + 1"/></if>'
            '<return value="x % 26 + x / 26"/></function>'
            '<onboot><print value="mix(3, 9)"/><halt/></onboot></kernel>')
        linux_source = (
            '<program><function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" value="a"/>'
            '<if test="a &lt; b"><set name="x" value="x + 1"/></if>'
            '<return value="x % 26 + x / 26"/></function>'
            '<main><print value="mix(3, 9)"/><halt/></main></program>')
        expected_user = compile_user_source(target_source).image
        expected_kernel = compile_kernel_source(target_source).obj

        with mock.patch.object(_CodeGen, "_cond_increment_scratch", refuse), \
                mock.patch.object(_CodeGen, "_emit_magic_division", refuse), \
                mock.patch.object(native_x86, "_magic_constant_division", refuse):
            self.assertEqual(compile_user_source(target_source).image, expected_user)
            self.assertEqual(compile_kernel_source(target_source).obj, expected_kernel)
            # Linux does reach the guarded methods when the source qualifies.
            with self.assertRaises(AssertionError):
                compile_source(linux_source)

    def test_n219_leaf_destination_rules_never_run_for_ring3_or_kernel(self) -> None:
        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2 lowering ran on a non-Linux target")

        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="c" type="u64" value="a"/><let name="d" type="u64" value="b"/>'
            '<repeat times="3"><set name="c" value="c + d"/></repeat>'
            '<let name="e" type="u64" value="c - b"/>'
            '<return value="e + e"/></function>'
            '<onboot><print value="mix(9, 4)"/><halt/></onboot></kernel>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        linux_source = (
            '<program><function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="c" type="u64" value="a"/><let name="d" type="u64" value="b"/>'
            '<repeat times="3"><set name="c" value="c + d"/></repeat>'
            '<let name="e" type="u64" value="c - b"/>'
            '<return value="e + e"/></function>'
            '<main><print value="mix(9, 4)"/></main></program>')
        expected_user = compile_user_source(user_source).image
        expected_kernel = compile_kernel_source(kernel_source).obj

        with mock.patch.object(_CodeGen, "_emit_leaf_binary", refuse), \
                mock.patch.object(_CodeGen, "_emit_leaf", refuse), \
                mock.patch.object(native_x86, "_register_locals", refuse):
            self.assertEqual(compile_user_source(user_source).image, expected_user)
            self.assertEqual(compile_kernel_source(kernel_source).obj, expected_kernel)
        # The same source on Linux does reach the leaf-binary lowering.
        with mock.patch.object(_CodeGen, "_emit_leaf_binary", refuse):
            with self.assertRaises(AssertionError):
                compile_source(linux_source)


class SlotCompareTests(unittest.TestCase):
    """N2.20: a 64-bit slot leaf compares against an immediate in place."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n220-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def slot_of(self, source: str, name: str) -> int:
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        binding = next(node.binding for node in entry
                       if getattr(getattr(node, "binding", None), "name", None) == name)
        return frame.slots[binding.id]

    def test_a_slot_leaf_compare_uses_one_memory_cmp(self):
        source = native_program(
            '<input name="k" type="u64"/><let name="x" type="u64" value="k"/>'
            '<let name="z" type="u64" value="3"/><let name="c" type="u64" value="0"/>'
            '<if test="x &lt; 7"><set name="c" value="1"/></if>'
            '<print value="c"/><print value="z"/>')
        slot = self.slot_of(source, "x")
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mem_cmp_imm(slot, 7)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_load(RAX, slot)), image.text)
        self.check(image, b"1\n3\n", stdin=b"5\n")

    def test_signed_and_unsigned_boundaries_agree(self):
        source = (
            '<program><function name="cmpu" params="a:u64,b:u64,c:u64,d:u64,e:u64,g:u64"'
            ' returns="u64"><let name="r" type="u64" value="0"/>'
            '<if test="a &lt; 0"><set name="r" value="r + 1"/></if>'
            '<if test="b &lt; 1"><set name="r" value="r + 2"/></if>'
            '<if test="c &lt;= 127"><set name="r" value="r + 4"/></if>'
            '<if test="d &gt; 2147483647"><set name="r" value="r + 8"/></if>'
            '<if test="e == 4294967295"><set name="r" value="r + 16"/></if>'
            '<if test="g &gt;= 18446744073709551615"><set name="r" value="r + 32"/></if>'
            '<return value="r"/></function>'
            '<function name="cmpi" params="a:i64,b:i64,c:i64,d:i64" returns="u64">'
            '<let name="r" type="u64" value="0"/>'
            '<if test="a &lt; -1"><set name="r" value="r + 1"/></if>'
            '<if test="b &lt; 0"><set name="r" value="r + 2"/></if>'
            '<if test="c &gt;= -128"><set name="r" value="r + 4"/></if>'
            '<if test="d &gt; -2147483648"><set name="r" value="r + 8"/></if>'
            '<return value="r"/></function>'
            '<main><print value="cmpu(0, 1, 127, 2147483648, 4294967295, 18446744073709551615)"/>'
            '<print value="cmpu(5, 0, 128, 2147483647, 4294967294, 1)"/>'
            '<print value="cmpi(-5, -1, -128, 0)"/><print value="cmpi(0, 0, 7, -2147483648)"/>'
            '</main></program>')
        self.check(compile_source(source), b"60\n2\n15\n4\n")

    def test_a_forwarded_leaf_keeps_the_accumulator_compare(self):
        source = native_program(
            '<input name="k" type="u64"/><let name="x" type="u64" value="k + 1"/>'
            '<if test="x &lt; 7"><print value="1"/></if><print value="2"/>')
        slot = self.slot_of(source, "x")
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.alu_imm(7, RAX, 7)), image.text)
        self.assertNotIn(encoded(lambda a: a.mem_cmp_imm(slot, 7)), image.text)
        self.check(image, b"1\n2\n", stdin=b"5\n")

    def test_a_register_homed_left_keeps_the_homed_compare(self):
        source = native_program(
            '<let name="v" type="u64" value="0"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 4"><set name="v" value="v + 1"/>'
            '<set name="i" value="i + 1"/></while><print value="v"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        i_id = next(node.binding.id for node in entry
                    if getattr(getattr(node, "binding", None), "name", None) == "i")
        home = frame.registers[i_id]
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.alu_imm(7, home, 4)), image.text)
        self.check(image, b"4\n")

    def test_a_32_bit_slot_compare_keeps_the_general_path(self):
        source = native_program(
            '<input name="x" type="u32"/><let name="c" type="u64" value="0"/>'
            '<if test="x &lt; 7"><set name="c" value="1"/></if><print value="c"/>')
        slot = self.slot_of(source, "x")
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_load(RAX, slot)), image.text)
        self.assertNotIn(encoded(lambda a: a.mem_cmp_imm(slot, 7)), image.text)
        self.check(image, b"1\n", stdin=b"5\n")

    def test_field_and_static_slot_element_compare_in_place(self):
        field_source = (
            '<program><struct name="P"><field name="a" type="u64"/><field name="b" type="u64"/>'
            '</struct><main><input name="k" type="u64"/><let name="p" type="P"/>'
            '<set name="p.a" value="k"/><set name="p.b" value="3"/>'
            '<let name="c" type="u64" value="0"/>'
            '<if test="p.a &lt; 9"><set name="c" value="1"/></if><print value="c"/></main></program>')
        entry = lower(field_source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        p_id = next(node.binding.id for node in entry
                    if getattr(getattr(node, "binding", None), "name", None) == "p")
        image = compile_source(field_source)
        self.assertIn(encoded(lambda a: a.mem_cmp_imm(frame.field_slot(p_id, 0), 9)), image.text)
        self.check(image, b"1\n", stdin=b"5\n")

        element_source = native_program(
            '<array name="a" type="u64" length="2"/>'
            '<let name="c" type="u64" value="0"/>'
            '<if test="a[1] &lt; 9"><set name="c" value="1"/></if><print value="c"/>')
        entry = lower(element_source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        a_id = next(node.binding.id for node in entry
                    if getattr(getattr(node, "binding", None), "name", None) == "a")
        with mock.patch("compiler.native_x86._test_truth", return_value=None):
            image = compile_source(element_source)
        self.assertIn(encoded(lambda a: a.mem_cmp_imm(frame.slot(a_id) + 8, 9)), image.text)
        self.check(image, b"1\n", stdin=b"5\n")


class SlotCompareGateTests(unittest.TestCase):
    def test_the_slot_compare_never_runs_for_ring3_or_kernel(self) -> None:
        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2 lowering ran on a non-Linux target")

        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="c" type="u64" value="0"/>'
            '<if test="a &lt; 7"><set name="c" value="1"/></if>'
            '<return value="c + b"/></function>'
            '<onboot><print value="mix(3, 9)"/><halt/></onboot></kernel>')
        linux_source = (
            '<program><function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="c" type="u64" value="0"/>'
            '<if test="a &lt; 7"><set name="c" value="1"/></if>'
            '<return value="c + b"/></function>'
            '<main><print value="mix(3, 9)"/></main></program>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        expected_user = compile_user_source(user_source).image
        expected_kernel = compile_kernel_source(kernel_source).obj

        with mock.patch.object(_CodeGen, "_slot_operand", refuse):
            self.assertEqual(compile_user_source(user_source).image, expected_user)
            self.assertEqual(compile_kernel_source(kernel_source).obj, expected_kernel)
            with self.assertRaises(AssertionError):
                compile_source(linux_source)


class ZeroLiteralTests(unittest.TestCase):
    """N2.21: a zero literal loads into RAX with the three-byte XOR idiom."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n221-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_a_zero_literal_uses_xor_not_mov_eax_zero(self):
        for body in (
                '<print value="0"/>',
                '<let name="v" type="u64" value="0"/><print value="v"/>',
                '<let name="v" type="u64" value="5"/>'
                '<if test="v &gt; 3"><set name="v" value="0"/></if><print value="v"/>'):
            with self.subTest(body=body):
                image = compile_source(native_program(body))
                self.assertIn(encoded(lambda a: a.zero_r32(RAX)), image.text)
                self.assertNotIn(encoded(lambda a: a.mov_ri(RAX, 0, bits=32)), image.text)

    def test_a_folded_zero_constant_uses_the_same_xor(self):
        source = native_program(
            '<let name="x" type="u64" value="5"/><print value="x - 5"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.zero_r32(RAX)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_ri(RAX, 0, bits=32)), image.text)
        self.check(image, b"0\n")

    def test_zero_values_are_exact_in_prints_compares_selects_and_branches(self):
        source = native_program(
            '<let name="z" type="u64" value="0"/>'
            '<let name="a" type="u64" value="7"/>'
            '<let name="b" type="u64" value="9"/>'
            '<print value="z"/>'
            '<if test="z == 0"><print value="1"/></if>'
            '<if test="z != 0"><print value="2"/></if>'
            '<if test="a &lt; 0"><print value="3"/></if>'
            '<if test="z &lt; a"><print value="4"/></if>'
            '<let name="s" type="u64" value="0"/>'
            '<if test="a &gt; 3"><set name="s" value="z"/><else><set name="s" value="b"/></else></if>'
            '<print value="s"/>'
            '<if test="z == 0 and a == 7"><print value="7"/></if>'
            '<if test="z == 1 or b == 9"><print value="8"/></if>'
            '<let name="w" type="u64" value="0"/>'
            '<if test="z == 0"><set name="w" value="1"/></if>'
            '<if test="w == 0"><print value="5"/><else><print value="6"/></else></if>'
            '<print value="z + 3"/>'
            '<print value="3 - z"/>')
        self.check(compile_source(source), b"0\n1\n4\n0\n7\n8\n6\n3\n3\n")

    def test_array_and_struct_zero_initialisation_use_xor_and_zero_every_slot(self):
        array_source = native_program(
            '<array name="a" type="u64" length="3"/>'
            '<store name="a" index="0" value="11"/><store name="a" index="2" value="13"/>'
            '<print value="a[0]"/><print value="a[1]"/><print value="a[2]"/>')
        array_image = compile_source(array_source)
        self.assertIn(encoded(lambda a: a.zero_r32(RAX)), array_image.text)
        self.assertNotIn(encoded(lambda a: a.mov_ri(RAX, 0, bits=32)), array_image.text)
        self.assertIn(b"\xf3\x48\xab", array_image.text)   # REP STOSQ follows
        self.check(array_image, b"11\n0\n13\n")

        struct_source = ('<program><struct name="P"><field name="a" type="u64"/>'
                         '<field name="b" type="u64"/></struct>'
                         '<main><let name="p" type="P"/><set name="p.a" value="7"/>'
                         '<print value="p.a"/><print value="p.b"/></main></program>')
        struct_image = compile_source(struct_source)
        self.assertIn(encoded(lambda a: a.zero_r32(RAX)), struct_image.text)
        self.assertNotIn(encoded(lambda a: a.mov_ri(RAX, 0, bits=32)), struct_image.text)
        self.check(struct_image, b"7\n0\n")


class ZeroLiteralGateTests(unittest.TestCase):
    def test_zero_literal_xor_never_runs_for_ring3_or_kernel(self) -> None:
        xor = encoded(lambda a: a.zero_r32(RAX))
        plain = _Assembler()
        plain.mov_ri(RAX, 0)
        mov = bytes(plain.code)                      # MOV RAX, 0 (7 bytes)
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64" returns="u64">'
            '<let name="c" type="u64" value="0"/>'
            '<if test="a &lt; 7"><set name="c" value="1"/></if>'
            '<return value="c + a"/></function>'
            '<onboot><print value="mix(3)"/><halt/></onboot></kernel>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        kernel = compile_kernel_source(kernel_source).obj
        user = compile_user_source(user_source).image
        self.assertIn(mov, kernel)
        self.assertNotIn(xor, kernel)
        self.assertNotIn(xor, user)
        linux = compile_source(native_program('<print value="0"/>')).text
        self.assertIn(xor, linux)

    def test_kernel_zero_literal_keeps_the_plain_mov(self):
        source = ('<kernel arch="x86_64"><onboot><print value="0"/><halt/></onboot></kernel>')
        kernel = compile_kernel_source(source).obj
        plain = _Assembler()
        plain.mov_ri(RAX, 0)
        self.assertIn(bytes(plain.code), kernel)
        self.assertNotIn(encoded(lambda a: a.zero_r32(RAX)), kernel)


class HomeXorshiftTests(unittest.TestCase):
    """N2.22: ``v = v ^ (v >> k)`` is folded in v's own home (RCX copy, SHR, XOR)."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n222-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    @staticmethod
    def sequence(home: int, count: int) -> bytes:
        return encoded(lambda a: (a.mov_rr(RCX, home),
                                  a.shift_imm(RCX, left=False, count=count),
                                  a.alu_rr(_ALU["xor"], home, RCX)))

    def test_a_self_xorshift_is_three_instructions_in_the_home(self):
        source = native_program(
            '<let name="v" type="u64" value="5"/>'
            '<set name="v" value="v ^ (v &gt;&gt; 7)"/><print value="v"/>')
        image = compile_source(source)
        self.assertIn(self.sequence(R12, 7), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R12, RAX)), image.text)
        self.check(image, b"5\n")          # 5 ^ (5 >> 7) == 5

    def test_the_folded_sequence_matches_the_general_result_for_many_shifts(self):
        cases = [(1, 1), (7, 7), (63, 63), (1, 63), (UINT64_MAX, 1),
                 (UINT64_MAX, 63), (1 << 63, 1), (1 << 63, 63), (0x123456789ABCDEF0, 17),
                 (0, 7), (0, 1)]
        for value, count in cases:
            expected = value ^ (value >> count)
            source = native_program(
                f'<let name="v" type="u64" value="{value}"/>'
                f'<set name="v" value="v ^ (v &gt;&gt; {count})"/><print value="v"/>')
            with self.subTest(value=value, count=count):
                image = compile_source(source)
                self.assertIn(self.sequence(R12, count), image.text)
                self.check(image, f"{expected}\n".encode())

    def test_shift_zero_and_overshift_keep_the_general_path(self):
        # k=0 is the identity (the XOR of two equal values), k=64 and above are
        # overshifts to zero: none takes the new form, and the value is exact.
        copy = encoded(lambda a: a.mov_rr(RCX, R12))
        for count in (0, 64, 65):
            source = native_program(
                '<let name="v" type="u64" value="5"/>'
                f'<set name="v" value="v ^ (v &gt;&gt; {count})"/><print value="v"/>')
            with self.subTest(count=count):
                image = compile_source(source)
                self.assertNotIn(copy, image.text)
                self.check(image, (b"0\n" if count == 0 else b"5\n"))

    def test_commuted_operands_take_the_same_form(self):
        source = native_program(
            '<let name="v" type="u64" value="12"/>'
            '<set name="v" value="(v &gt;&gt; 3) ^ v"/><print value="v"/>')
        image = compile_source(source)
        self.assertIn(self.sequence(R12, 3), image.text)
        self.check(image, f"{12 ^ (12 >> 3)}\n".encode())

    def test_a_shift_of_another_home_or_a_left_shift_is_not_folded(self):
        for body in ('<set name="v" value="v ^ (w &gt;&gt; 7)"/>',
                     '<set name="v" value="v ^ (v &lt;&lt; 7)"/>',
                     '<set name="v" value="w ^ (w &gt;&gt; 7)"/>'):
            source = native_program(
                '<let name="v" type="u64" value="5"/><let name="w" type="u64" value="9"/>'
                + body + '<print value="v"/>')
            with self.subTest(body=body):
                image = compile_source(source)
                self.assertNotIn(self.sequence(R12, 7), image.text)

    def test_a_loop_carried_xorshift_repeats_exactly(self):
        source = native_program(
            '<let name="v" type="u64" value="1"/>'
            '<repeat times="5"><set name="v" value="v ^ (v &gt;&gt; 13)"/></repeat>'
            '<print value="v"/>')
        value = 1
        for _ in range(5):
            value ^= value >> 13
        self.check(compile_source(source), f"{value}\n".encode())

    def test_signed_values_cannot_write_a_bitwise_xorshift(self):
        # The language only defines bitwise operators for u32/u64, so an i64
        # ``v ^ (v >> k)`` is refused before it reaches the emitter.
        from compiler.language import CompileError
        source = ('<program><function name="f" params="x:i64" returns="i64">'
                  '<let name="v" type="i64" value="x"/>'
                  '<set name="v" value="v ^ (v &gt;&gt; 7)"/>'
                  '<return value="v"/></function>'
                  '<main><print value="f(-5)"/><halt/></main></program>')
        with self.assertRaises(CompileError):
            compile_source(source)


class HomeXorshiftGateTests(unittest.TestCase):
    sequence = staticmethod(HomeXorshiftTests.sequence)

    def test_the_xorshift_fold_never_runs_for_ring3_or_kernel(self) -> None:
        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2 lowering ran on a non-Linux target")

        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64" returns="u64">'
            '<let name="c" type="u64" value="3"/>'
            '<set name="c" value="c ^ (c &gt;&gt; 7)"/>'
            '<return value="c + a"/></function>'
            '<onboot><print value="mix(3)"/><halt/></onboot></kernel>')
        linux_source = (
            '<program><function name="mix" params="a:u64" returns="u64">'
            '<let name="c" type="u64" value="3"/>'
            '<set name="c" value="c ^ (c &gt;&gt; 7)"/>'
            '<return value="c + a"/></function>'
            '<main><print value="mix(3)"/></main></program>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        expected_user = compile_user_source(user_source).image
        expected_kernel = compile_kernel_source(kernel_source).obj

        # The fold sits inside the gate: with the whole scalar-update pass
        # switched off the Ring3 and kernel artifacts must be the same bytes,
        # while the Linux program's bytes must change (the fold ran there).
        with mock.patch.object(_CodeGen, "_emit_scalar_update",
                               lambda self, node, frame: False):
            self.assertEqual(compile_user_source(user_source).image, expected_user)
            self.assertEqual(compile_kernel_source(kernel_source).obj, expected_kernel)
            plain_linux = compile_source(linux_source).text
        self.assertNotEqual(plain_linux, compile_source(linux_source).text)
        # The Linux program's home is R8 here (the parameter takes RDI).
        self.assertIn(self.sequence(8, 7), compile_source(linux_source).text)
        self.assertNotIn(self.sequence(8, 7), expected_kernel)

class SlotMemoryOperandTests(unittest.TestCase):
    """N2.23: a slot leaf operand is named by the instruction (memory operand)."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n223-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def slot_of(self, source: str, name: str) -> int:
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        binding = next(node.binding for node in entry
                       if getattr(getattr(node, "binding", None), "name", None) == name)
        return frame.slots[binding.id]

    def test_a_slot_leaf_right_operand_uses_one_memory_add(self):
        source = native_program(
            '<input name="k" type="u64"/><let name="x" type="u64" value="k"/>'
            '<let name="w" type="u64" value="k + 5"/>'
            '<let name="y" type="u64" value="x + w"/><print value="y"/>')
        slot = self.slot_of(source, "w")
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.alu_r64_rmem(_ALU_RM["add"], RAX, slot)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_load(RCX, slot)), image.text)
        self.check(image, b"11\n", stdin=b"3\n")

    def test_the_commuted_slot_leaf_uses_the_same_memory_form(self):
        source = native_program(
            '<input name="k" type="u64"/><let name="x" type="u64" value="k"/>'
            '<let name="w" type="u64" value="k + 5"/>'
            '<let name="y" type="u64" value="w + x"/><print value="y"/>')
        slot = self.slot_of(source, "x")
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.alu_r64_rmem(_ALU_RM["add"], RAX, slot)), image.text)
        self.check(image, b"11\n", stdin=b"3\n")

    def test_a_slot_leaf_multiply_uses_one_memory_imul(self):
        source = native_program(
            '<input name="k" type="u64"/><let name="x" type="u64" value="k"/>'
            '<let name="w" type="u64" value="k + 5"/>'
            '<let name="y" type="u64" value="x * w"/><print value="y"/>')
        slot = self.slot_of(source, "w")
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.imul_r64_rmem(RAX, slot)), image.text)
        self.assertNotIn(encoded(lambda a: a.imul_rr(RAX, RCX)), image.text)
        self.check(image, b"24\n", stdin=b"3\n")

    def test_compare_against_a_slot_leaf_uses_a_memory_cmp(self):
        source = native_program(
            '<input name="k" type="u64"/><let name="x" type="u64" value="k"/>'
            '<let name="w" type="u64" value="k + 5"/>'
            '<let name="c" type="u64" value="0"/>'
            '<if test="x &lt; w"><set name="c" value="1"/></if>'
            '<print value="c"/>')
        slot = self.slot_of(source, "w")
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.alu_r64_rmem(_ALU_RM["cmp"], RAX, slot)), image.text)
        self.check(image, b"1\n", stdin=b"3\n")

    def test_a_register_homed_left_compare_names_the_slot(self):
        # N2.58 folds a compile-time constant bound into its immediate; keep a
        # runtime bound (an <input> value) so the right operand stays a slot.
        source = native_program(
            '<let name="a" type="u64" value="3"/><input name="b" type="u64"/>'
            '<let name="i" type="u64" value="0"/><let name="n" type="u64" value="0"/>'
            '<while test="i &lt; b" max="10"><if test="a &lt;= i">'
            '<set name="n" value="n + 1"/></if><set name="i" value="i + 1"/></while>'
            '<print value="n"/>')
        slot = self.slot_of(source, "b")
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        i_id = next(node.binding.id for node in entry
                    if getattr(getattr(node, "binding", None), "name", None) == "i")
        home = frame.registers[i_id]
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.alu_r64_rmem(_ALU_RM["cmp"], home, slot)), image.text)
        self.check(image, b"6\n", stdin=b"9\n")

    def test_signed_and_unsigned_arithmetic_results_agree(self):
        source = (
            '<program><function name="f" params="a:u64,b:u64" returns="u64">'
            '<let name="x" type="u64" value="a"/>'
            '<let name="w" type="u64" value="b + 7"/>'
            '<let name="r" type="u64" value="0"/>'
            '<if test="x &lt; w"><set name="r" value="1"/></if>'
            '<return value="((x + w) ^ (x * w)) + r"/></function>'
            '<main><print value="f(3, 9)"/><print value="f(18446744073709551615, 0)"/></main></program>')
        mask = (1 << 64) - 1
        a = ((((3 + 16) & mask) ^ ((3 * 16) & mask)) + 1) & mask
        b = (((((1 << 64) - 1) + 7) & mask) ^ ((((1 << 64) - 1) * 7) & mask)) & mask
        self.check(compile_source(source), f"{a}\n{b}\n".encode())

    def test_a_forwarded_leaf_keeps_the_rcx_operand(self):
        source = native_program(
            '<input name="k" type="u64"/><let name="x" type="u64" value="k + 1"/>'
            '<let name="y" type="u64" value="x + 2"/><print value="y"/>')
        image = compile_source(source)
        self.assertNotIn(encoded(lambda a: a.alu_r64_rmem(_ALU_RM["add"], RAX, -16)), image.text)
        self.check(image, b"8\n", stdin=b"5\n")


class SlotLiteralStoreTests(unittest.TestCase):
    """N2.24: a literal slot write is one MOV [slot], imm32."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n224-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_a_slot_literal_let_is_one_immediate_store(self):
        source = native_program(
            '<let name="a" type="u64" value="1"/><let name="b" type="u64" value="2"/>'
            '<let name="c" type="u64" value="3"/><let name="d" type="u64" value="4"/>'
            '<let name="e" type="u64" value="5"/><let name="f" type="u64" value="6"/>'
            '<print value="a"/><print value="b"/><print value="c"/><print value="d"/>'
            '<print value="e"/><print value="f"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_store_imm32(-8, 1)), image.text)
        self.assertNotIn(bytes.fromhex("b8 01 00 00 00 48 89 45 f8"), image.text)
        self.check(image, b"1\n2\n3\n4\n5\n6\n")

    def test_a_negative_literal_stores_as_a_sign_extended_immediate(self):
        source = native_program(
            '<let name="a" type="i64" value="-3"/><let name="b" type="i64" value="-4"/>'
            '<let name="c" type="i64" value="-5"/><let name="d" type="i64" value="-6"/>'
            '<let name="e" type="i64" value="-7"/><let name="f" type="i64" value="-8"/>'
            '<print value="a"/><print value="b"/><print value="c"/><print value="d"/>'
            '<print value="e"/><print value="f"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_store_imm32(-8, -3)), image.text)
        self.check(image, b"-3\n-4\n-5\n-6\n-7\n-8\n")

    def test_a_literal_that_does_not_fit_imm32_keeps_the_general_path(self):
        source = native_program(
            '<let name="a" type="u64" value="1"/><let name="b" type="u64" value="2"/>'
            '<let name="c" type="u64" value="3"/><let name="d" type="u64" value="4"/>'
            '<let name="e" type="u64" value="5"/><let name="f" type="u64" value="5000000000"/>'
            '<print value="a"/><print value="b"/><print value="c"/><print value="d"/>'
            '<print value="e"/><print value="f"/>')
        image = compile_source(source)
        # N2.63: entry code names the MOVABS-only literal through its pooled
        # .data word (7-byte RIP-relative load) and still stores it to the slot.
        self.assertIn(struct.pack("<Q", 5000000000), image.data)
        self.assertNotIn(bytes.fromhex("48 b8"), image.text)
        self.check(image, b"1\n2\n3\n4\n5\n5000000000\n")

    def test_a_static_array_element_literal_store_is_an_immediate(self):
        source = native_program(
            '<array name="a" type="u64" length="4"/>'
            '<store name="a" index="3" value="123"/><print value="a[2]"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_store_imm32(-8, 123)), image.text)
        self.check(image, b"0\n")

    def test_a_literal_whose_next_statement_reads_it_keeps_the_forwarding_copy(self):
        source = native_program(
            '<let name="x" type="u64" value="9"/><print value="x"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_rr(RDI, RAX)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_store_imm32(-8, 9)), image.text)
        self.check(image, b"9\n")

    def test_a_slot_literal_set_inside_a_loop_is_an_immediate(self):
        source = native_program(
            '<let name="a" type="u64" value="1"/><let name="b" type="u64" value="2"/>'
            '<let name="c" type="u64" value="3"/><let name="d" type="u64" value="4"/>'
            '<let name="e" type="u64" value="5"/><let name="x" type="u64" value="0"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 3" max="10"><set name="x" value="7"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a"/><print value="b"/><print value="c"/><print value="d"/>'
            '<print value="e"/><print value="x"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_store_imm32(-48, 7)), image.text)
        self.check(image, b"1\n2\n3\n4\n5\n7\n")


class SlotMemoryOperandGateTests(unittest.TestCase):
    def test_the_memory_operand_forms_never_run_for_ring3_or_kernel(self) -> None:
        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2 lowering ran on a non-Linux target")

        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" type="u64" value="a"/>'
            '<let name="w" type="u64" value="b + 7"/>'
            '<return value="x + x + w"/></function>'
            '<onboot><print value="mix(3, 9)"/><halt/></onboot></kernel>')
        linux_source = (
            '<program><function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" type="u64" value="a"/>'
            '<let name="w" type="u64" value="b + 7"/>'
            '<return value="x + x + w"/></function>'
            '<main><print value="mix(3, 9)"/></main></program>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        expected_user = compile_user_source(user_source).image
        expected_kernel = compile_kernel_source(kernel_source).obj

        with mock.patch.object(_Assembler, "alu_r64_rmem", refuse), \
                mock.patch.object(_Assembler, "imul_r64_rmem", refuse):
            self.assertEqual(compile_user_source(user_source).image, expected_user)
            self.assertEqual(compile_kernel_source(kernel_source).obj, expected_kernel)
            with self.assertRaises(AssertionError):
                compile_source(linux_source)


class SlotLiteralStoreGateTests(unittest.TestCase):
    def test_the_immediate_slot_store_never_runs_for_ring3_or_kernel(self) -> None:
        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2 lowering ran on a non-Linux target")

        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" type="u64" value="a"/>'
            '<let name="w" type="u64" value="b + 7"/>'
            '<let name="k" type="u64" value="5"/>'
            '<let name="j" type="u64" value="6"/>'
            '<return value="x + w + k + j + k"/></function>'
            '<onboot><print value="mix(3, 9)"/><halt/></onboot></kernel>')
        linux_source = (
            '<program><function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" type="u64" value="a"/>'
            '<let name="w" type="u64" value="b + 7"/>'
            '<let name="k" type="u64" value="5"/>'
            '<let name="j" type="u64" value="6"/>'
            '<return value="x + w + k + j + k"/></function>'
            '<main><print value="mix(3, 9)"/></main></program>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        expected_user = compile_user_source(user_source).image
        expected_kernel = compile_kernel_source(kernel_source).obj

        original = _CodeGen._emit_slot_literal
        fired = []

        def spy(self, *arguments, **keywords):
            result = original(self, *arguments, **keywords)
            fired.append(result)
            return result

        with mock.patch.object(_CodeGen, "_emit_slot_literal", spy):
            fired.clear()
            self.assertEqual(compile_user_source(user_source).image, expected_user)
            self.assertFalse(any(fired))
            fired.clear()
            self.assertEqual(compile_kernel_source(kernel_source).obj, expected_kernel)
            self.assertFalse(any(fired))
            fired.clear()
            compile_source(linux_source)
            self.assertTrue(any(fired))



class ZeroRegisterTests(unittest.TestCase):
    """N2.25: a register zeroed inside the gate uses the 32-bit XOR idiom."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n225-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_a_loop_counter_home_is_zeroed_with_the_short_xor(self):
        source = native_program(
            '<let name="s" type="u64" value="0"/>'
            '<while test="s &lt; 3" max="10"><set name="s" value="s + 1"/></while>'
            '<print value="s"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.zero_r32(RAX)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_ri(RAX, 0, bits=32)), image.text)
        self.check(image, b"3\n")

    def test_an_overshift_zeroes_rax_with_the_short_xor(self):
        source = native_program(
            '<let name="v" type="u64" value="5"/><print value="v &gt;&gt; 64"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.zero_r32(RAX)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_ri(RAX, 0, bits=32)), image.text)
        self.check(image, b"0\n")

    def test_an_unsigned_divide_zeroes_rdx_with_the_short_xor(self):
        source = native_program(
            '<let name="a" type="u64" value="7"/><let name="b" type="u64" value="3"/>'
            '<print value="a / b"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.zero_r32(RDX)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_ri(RDX, 0, bits=32)), image.text)
        self.check(image, b"2\n")

    def test_a_signed_remainder_of_minus_one_zeroes_rax_with_the_short_xor(self):
        source = native_program(
            '<let name="a" type="i64" value="-7"/><let name="b" type="i64" value="-1"/>'
            '<print value="a % b"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.zero_r32(RAX)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_ri(RAX, 0, bits=32)), image.text)
        self.check(image, b"0\n")

    def test_the_zeroed_value_is_exact_after_compare_select_and_loop(self):
        source = native_program(
            '<let name="z" type="u64" value="0"/>'
            '<let name="v" type="u64" value="5"/>'
            '<print value="v &gt;&gt; 64"/>'
            '<if test="z == 0"><print value="1"/></if>'
            '<if test="(v &gt;&gt; 64) == 0"><print value="2"/></if>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="s &lt; 3" max="10"><set name="s" value="s + 1"/></while>'
            '<print value="s"/>'
            '<let name="q" type="u64" value="7"/><let name="r" type="u64" value="3"/>'
            '<print value="q / r"/><print value="q % r"/>')
        self.check(compile_source(source), b"0\n1\n2\n3\n2\n1\n")

    def test_a_home_at_or_above_eight_keeps_the_64bit_xor(self):
        source = native_program(
            '<let name="s" type="u64" value="0"/>'
            '<while test="s &lt; 3" max="10"><set name="s" value="s + 1"/></while>'
            '<print value="s"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["xor"], R12, R12)), image.text)


class ZeroRegisterGateTests(unittest.TestCase):
    def test_the_short_zero_xor_never_runs_for_ring3_or_kernel(self) -> None:
        short = encoded(lambda a: a.zero_r32(RAX))
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64" returns="u64">'
            '<let name="s" type="u64" value="0"/>'
            '<while test="s &lt; 3" max="10"><set name="s" value="s + 1"/></while>'
            '<return value="s + a"/></function>'
            '<onboot><print value="mix(3)"/><halt/></onboot></kernel>')
        linux_source = (
            '<program><main>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="s &lt; 3" max="10"><set name="s" value="s + 1"/></while>'
            '<print value="s"/></main></program>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        expected_user = compile_user_source(user_source).image
        expected_kernel = compile_kernel_source(kernel_source).obj
        self.assertNotIn(short, expected_kernel)
        self.assertNotIn(short, expected_user)
        self.assertIn(short, compile_source(linux_source).text)



class ZeroAccumulatorShortXorTests(unittest.TestCase):
    """N2.26: zeroing inside the gate uses the two-byte 32-bit XOR where it fits."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n226-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_a_zero_literal_uses_the_two_byte_xor_not_the_64bit_one(self):
        source = native_program('<print value="0"/>')
        image = compile_source(source)
        short = encoded(lambda a: a.zero_r32(RAX))
        long = encoded(lambda a: a.alu_rr(_ALU["xor"], RAX, RAX))
        self.assertIn(short, image.text)
        self.assertNotIn(long, image.text)
        self.check(image, b"0\n")

    def test_the_helper_zero_sites_use_the_two_byte_xor(self):
        # A program that prints runs flush_stdout, which zeroes RAX before the
        # stdout byte count is stored; read_word zeroes RAX and RDI on entry.
        source = native_program(
            '<let name="v" type="u64" value="0"/><print value="v"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.zero_r32(RAX)), image.text)
        self.check(image, b"0\n")

    def test_a_register_at_or_above_eight_keeps_the_64bit_xor(self):
        # A helper zeroes R8 (above R7): it has no 2-byte form, so the 64-bit
        # XOR stays (4d 31 c0), the same bytes as before this slice.
        source = native_program('<print value="0"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["xor"], R8, R8)), image.text)
        self.assertNotIn(encoded(lambda a: a.zero_r32(R8)), image.text)

    def test_the_short_zero_values_stay_exact_after_select_loop_and_divide(self):
        source = native_program(
            '<let name="z" type="u64" value="0"/>'
            '<let name="a" type="u64" value="7"/>'
            '<let name="b" type="u64" value="3"/>'
            '<print value="z"/>'
            '<print value="a / b"/><print value="a % b"/>'
            '<print value="a &gt;&gt; 64"/>'
            '<if test="z == 0"><print value="1"/></if>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="s &lt; 3" max="10"><set name="s" value="s + 1"/></while>'
            '<print value="s"/>')
        self.check(compile_source(source), b"0\n2\n1\n0\n1\n3\n")


class FallthroughJumpTests(unittest.TestCase):
    """N2.27: a JMP to the very next byte is not emitted inside the gate."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n227-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_a_trailing_halt_emits_no_fallthrough_jump(self):
        # <halt/> at the end of the entry body used to emit JMP rel32 to the
        # exit label bound on the next byte, which branch relaxation then
        # turned into EB 00. The jump is dropped instead.
        image = compile_source(native_program('<print value="1"/><halt/>'))
        self.assertNotIn(b"\xeb\x00", image.text)
        self.check(image, b"1\n")

    def test_the_exit_label_stays_reachable_after_the_dropped_jump(self):
        # The exit block (the syscall that sets the status) is still the code
        # the trailing <halt/> falls into, and the program ends normally.
        image = compile_source(native_program('<print value="4"/><halt/>'))
        self.assertIn(b"\x0f\x05", image.text)          # SYSCALL of the exit
        self.check(image, b"4\n")

    def test_the_dropped_jump_leaves_the_exit_path_working(self):
        # Conditional branches around the dropped site still reach the exit
        # and the helper calls that follow it.
        source = native_program(
            '<if test="1 == 1"><print value="2"/></if><halt/>')
        self.check(compile_source(source), b"2\n")

    def test_ring3_and_kernel_keep_the_long_jump(self):
        kernel_source = (
            '<kernel arch="x86_64">'
            '<onboot><print value="1"/><halt/></onboot></kernel>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        kernel = compile_kernel_source(kernel_source).obj
        user = compile_user_source(user_source).image
        self.assertIn(b"\xe9\x00\x00\x00\x00", kernel)
        self.assertIn(b"\xe9\x00\x00\x00\x00", user)
        linux = compile_source(native_program('<print value="1"/><halt/>')).text
        self.assertNotIn(b"\xeb\x00", linux)


class ForwardedLeafSelfOperandTests(unittest.TestCase):
    """N2.28: a forwarded leaf operand operates on itself in RAX."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n228-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_a_squared_forwarded_leaf_multiplies_rax_by_itself(self):
        # x * x: the left load leaves x forwarded in RAX, so the right operand
        # is already there and the product is IMUL RAX, RAX (4 B) instead of
        # MOV RCX, RAX + IMUL RAX, RCX.
        source = native_program(
            '<let name="x" type="u64" value="7"/>'
            '<let name="y" type="u64" value="x * x"/><print value="y"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.imul_rr(RAX, RAX)), image.text)
        self.assertNotIn(encoded(lambda a: a.imul_rr(RAX, RCX)), image.text)
        self.check(image, b"49\n")

    def test_add_and_sub_forwarded_leaf_operate_on_rax(self):
        source = native_program(
            '<let name="x" type="u64" value="9"/>'
            '<print value="x + x"/><print value="x - x"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["add"], RAX, RAX)), image.text)
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["sub"], RAX, RAX)), image.text)
        self.check(image, b"18\n0\n")

    def test_the_self_operand_values_stay_exact_for_wide_and_signed_types(self):
        source = native_program(
            '<let name="a" type="u64" value="18446744073709551615"/>'
            '<print value="a * a"/><print value="a + a"/>'
            '<let name="b" type="i64" value="-3"/><print value="b * b"/>'
            '<let name="c" type="u32" value="4000000000"/>'
            '<print value="c + c"/>')
        mask = (1 << 64) - 1
        a = mask
        expected = [
            (a * a) & mask, (a + a) & mask, 9, (8000000000) & 0xFFFFFFFF,
        ]
        self.check(compile_source(source),
                   ("\n".join(str(v) for v in expected) + "\n").encode())

    def test_a_forwarded_leaf_is_not_used_when_the_right_side_differs(self):
        # x + y with y a different slot leaf keeps the slot memory operand.
        source = native_program(
            '<let name="x" type="u64" value="4"/>'
            '<let name="y" type="u64" value="5"/>'
            '<print value="x + y"/>')
        image = compile_source(source)
        self.assertNotIn(encoded(lambda a: a.alu_rr(_ALU["add"], RAX, RAX)), image.text)
        self.check(image, b"9\n")

    def test_the_self_operand_never_runs_for_ring3_or_kernel(self):
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="sq" params="a:u64" returns="u64">'
            '<let name="b" type="u64" value="a"/>'
            '<return value="b * b"/></function>'
            '<onboot><print value="sq(7)"/><halt/></onboot></kernel>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        kernel = compile_kernel_source(kernel_source).obj
        user = compile_user_source(user_source).image
        self.assertNotIn(encoded(lambda a: a.imul_rr(RAX, RAX)), kernel)
        self.assertNotIn(encoded(lambda a: a.imul_rr(RAX, RAX)), user)


class IncrementDecrementTests(unittest.TestCase):
    """N2.29: ADD/SUB by one uses the one-byte shorter INC/DEC form."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n229-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_add_one_to_rax_uses_inc(self):
        source = native_program(
            '<let name="x" type="u64" value="5"/><print value="x + 1"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.inc_rr(RAX)), image.text)
        self.assertNotIn(encoded(lambda a: a.alu_imm(0, RAX, 1)), image.text)
        self.check(image, b"6\n")

    def test_increment_by_one_into_a_home_uses_inc(self):
        source = native_program(
            '<let name="x" type="u64" value="5"/>'
            '<for name="i" from="0" to="3"><set name="x" value="x + 1"/></for>'
            '<print value="x"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.inc_rr(R12)), image.text)
        self.check(image, b"9\n")

    def test_subtract_one_uses_dec(self):
        source = native_program(
            '<let name="x" type="u64" value="5"/><print value="x - 1"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.dec_rr(RAX)), image.text)
        self.check(image, b"4\n")

    def test_other_immediates_keep_the_alu_form(self):
        # A slot-homed left keeps the immediate ALU form (N2.29); a register
        # home takes the N2.48 LEA fold instead.
        for expression, digit, value, expected in (
                ("x + 2", 0, 2, b"7\n"), ("x - 3", 5, 3, b"2\n")):
            source = native_program(
                f'<let name="x" type="u64" value="5"/><print value="{expression}"/>')
            image = compile_source(source)
            self.assertIn(encoded(lambda a: a.alu_imm(digit, RAX, value)), image.text)
            self.check(image, expected)

    def test_the_inc_form_never_runs_for_ring3_or_kernel(self):
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="f" params="a:u64" returns="u64">'
            '<let name="c" type="u64" value="a"/>'
            '<return value="c + 1"/></function>'
            '<onboot><print value="f(3)"/><halt/></onboot></kernel>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        kernel = compile_kernel_source(kernel_source).obj
        user = compile_user_source(user_source).image
        self.assertNotIn(encoded(lambda a: a.inc_rr(RAX)), kernel)
        self.assertNotIn(encoded(lambda a: a.inc_rr(RAX)), user)
        linux = compile_source(native_program(
            '<let name="x" type="u64" value="1"/><print value="x + 1"/>')).text
        self.assertIn(encoded(lambda a: a.inc_rr(RAX)), linux)


class LeaDisplacementFoldTests(unittest.TestCase):
    """N2.48: MOV dst, reg; ADD/SUB dst, imm folds into one LEA."""

    def check(self, image, expected: bytes) -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n248-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], capture_output=True, timeout=20,
                                      check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_lea_disp_encodings(self):
        self.assertEqual(encoded(lambda a: a.lea_disp(RAX, R12, 2)),
                         bytes.fromhex("49 8d 44 24 02"))
        self.assertEqual(encoded(lambda a: a.lea_disp(RAX, R13, -1)),
                         bytes.fromhex("49 8d 45 ff"))
        self.assertEqual(encoded(lambda a: a.lea_disp(R9, RBX, 0)),
                         bytes.fromhex("4c 8d 0b"))
        self.assertEqual(encoded(lambda a: a.lea_disp(RCX, RBP, 0x1234)),
                         bytes.fromhex("48 8d 8d 34 12 00 00"))

    def test_register_homed_left_folds_to_lea(self):
        source = native_program(
            '<let name="x" type="u64" value="5"/>'
            '<print value="x + 2"/><print value="x - 3"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.lea_disp(RAX, R12, 2)), image.text)
        self.assertIn(encoded(lambda a: a.lea_disp(RAX, R12, -3)), image.text)
        self.check(image, b"7\n2\n")

    def test_destination_form_folds_to_lea(self):
        source = native_program(
            '<for name="i" from="0" to="3">'
            '<let name="j" type="u64" value="i + 2"/>'
            '<print value="j"/></for>')
        image = compile_source(source)
        # N2.62 gives the loop-body ``j`` the leftover register R12, so the
        # destination form still folds ``i + 2`` into one LEA, now into R12.
        self.assertIn(encoded(lambda a: a.lea_disp(R12, RBX, 2)), image.text)
        self.check(image, b"2\n3\n4\n5\n")


class SingleBitShiftTests(unittest.TestCase):
    """N2.30: a shift by one uses the two-byte D1 form instead of C1 /4 ib."""

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n230-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_shift_right_by_one_uses_the_d1_form(self):
        source = native_program(
            '<let name="x" type="u64" value="16"/><print value="x >> 1"/>')
        image = compile_source(source)
        self.assertIn(bytes([0x48, 0xD1, 0xE8]), image.text)       # SHR RAX, 1
        self.assertNotIn(bytes([0x48, 0xC1, 0xE8, 0x01]), image.text)
        self.check(image, b"8\n")

    def test_shift_left_by_one_uses_the_d1_form(self):
        source = native_program(
            '<let name="x" type="u64" value="5"/><print value="x << 1"/>')
        image = compile_source(source)
        self.assertIn(bytes([0x48, 0xD1, 0xE0]), image.text)       # SHL RAX, 1
        self.assertNotIn(bytes([0x48, 0xC1, 0xE0, 0x01]), image.text)
        self.check(image, b"10\n")

    def test_other_shift_counts_keep_the_c1_form(self):
        source = native_program(
            '<let name="x" type="u64" value="64"/><print value="x >> 2"/>'
            '<print value="x >> 7"/>')
        image = compile_source(source)
        self.assertIn(bytes([0x48, 0xC1, 0xE8, 0x02]), image.text)
        self.assertIn(bytes([0x48, 0xC1, 0xE8, 0x07]), image.text)
        self.check(image, b"16\n0\n")

    def test_sar_by_one_uses_the_d1_form(self):
        asm = _Assembler()
        asm.sar_imm(RAX, 1)
        asm.sar_imm(RAX, 3)
        self.assertEqual(bytes(asm.code), bytes([0x48, 0xD1, 0xF8, 0x48, 0xC1, 0xF8, 0x03]))

    def test_the_d1_shift_form_never_runs_for_ring3_or_kernel(self):
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="f" params="a:u64" returns="u64">'
            '<return value="a >> 1"/></function>'
            '<onboot><print value="f(8)"/><halt/></onboot></kernel>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        kernel = compile_kernel_source(kernel_source).obj
        user = compile_user_source(user_source).image
        self.assertNotIn(bytes([0x48, 0xD1, 0xE8]), kernel)
        self.assertNotIn(bytes([0x48, 0xD1, 0xE8]), user)
        linux = compile_source(native_program(
            '<let name="x" type="u64" value="2"/><print value="x >> 1"/>')).text
        self.assertIn(bytes([0x48, 0xD1, 0xE8]), linux)


class LoopIndexStoreForwardTests(unittest.TestCase):
    """N2.31: a <for> index stored just before the body is not reloaded for the
    body's first read of that index."""

    STORE = bytes.fromhex("48 89 45 f8")    # MOV [rbp-8], RAX
    RELOAD = bytes.fromhex("48 8b 45 f8")   # MOV RAX, [rbp-8]

    def check(self, image, expected: bytes, stdin: bytes = b"") -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n231-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], input=stdin, capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_first_read_of_the_for_index_is_not_reloaded(self):
        # N2.81 aliases small non-zero starts to the counter register, so pin
        # N2.31's forward-store read on a start whose bound leaves the imm32
        # range (2**31 - 1 + 4 > 0x7FFFFFFF) and keeps the index slot.
        source = native_program(
            '<let name="x" type="u64" value="0"/>'
            '<for name="i" from="2147483647" to="2147483650">'
            '<set name="x" value="x + i"/>'
            '</for><print value="x"/>')
        image = compile_source(source)
        self.assertEqual(image.text.count(self.STORE), 1)
        self.assertEqual(image.text.count(self.RELOAD), 0)
        self.check(image, b"8589934594\n")

    def test_the_stored_index_is_still_read_when_something_runs_first(self):
        # Non-aliased start (bound above 0x7FFFFFFF) keeps the N2.31 slot path.
        source = native_program(
            '<for name="i" from="2147483647" to="2147483648">'
            '<print value="7"/><print value="i"/>'
            '</for>')
        image = compile_source(source)
        self.assertEqual(image.text.count(self.STORE), 1)
        self.check(image, b"7\n2147483647\n7\n2147483648\n")

    def test_a_reassigned_index_is_used_with_its_new_value(self):
        source = native_program(
            '<let name="x" type="u64" value="0"/>'
            '<for name="i" from="0" to="3">'
            '<set name="i" value="i + 10"/>'
            '<set name="x" value="x + i"/>'
            '</for><print value="x"/>')
        image = compile_source(source)
        self.check(image, b"46\n")

    def test_an_array_store_by_index_still_bounds_checks(self):
        source = native_program(
            '<array name="a" type="u64" length="4"/>'
            '<for name="i" from="0" to="3">'
            '<store name="a" index="i" value="i + 1"/>'
            '</for>'
            '<for name="j" from="0" to="3"><print value="a[j]"/></for>')
        image = compile_source(source)
        self.check(image, b"1\n2\n3\n4\n")

    def test_the_gate_off_compilation_keeps_the_reload(self):
        # The Ring3 and kernel compilations turn the operand gate off; their
        # bytes are untouched by N2.31. A Linux compile with the gate on drops
        # the reload, and the same program compiled for the kernel keeps it.
        source = ('<program><main><let name="x" type="u64" value="0"/>'
                  '<for name="i" from="0" to="3"><set name="x" value="x + i"/></for>'
                  '<print value="x"/><halt/></main></program>')
        linux = compile_source(source).text
        self.assertEqual(linux.count(self.RELOAD), 0)
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="f" params="a:u64" returns="u64">'
            '<let name="x" type="u64" value="0"/>'
            '<for name="i" from="0" to="3"><set name="x" value="x + i"/></for>'
            '<return value="x"/></function>'
            '<onboot><print value="f(1)"/><halt/></onboot></kernel>')
        kernel = compile_kernel_source(kernel_source).obj
        self.assertGreater(len(kernel), 0)
        self.assertNotIn(self.RELOAD, kernel)


class LoopIndexRegisterAliasTests(unittest.TestCase):
    """N2.42: a zero-start <for> index is its loop counter register itself."""

    STORE = bytes.fromhex("48 89 45 f8")    # MOV [rbp-8], RAX (the index slot)

    def check(self, image, expected: bytes) -> None:
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n242-") as directory:
            binary = Path(directory) / "native"
            image.write(binary)
            observed = subprocess.run([str(binary)], capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def program(self, first: int) -> str:
        return native_program(
            '<let name="x" type="u64" value="0"/>'
            f'<for name="i" from="{first}" to="{first + 3}">'
            '<set name="x" value="x + i"/></for><print value="x"/>')

    def test_a_zero_start_index_needs_no_slot(self):
        image = compile_source(self.program(0))
        self.assertNotIn(self.STORE, image.text)
        self.check(image, b"6\n")

    def test_a_nonzero_start_index_aliases_the_counter_register(self):
        # N2.81 biases the counter to ``first`` so a small non-zero start needs
        # no index slot either (the bound becomes first + count).
        image = compile_source(self.program(2))
        self.assertNotIn(self.STORE, image.text)
        self.assertIn(bytes.fromhex("6a 02 5b"), image.text)  # PUSH 2; POP home
        self.check(image, b"14\n")

    def test_a_reassigned_index_keeps_its_slot_and_new_value(self):
        source = native_program(
            '<let name="x" type="u64" value="0"/>'
            '<for name="i" from="0" to="3">'
            '<set name="i" value="i + 10"/><set name="x" value="x + i"/></for>'
            '<print value="x"/>')
        image = compile_source(source)
        self.assertIn(self.STORE, image.text)
        self.check(image, b"46\n")

    def test_the_gate_off_kernel_keeps_the_index_store(self):
        kernel_source = ('<kernel arch="x86_64"><onboot>'
                         '<let name="x" type="u64" value="0"/>'
                         '<for name="i" from="0" to="3">'
                         '<set name="x" value="x + i"/></for>'
                         '<print value="x"/><halt/></onboot></kernel>')
        kernel = compile_kernel_source(kernel_source).text
        self.assertIn(bytes.fromhex("48 8b 85 e8 ff ff ff 48 89 85 f0 ff ff ff"),
                      kernel)


class ZeroAccumulatorShortXorGateTests(unittest.TestCase):
    def test_the_two_byte_zero_xor_never_runs_for_ring3_or_kernel(self) -> None:
        short = encoded(lambda a: a.zero_r32(RAX))
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64" returns="u64">'
            '<let name="c" type="u64" value="0"/>'
            '<if test="a &lt; 7"><set name="c" value="1"/></if>'
            '<return value="c + a"/></function>'
            '<onboot><print value="mix(3)"/><halt/></onboot></kernel>')
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        kernel = compile_kernel_source(kernel_source).obj
        user = compile_user_source(user_source).image
        self.assertNotIn(short, kernel)
        self.assertNotIn(short, user)
        linux = compile_source(native_program('<print value="0"/>')).text
        self.assertIn(short, linux)


class U32CanonicalResultTests(unittest.TestCase):
    """N2.32: a u32 XOR, OR, AND or right shift already stays in 32 bits, so
    the trailing MOV EAX,EAX zero-extend (89 C0) is not emitted."""

    CLEAR = bytes.fromhex("89 c0")            # MOV EAX, EAX
    # a is above 2**31 so the range proof does not bound it; an operation that
    # can leave 32 bits must then keep its clear.
    PRELUDE = ('<let name="a" type="u32" value="4294967295"/>'
               '<let name="b" type="u32" value="3"/>')

    def body(self, expr: str) -> bytes:
        source = native_program(self.PRELUDE +
                                f'<let name="c" type="u32" value="{expr}"/>'
                                '<print value="c"/>')
        return compile_source(source).text

    def test_xor_or_and_and_shift_right_skip_the_clear(self):
        for expr in ("a ^ b", "a | b", "a &amp; b", "a &gt;&gt; 1"):
            self.assertEqual(self.body(expr).count(self.CLEAR), 0, expr)

    def test_add_shift_left_and_multiply_keep_the_clear(self):
        for expr in ("a + b", "a &lt;&lt; 1", "a * b"):
            self.assertEqual(self.body(expr).count(self.CLEAR), 1, expr)

    def test_a_proven_fitting_u32_value_skips_the_clear(self):
        # The loop counter is below 2**32, so narrowing it to u32 is a no-op
        # and the range proof drops the clear; an unknown source keeps it.
        source = native_program(
            '<for name="i" from="0" to="3">'
            '<let name="c" type="u32" value="u32(i)"/><print value="c"/></for>')
        self.assertEqual(compile_source(source).text.count(self.CLEAR), 0)
        source = native_program(
            '<array name="v" values="4294967295"/>'
            '<let name="c" type="u32" value="u32(v[0])"/>'
            '<print value="c"/>')
        self.assertEqual(compile_source(source).text.count(self.CLEAR), 1)

    def test_the_skipped_clear_still_prints_the_u32_result(self):
        if not HOST:
            return
        source = native_program('<let name="a" type="u32" value="7"/>'
                                '<let name="b" type="u32" value="3"/>'
                                '<let name="c" type="u32" value="a ^ b"/>'
                                '<print value="c"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n232-") as directory:
            binary = Path(directory) / "native"
            compile_source(source).write(binary)
            observed = subprocess.run([str(binary)], capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"4\n", b""))

    def test_the_gate_off_kernel_keeps_the_clear(self):
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="f" params="a:u32,b:u32" returns="u32">'
            '<return value="a ^ b"/></function>'
            '<onboot><print value="f(7,3)"/><halt/></onboot></kernel>')
        kernel = compile_kernel_source(kernel_source).obj
        self.assertIn(self.CLEAR, kernel)


class InlineCallDestinationTests(unittest.TestCase):
    """N2.33: an inlined call's result is computed straight into the
    destination home instead of the accumulator and a trailing copy."""

    FUNCTIONS = ('<function name="inc" params="x:u64" returns="u64">'
                 '<return value="x + 1"/></function>')

    def program(self) -> str:
        return ('<program>' + self.FUNCTIONS +
                '<main><let name="s" type="u64" value="0"/>'
                '<for name="i" from="0" to="3">'
                '<set name="s" value="inc(s)"/></for>'
                '<print value="s"/></main></program>')

    def test_the_inline_result_lands_in_the_home_without_the_rax_copy(self):
        image = compile_source(self.program())
        # The loop-carried home is updated in place: INC r12, not the
        # MOV rax,r12 / INC rax / MOV r12,rax round trip.
        self.assertIn(encoded(lambda a: a.inc_rr(R12)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R12, RAX)), image.text)

    def test_the_inline_call_still_computes_the_right_value(self):
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n233-") as directory:
            binary = Path(directory) / "native"
            compile_source(self.program()).write(binary)
            observed = subprocess.run([str(binary)], capture_output=True,
                                      timeout=20, check=False)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"4\n", b""))

    def test_the_gate_off_kernel_keeps_the_accumulator_copy(self):
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="inc" params="x:u64" returns="u64">'
            '<return value="x + 1"/></function>'
            '<onboot><let name="s" type="u64" value="0"/>'
            '<set name="s" value="inc(s)"/><print value="s"/><halt/></onboot></kernel>')
        kernel = compile_kernel_source(kernel_source).obj
        self.assertNotIn(encoded(lambda a: a.inc_rr(R12)), kernel)


class SlotDestinationUpdateTests(unittest.TestCase):
    """N2.34: a scalar whose home is a stack slot updates in place through a
    memory-destination instruction instead of load / apply / store."""

    def program(self) -> str:
        # Fourteen live locals: five get callee-saved register homes and the
        # rest fall to stack slots, so the slot path is exercised.
        lets = "".join(f'<let name="v{i}" type="u64" value="{i}"/>'
                       for i in range(14))
        sets = "".join(f'<set name="v{i}" value="v{i} + 1"/>' for i in range(14))
        uses = "".join(f'<print value="v{i}"/>' for i in range(14))
        return ("<program><main>" + lets
                + '<for name="k" from="0" to="2">' + sets + "</for>"
                + uses + "</main></program>")

    def test_the_slot_update_uses_the_memory_destination_form(self):
        image = compile_source(self.program())
        self.assertIn(encoded(lambda a: a.mem_inc_dec(-8, True)), image.text)

    def test_the_slot_update_still_computes_the_right_value(self):
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n234-") as directory:
            binary = Path(directory) / "native"
            compile_source(self.program()).write(binary)
            observed = subprocess.run([str(binary)], capture_output=True,
                                      timeout=20, check=False)
        expected = b"".join(f"{i + 3}\n".encode() for i in range(14))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_the_gate_off_kernel_keeps_the_load_apply_store(self):
        lets = "".join(f'<let name="v{i}" type="u64" value="{i}"/>'
                       for i in range(14))
        sets = "".join(f'<set name="v{i}" value="v{i} + 1"/>' for i in range(14))
        uses = "".join(f'<print value="v{i}"/>' for i in range(14))
        kernel_source = ("<kernel arch=\"x86_64\"><onboot>" + lets
                         + '<for name="k" from="0" to="2">' + sets + "</for>"
                         + uses + "<halt/></onboot></kernel>")
        kernel = compile_kernel_source(kernel_source).obj
        self.assertNotIn(encoded(lambda a: a.mem_inc_dec(-8, True)), kernel)


class U32NormalizeResidualTests(unittest.TestCase):
    """N2.35: three more u32 results skip the trailing MOV EAX,EAX: a constant
    strength mask/shift form, a u64 logical right shift converted to u32, and
    a call returning u32."""

    CLEAR = bytes.fromhex("89 c0")            # MOV EAX, EAX
    CALL = ('<function name="f" params="a:u32, b:u32, c:u32, d:u32, e:u32" returns="u32">'
            '<let name="t" type="u32" value="a ^ 1"/>'
            '<return value="t"/></function>')

    def body(self, extra: str, functions: str = "") -> bytes:
        return compile_source(native_program(extra, functions)).text

    def test_the_constant_form_skips_the_clear(self):
        image = self.body('<let name="a" type="u32" value="37"/>'
                          '<let name="c" type="u32" value="a % 64"/>'
                          '<print value="c"/>')
        self.assertEqual(image.count(self.CLEAR), 0)

    def test_the_wide_right_shift_conversion_skips_the_clear(self):
        image = self.body('<let name="x" type="u64" value="1234567890123456789"/>'
                          '<let name="c" type="u32" value="u32(x &gt;&gt; 63)"/>'
                          '<print value="c"/>')
        self.assertEqual(image.count(self.CLEAR), 0)

    def test_a_u32_call_result_skips_the_clear(self):
        image = self.body('<let name="c" type="u32" value="f(7, 0, 0, 0, 0)"/>'
                          '<print value="c"/>', self.CALL)
        self.assertEqual(image.count(self.CLEAR), 0)

    def test_the_results_stay_exact(self):
        if not HOST:
            return
        source = native_program(
            '<let name="a" type="u32" value="37"/>'
            '<let name="c" type="u32" value="a % 64"/><print value="c"/>'
            '<let name="x" type="u64" value="1234567890123456789"/>'
            '<let name="d" type="u32" value="u32(x &gt;&gt; 63)"/><print value="d"/>'
            '<let name="e" type="u32" value="f(7, 0, 0, 0, 0)"/><print value="e"/>', self.CALL)
        with tempfile.TemporaryDirectory(prefix="htmlk-n235-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"37\n0\n6\n", b""))

    def test_the_gate_off_kernel_keeps_the_clears(self):
        kernel_source = (
            '<kernel arch="x86_64">'
            '<function name="f" params="a:u32" returns="u32">'
            '<return value="a ^ 1"/></function>'
            '<onboot><let name="a" type="u32" value="37"/>'
            '<let name="c" type="u32" value="a % 64"/><print value="c"/>'
            '<print value="f(7)"/><halt/></onboot></kernel>')
        kernel = compile_kernel_source(kernel_source).obj
        self.assertGreaterEqual(kernel.count(self.CLEAR), 2)


class SlotElementUpdateTests(unittest.TestCase):
    """N2.36: a static-index array element whose home is a stack slot updates
    in place through a memory-destination instruction instead of load / apply /
    store."""

    def program(self) -> str:
        # Six elements: the first few take callee-saved registers and the rest
        # keep their stack slots, so the slot element path is exercised.
        values = ", ".join(["0"] * 6)
        stores = "".join(
            f'<store name="a" index="{i}" value="a[{i}] + 1"/>' for i in range(6))
        prints = "".join(f'<print value="a[{i}]"/>' for i in range(6))
        return ("<program><main>"
                f'<array name="a" values="{values}"/>'
                f'<for name="k" from="0" to="2">{stores}</for>'
                + prints + "</main></program>")

    def test_the_slot_element_update_uses_the_memory_destination_form(self):
        image = compile_source(self.program())
        self.assertIn(encoded(lambda a: a.mem_inc_dec(-8, True)), image.text)

    def test_the_slot_element_update_still_computes_the_right_value(self):
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n236-") as directory:
            observed = run_native(self.program(), Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"3\n" * 6, b""))

    def test_the_gate_off_kernel_keeps_the_load_apply_store(self):
        values = ", ".join(["0"] * 6)
        stores = "".join(
            f'<store name="a" index="{i}" value="a[{i}] + 1"/>' for i in range(6))
        prints = "".join(f'<print value="a[{i}]"/>' for i in range(6))
        kernel_source = (
            '<kernel arch="x86_64"><onboot>'
            f'<array name="a" values="{values}"/>'
            f'<for name="k" from="0" to="2">{stores}</for>'
            + prints + "<halt/></onboot></kernel>")
        kernel = compile_kernel_source(kernel_source).obj
        self.assertNotIn(encoded(lambda a: a.mem_inc_dec(-8, True)), kernel)


class SlotLeafStoreTests(unittest.TestCase):
    """N2.37: a slot-homed local bound from a register-resident leaf stores
    that register straight into its slot instead of MOV RAX, reg plus
    MOV [slot], RAX."""

    def program(self) -> str:
        # Six live locals take the callee-saved homes; the seventh falls
        # to a stack slot, so a direct slot store is exercised.
        lets = "".join(f'<let name="v{i}" type="u64" value="{i + 1}"/>'
                       for i in range(7))
        return ("<program><main>" + lets
                + '<let name="copy" type="u64" value="v0"/>'
                + '<print value="v0"/><print value="copy"/><print value="v6"/>'
                + "</main></program>")

    def test_the_slot_leaf_store_uses_the_direct_store(self):
        image = compile_source(self.program())
        self.assertIn(encoded(lambda a: a.mov_store(-56, R12)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(RAX, R12)), image.text)

    def test_the_slot_leaf_store_still_computes_the_right_value(self):
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n237-") as directory:
            observed = run_native(self.program(), Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"1\n1\n7\n", b""))

    def test_the_gate_off_kernel_keeps_the_accumulator_store(self):
        lets = "".join(f'<let name="v{i}" type="u64" value="{i + 1}"/>'
                       for i in range(7))
        kernel_source = (
            '<kernel arch="x86_64"><onboot>' + lets
            + '<let name="copy" type="u64" value="v0"/>'
            + '<print value="v0"/><print value="copy"/><print value="v6"/><halt/>'
            + "</onboot></kernel>")
        kernel = compile_kernel_source(kernel_source).obj
        self.assertNotIn(encoded(lambda a: a.mov_store(-56, R12)), kernel)

class IndexedElementUpdateTests(unittest.TestCase):
    """N2.38: an array element addressed by a computed index updates in place
    through a memory-destination instruction instead of load / apply / store."""

    def program(self) -> str:
        values = ", ".join(["0"] * 6)
        return ("<program><main>"
                f'<array name="a" values="{values}"/>'
                '<for name="k" from="0" to="5">'
                '<store name="a" index="k" value="a[k] + 1"/>'
                '<store name="a" index="k" value="a[k] + 5"/>'
                '</for>'
                '<print value="a[0]"/><print value="a[5]"/>'
                "</main></program>")

    def test_the_indexed_element_update_uses_the_memory_destination_form(self):
        image = compile_source(self.program())
        self.assertIn(encoded(lambda a: a.mem_inc_dec_indexed(RBX, -48, True)), image.text)
        self.assertIn(encoded(lambda a: a.mem_alu_imm_indexed(0, RBX, -48, 5)), image.text)

    def test_the_indexed_element_update_still_computes_the_right_value(self):
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n238-") as directory:
            observed = run_native(self.program(), Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"6\n6\n", b""))

    def test_a_different_index_binding_keeps_the_general_store(self):
        source = ("<program><main>"
                  '<array name="a" values="0, 0, 0, 0"/>'
                  '<let name="i" type="u64" value="1"/>'
                  '<let name="j" type="u64" value="2"/>'
                  '<store name="a" index="i" value="a[j] + 1"/>'
                  '<print value="a[1]"/><print value="a[2]"/>'
                  "</main></program>")
        image = compile_source(source)
        self.assertNotIn(encoded(lambda a: a.mem_inc_dec_indexed(RAX, -32, True)), image.text)

    def test_the_gate_off_kernel_keeps_the_load_apply_store(self):
        values = ", ".join(["0"] * 6)
        kernel_source = (
            '<kernel arch="x86_64"><onboot>'
            f'<array name="a" values="{values}"/>'
            '<for name="k" from="0" to="5">'
            '<store name="a" index="k" value="a[k] + 1"/>'
            '</for>'
            '<print value="a[0]"/><print value="a[5]"/><halt/>'
            "</onboot></kernel>")
        kernel = compile_kernel_source(kernel_source).obj
        self.assertNotIn(encoded(lambda a: a.mem_inc_dec_indexed(RAX, -48, True)), kernel)


class ZeroRaxReuseTests(unittest.TestCase):
    """N2.39: a literal-zero store reuses an RAX that is already zero."""

    XOR = encoded(lambda a: a.zero_r32(RAX))

    def program(self) -> str:
        return ("<program><main>"
                '<let name="a" type="u64" value="0"/>'
                '<let name="b" type="u64" value="0"/>'
                '<let name="c" type="u64" value="0"/>'
                '<print value="a"/><print value="b"/><print value="c"/>'
                "</main></program>")

    def test_consecutive_zero_stores_share_one_zeroing(self):
        image = compile_source(self.program())
        self.assertIn(self.XOR + encoded(lambda a: a.mov_store(-8, RAX)), image.text)
        self.assertNotIn(self.XOR + encoded(lambda a: a.mov_store(-16, RAX)), image.text)
        self.assertNotIn(self.XOR + encoded(lambda a: a.mov_store(-24, RAX)), image.text)
        self.assertIn(encoded(lambda a: a.mov_store(-24, RAX)), image.text)

    def test_the_reused_zero_still_computes_the_right_value(self):
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n239-") as directory:
            observed = run_native(self.program(), Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"0\n0\n0\n", b""))

    def test_a_clobbered_rax_zeroes_again(self):
        source = ("<program><main>"
                  '<let name="a" type="u64" value="0"/>'
                  '<print value="a"/>'
                  '<let name="b" type="u64" value="0"/>'
                  '<print value="b"/>'
                  "</main></program>")
        image = compile_source(source)
        self.assertIn(self.XOR + encoded(lambda a: a.mov_store(-16, RAX)), image.text)

    def test_the_gate_off_kernel_keeps_each_zeroing(self):
        kernel_source = ('<kernel arch="x86_64"><onboot>'
                         '<let name="a" type="u64" value="0"/>'
                         '<let name="b" type="u64" value="0"/>'
                         '<print value="a"/><print value="b"/><halt/>'
                         "</onboot></kernel>")
        kernel = compile_kernel_source(kernel_source).obj
        self.assertEqual(kernel.count(bytes.fromhex("48c7c000000000")), 2)


class RepStosZeroRaxReuseTests(unittest.TestCase):
    """N2.40: a zero store after the array zeroing reuses its zero RAX."""

    XOR = encoded(lambda a: a.zero_r32(RAX))
    STOS = b"\xf3\x48\xab"                      # REP STOSQ

    def array_then_zero(self) -> str:
        return native_program(
            '<array name="a" type="u64" length="3"/>'
            '<let name="b" type="u64" value="0"/>'
            '<print value="a[1]"/><print value="b"/>')

    def test_a_zero_store_after_array_zeroing_reuses_the_zero_rax(self):
        image = compile_source(self.array_then_zero())
        store = encoded(lambda a: a.mov_store(-32, RAX))
        self.assertIn(self.STOS + store, image.text)
        self.assertNotIn(self.STOS + self.XOR, image.text)

    def test_a_struct_zeroing_carries_the_zero_to_a_following_zero_store(self):
        source = ('<program><struct name="P"><field name="a" type="u64"/>'
                  '<field name="b" type="u64"/></struct>'
                  '<main><let name="p" type="P"/>'
                  '<let name="z" type="u64" value="0"/>'
                  '<set name="p.a" value="7"/>'
                  '<print value="p.a"/><print value="p.b"/><print value="z"/>'
                  '</main></program>')
        image = compile_source(source)
        self.assertIn(self.STOS, image.text)
        self.assertNotIn(self.STOS + self.XOR, image.text)

    def test_the_reused_zero_still_computes_the_right_value(self):
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n240-") as directory:
            observed = run_native(self.array_then_zero(), Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"0\n0\n", b""))

    def test_the_gate_off_kernel_keeps_each_zeroing(self):
        kernel_source = ('<kernel arch="x86_64"><onboot>'
                         '<array name="a" type="u64" length="3"/>'
                         '<let name="b" type="u64" value="0"/>'
                         '<print value="a[1]"/><print value="b"/><halt/>'
                         "</onboot></kernel>")
        kernel = compile_kernel_source(kernel_source).obj
        self.assertEqual(kernel.count(self.STOS), 1)
        self.assertEqual(kernel.count(bytes.fromhex("b800000000")), 1)
        self.assertEqual(kernel.count(bytes.fromhex("48c7c000000000")), 1)
        self.assertEqual(kernel.count(self.XOR), 0)


class ScratchSpillTests(unittest.TestCase):
    """N2.41: a nested commutative operand spills the left to a scratch register."""

    def program(self) -> str:
        return native_program(
            '<let name="x" type="u64" value="7"/>'
            '<let name="y" type="u64" value="5"/>'
            '<print value="(x + y) ^ (x &gt;&gt; 3)"/>')

    def test_a_nested_commutative_rhs_spills_the_left_to_a_scratch_register(self):
        image = compile_source(self.program())
        self.assertIn(encoded(lambda a: a.mov_rr(R8, RAX)), image.text)
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["xor"], RAX, R8)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(RCX, RAX)) + bytes.fromhex("58")
                         + encoded(lambda a: a.alu_rr(_ALU["xor"], RAX, RCX)), image.text)

    def test_the_spilled_value_still_computes_the_right_result(self):
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n241-") as directory:
            observed = run_native(self.program(), Path(directory))
        self.assertEqual((observed.returncode, observed.stderr), (0, b""))
        self.assertEqual(observed.stdout.splitlines(), [b"12"])

    def test_a_comparison_compares_the_scratch_against_the_right_operand(self):
        source = native_program(
            '<let name="x" type="u64" value="7"/>'
            '<let name="y" type="u64" value="5"/>'
            '<if test="(x + y) &lt; (x &gt;&gt; 3)"><print value="1"/></if>'
            '<print value="2"/>')
        with mock.patch("compiler.native_x86._prune_constant_branches",
                        side_effect=lambda nodes: nodes), \
                mock.patch("compiler.native_x86._test_truth", return_value=None):
            image = compile_source(source)
        # CMP scratch,RAX keeps left-minus-right: 12 < 0 is false.
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["cmp"], R8, RAX)), image.text)
        self.assertNotIn(encoded(lambda a: a.alu_rr(_ALU["cmp"], RAX, RCX)), image.text)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n241-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stderr), (0, b""))
        self.assertEqual(observed.stdout.splitlines(), [b"2"])

    def test_a_rhs_with_a_call_keeps_the_push_pop_spill(self):
        source = native_program(
            '<let name="x" type="u64" value="7"/>'
            '<let name="y" type="u64" value="5"/>'
            '<print value="(x + y) ^ f(x)"/>',
            functions=('<function name="f" params="x:u64" returns="u64">'
                       '<return value="x + 1"/></function>'))
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_rr(RCX, RAX)) + bytes.fromhex("58"), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R8, RAX)), image.text)

    def test_the_gate_off_kernel_keeps_the_push_pop_spill(self):
        kernel_source = ('<kernel arch="x86_64"><onboot>'
                         '<let name="x" type="u64" value="7"/>'
                         '<let name="y" type="u64" value="5"/>'
                         '<print value="(x + y) ^ (x &gt;&gt; 3)"/><halt/>'
                         "</onboot></kernel>")
        kernel = compile_kernel_source(kernel_source).obj
        self.assertIn(encoded(lambda a: a.mov_rr(RCX, RAX)) + bytes.fromhex("58"), kernel)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R8, RAX)), kernel)


class HelperSizeTrimTests(unittest.TestCase):
    """N2.43: the Linux runtime helpers drop a dead frame and redundant moves."""

    def program(self) -> str:
        return native_program(
            '<print value="0"/><print value="12345"/>')

    def test_write_fd_keeps_its_loop_state_in_the_syscall_registers(self):
        image = compile_source(self.program())
        # write_fd reorders into rdi/rsi/rdx once and loops there, so it no
        # longer copies through R8/R9 or pushes a frame. N2.44 swaps the two
        # argument pairs with XCHG, so it clobbers no other register at all.
        self.assertIn(encoded(lambda a: a.xchg_rr(RDI, RDX)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R8, RDI)), image.text)
        self.assertNotIn(encoded(lambda a: a.push(R8))
                         + encoded(lambda a: a.push(R9))
                         + encoded(lambda a: a.push(R10)), image.text)

    def test_out_bytes_adds_the_length_before_rep_movsb(self):
        image = compile_source(self.program())
        self.assertIn(encoded(lambda a: a.mov_rr(RCX, RSI)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(RCX, RDX)), image.text)

    def test_print_u64_counts_the_newline_without_an_add(self):
        image = compile_source(self.program())
        # RBP is one past the newline byte, so the span already includes it
        # and no ADD RSI, 1 is emitted. N2.44 reads RBP directly instead of
        # copying it into R8.
        self.assertIn(encoded(lambda a: a.mov_rr(RSI, RBP)), image.text)
        self.assertNotIn(encoded(lambda a: a.add_ri32(RSI, 1)), image.text)

    def test_the_trimmed_helpers_still_print_the_right_values(self):
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n243-") as directory:
            observed = run_native(self.program(), Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"0\n12345\n", b""))

    def test_stderr_and_a_buffered_flush_still_match(self):
        if not HOST:
            return
        source = native_program(
            '<print value="7" stream="stderr"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 20000">'
            '<print value="12345678901234567890"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="9"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n243-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual(observed.returncode, 0)
        self.assertEqual(observed.stderr, b"7\n")
        self.assertEqual(observed.stdout,
                         b"12345678901234567890\n" * 20000 + b"9\n")


class HelperRegisterTrimTests(unittest.TestCase):
    """N2.44: the Linux runtime helpers swap arguments without a temporary and
    keep their span pointers in RBP."""

    def program(self) -> str:
        return native_program(
            '<print value="0"/><print value="12345"/>')

    def test_write_fd_swaps_its_arguments_with_xchg(self):
        image = compile_source(self.program())
        # xchg rdi,rdx then xchg rsi,rdx turns (bytes,len,fd) into the
        # syscall order (fd,buf,count) without the R10 temporary, so the
        # failed-write check names rdi (which the syscall leaves alone).
        self.assertIn(encoded(lambda a: a.xchg_rr(RDI, RDX))
                      + encoded(lambda a: a.xchg_rr(RSI, RDX)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R10, RDX)), image.text)
        self.assertNotIn(encoded(lambda a: a.cmp_ri32(R10, 1)), image.text)
        # N2.68: the fd is compared 32-bit (83 /7 ib) — same question, 1 B less.
        self.assertIn(encoded(lambda a: a.cmp_r32_imm(RDI, 1)), image.text)

    def test_flush_stdout_no_longer_saves_r10(self):
        image = compile_source(self.program())
        # write_fd clobbers no register the caller keeps, so flush_stdout
        # drops its push/pop R10 pair around the call.
        self.assertNotIn(encoded(lambda a: a.push(R10)), image.text)
        self.assertNotIn(encoded(lambda a: a.pop(R10)), image.text)

    def test_print_u64_measures_the_span_from_rbp(self):
        image = compile_source(self.program())
        # The saved end pointer is RBP itself, not a copy in R8.
        self.assertNotIn(encoded(lambda a: a.mov_rr(R8, RBP)), image.text)
        self.assertIn(encoded(lambda a: a.mov_rr(RSI, RBP)), image.text)

    def test_the_trimmed_helpers_still_print_the_right_values(self):
        if not HOST:
            return
        source = native_program(
            '<print value="0"/><print value="9"/><print value="10"/>'
            '<print value="18446744073709551615"/>'
            '<print value="7" stream="stderr"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 20000">'
            '<print value="12345678901234567890"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="9"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n244-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual(observed.returncode, 0)
        self.assertEqual(observed.stderr, b"7\n")
        self.assertEqual(observed.stdout,
                         b"0\n9\n10\n18446744073709551615\n"
                         + b"12345678901234567890\n" * 20000 + b"9\n")

    def test_the_gate_off_kernel_keeps_the_old_helpers(self):
        # The kernel and Ring3 targets do not emit the Linux write helpers, so
        # the xchg pair never appears in their images.
        kernel_source = ('<kernel arch="x86_64"><onboot>'
                         '<print value="0"/><print value="12345"/><halt/>'
                         "</onboot></kernel>")
        kernel = compile_kernel_source(kernel_source).obj
        self.assertNotIn(encoded(lambda a: a.xchg_rr(RDI, RDX)), kernel)


class LiteralArrayBlobCopyTests(unittest.TestCase):
    """N2.49: a fully literal array is one data-blob copy, not per-element stores."""

    def program(self, values: str = "1, 2, 3, 4", mutate: bool = True) -> str:
        # A computed index keeps every element in its frame slot, and a write
        # keeps the array in the frame (N2.52: a read-only literal array is the
        # blob itself and is never copied).
        write = '<store name="a" index="k" value="a[k]"/>' if mutate else ''
        return native_program(
            f'<array name="a" type="u64" values="{values}"/>'
            f'<for name="k" from="0" to="3">{write}<print value="a[k]"/></for>')

    def test_a_literal_array_is_copied_from_one_blob(self):
        image = compile_source(self.program())
        # one REP MOVSB in the out_bytes helper, one for the array copy
        self.assertEqual(image.text.count(b"\xf3\xa4"), 2)
        self.assertNotIn(bytes.fromhex("48 c7 45"), image.text)      # no slot imm stores
        self.assertIn(b"\x01\x00\x00\x00\x00\x00\x00\x00", image.data)
        self.assertIn(b"\x04\x00\x00\x00\x00\x00\x00\x00", image.data)

    def test_a_read_only_literal_array_is_never_copied(self):
        image = compile_source(self.program(mutate=False))
        # only the out_bytes helper has REP MOVSB: no copy for the array
        self.assertEqual(image.text.count(b"\xf3\xa4"), 1)
        self.assertIn(b"\x01\x00\x00\x00\x00\x00\x00\x00", image.data)
        self.assertIn(b"\x04\x00\x00\x00\x00\x00\x00\x00", image.data)

    def test_an_all_zero_literal_array_keeps_the_zero_fill_and_no_blob(self):
        image = compile_source(self.program("0, 0, 0, 0"))
        self.assertIn(b"\xf3\x48\xab", image.text)                  # REP STOSQ
        self.assertEqual(image.text.count(b"\xf3\xa4"), 1)          # helper only
        self.assertEqual(image.data.count(b"\x00" * 32), 0)

    def test_the_copy_still_computes_the_right_values(self):
        if not HOST:
            return
        for mutate in (True, False):
            with self.subTest(mutate=mutate), \
                    tempfile.TemporaryDirectory(prefix="htmlk-n249-") as directory:
                observed = run_native(self.program(mutate=mutate), Path(directory))
            self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                             (0, b"1\n2\n3\n4\n", b""))

    def test_the_gate_off_kernel_keeps_the_per_element_stores(self):
        kernel_source = ('<kernel arch="x86_64"><onboot>'
                         '<array name="a" type="u64" values="1, 2, 3, 4"/>'
                         '<for name="k" from="0" to="3"><print value="a[k]"/></for>'
                         "<halt/></onboot></kernel>")
        kernel = compile_kernel_source(kernel_source).obj
        self.assertNotIn(b"\xf3\xa4", kernel)


class RedundantLoopCounterTests(unittest.TestCase):
    """N2.50: a statically bounded count-up loop drops its max= counter."""

    def program(self, body: str, pre: str = '<let name="i" value="0"/>',
                print_tail: bool = True) -> str:
        tail = '<print value="i"/>' if print_tail else ''
        return native_program(pre + body + tail)

    def proven(self, source: str, **kwargs) -> int:
        return len(generated(source, **kwargs)._proven_loop_counters)

    def test_a_constant_count_up_loop_is_proven(self):
        source = self.program(
            '<while test="i &lt; 4" max="10"><print value="i"/>'
            '<set name="i" value="i + 1"/></while>', print_tail=False)
        self.assertEqual(self.proven(source), 1)
        # A loop whose counter cannot fire emits no max value at all: two
        # max= values at or above the static bound give the same bytes.
        other = self.program(
            '<while test="i &lt; 4" max="100"><print value="i"/>'
            '<set name="i" value="i + 1"/></while>', print_tail=False)
        self.assertEqual(compile_source(source).text, compile_source(other).text)

    def test_a_nonzero_start_fits_its_remaining_iterations(self):
        source = self.program(
            '<while test="i &lt; 10" max="8"><print value="i"/>'
            '<set name="i" value="i + 1"/></while>',
            pre='<let name="i" value="2"/>')
        self.assertEqual(self.proven(source), 1)

    def test_a_max_smaller_than_the_bound_still_caps_the_loop(self):
        source = self.program(
            '<while test="i &lt; 10" max="7"><print value="i"/>'
            '<set name="i" value="i + 1"/></while>', print_tail=False)
        self.assertEqual(self.proven(source), 0)
        if HOST:
            with tempfile.TemporaryDirectory(prefix="htmlk-n250-") as directory:
                observed = run_native(source, Path(directory))
            self.assertEqual(observed.stdout, b"0\n1\n2\n3\n4\n5\n6\n")

    def test_a_bound_written_in_the_body_is_not_proven(self):
        # A tail that grows by two per iteration outruns the max= bound.
        source = self.program(
            '<let name="tail" value="1"/>'
            '<while test="i &lt; tail" max="8"><set name="i" value="i + 1"/>'
            '<if test="i &lt; 3"><set name="tail" value="tail + 2"/></if></while>')
        self.assertEqual(self.proven(source), 0)

    def test_an_append_only_tail_bound_is_proven(self):
        # graph-bfs shape: tail starts at 1 and grows by one per iteration
        # inside a runtime-checked array store, so the loop-head range of the
        # bound is at most 8 and ``i < tail`` stops within the max= counter.
        source = self.program(
            '<array name="q" type="u64" length="8"/>'
            '<let name="tail" value="1"/>'
            '<while test="i &lt; tail" max="8"><set name="i" value="i + 1"/>'
            '<store name="q" index="tail" value="i"/>'
            '<set name="tail" value="tail + 1"/></while>')
        self.assertEqual(self.proven(source), 1)
        # The same loop with a max= below the derived cap keeps its counter.
        tight = source.replace('max="8"', 'max="7"')
        self.assertEqual(self.proven(tight), 0)

    def test_a_binary_search_that_halves_the_gap_is_proven(self):
        # sort-search shape: mid = lo + (hi - lo) / 2, lo = mid + 1, hi = mid.
        source = self.program(
            '<let name="lo" value="0"/><let name="hi" value="8"/>'
            '<while test="lo &lt; hi" max="6">'
            '<let name="mid" value="lo + (hi - lo) / 2"/>'
            '<if test="mid &lt; 3"><set name="lo" value="mid + 1"/>'
            '<else><set name="hi" value="mid"/></else></if></while>'
            '<print value="lo"/>', print_tail=False)
        self.assertEqual(self.proven(source), 1)
        # Without the + 1 the search can stall on a one-wide gap.
        stalled = self.program(
            '<let name="lo" value="0"/><let name="hi" value="8"/>'
            '<while test="lo &lt; hi" max="6">'
            '<let name="mid" value="lo + (hi - lo) / 2"/>'
            '<if test="mid &lt; 3"><set name="lo" value="mid"/>'
            '<else><set name="hi" value="mid"/></else></if></while>'
            '<print value="lo"/>', print_tail=False)
        self.assertEqual(self.proven(stalled), 0)

    def test_an_array_content_bound_from_incremented_stores_is_proven(self):
        # rle-roundtrip shape: counts[] is only reset to 1 or incremented by
        # one per iteration, so its hull is bounded by the loop's iteration
        # cap and a later ``j < counts[r]`` loop is proven.
        source = self.program(
            '<array name="counts" type="u64" length="32"/>'
            '<while test="i &lt; 4" max="32">'
            '<if test="counts[0] == 0"><store name="counts" index="0" value="1"/>'
            '<else><store name="counts" index="0" value="counts[0] + 1"/></else></if>'
            '<set name="i" value="i + 1"/></while>'
            '<let name="j" value="0"/>'
            '<while test="j &lt; counts[0]" max="32">'
            '<set name="j" value="j + 1"/></while><print value="j"/>',
            print_tail=False)
        self.assertEqual(self.proven(source), 2)

    def test_a_pure_test_may_match_the_max_bound_exactly(self):
        # ``i < 8`` with max=8: the test is pure, so evaluating it one extra
        # time cannot fault or be observed.
        exact = self.program(
            '<while test="i &lt; 8" max="8"><set name="i" value="i + 1"/></while>'
            '<print value="i"/>', print_tail=False)
        self.assertEqual(self.proven(exact), 1)
        impure = self.program(
            '<array name="a" type="u64" length="4"/>'
            '<while test="i &lt; 8 and a[0] == 0" max="8">'
            '<set name="i" value="i + 1"/></while><print value="i"/>',
            print_tail=False)
        self.assertEqual(self.proven(impure), 0)

    def test_test_purity_accepts_comparisons_and_rejects_loads(self):
        def first_compare(source: str):
            ir = lower(source, target="linux")
            found = []

            def walk(node, seen=None):
                seen = set() if seen is None else seen
                if id(node) in seen:
                    return
                seen.add(id(node))
                if isinstance(node, CompareIR):
                    found.append(node)
                if isinstance(node, (list, tuple)):
                    for child in node:
                        walk(child, seen)
                elif hasattr(node, "__dict__"):
                    for child in vars(node).values():
                        walk(child, seen)

            walk(ir)
            self.assertTrue(found)
            return found[0]

        pure = first_compare(self.program(
            '<let name="x" value="3"/><let name="y" value="7"/>'
            '<if test="x &lt; y"><print value="x"/></if>', print_tail=False))
        impure = first_compare(self.program(
            '<array name="a" type="u64" length="4"/>'
            '<if test="a[0] &lt; 3"><print value="1"/></if>', print_tail=False))
        self.assertTrue(native_x86._test_is_pure(pure))
        self.assertFalse(native_x86._test_is_pure(impure))

    def test_an_irregular_increment_is_not_proven(self):
        cases = (
            '<while test="i &lt; 10" max="20"><if test="i &lt; 5">'
            '<set name="i" value="i + 1"/></if></while>',
            '<while test="i &lt; 10" max="20"><if test="i == 2"><continue/></if>'
            '<set name="i" value="i + 1"/></while>',
            '<while test="i &lt; 10" max="20"><set name="i" value="i - 1"/></while>',
        )
        for loop in cases:
            with self.subTest(loop=loop):
                self.assertEqual(self.proven(self.program(loop)), 0)

    def test_a_constant_step_above_one_is_proven(self):
        source = self.program(
            '<while test="i &lt; 10" max="20"><set name="i" value="i + 2"/></while>')
        self.assertEqual(self.proven(source), 1)

    def test_a_less_or_equal_test_is_proven(self):
        source = self.program(
            '<while test="i &lt;= 3" max="20"><set name="i" value="i + 1"/></while>')
        self.assertEqual(self.proven(source), 1)

    def test_a_countdown_loop_bounded_by_its_entry_range_is_proven(self):
        source = self.program(
            '<while test="i &gt; 0" max="20"><set name="i" value="i - 1"/></while>',
            pre='<let name="i" value="5"/>')
        self.assertEqual(self.proven(source), 1)
        too_small = self.program(
            '<while test="i &gt; 0" max="3"><set name="i" value="i - 1"/></while>',
            pre='<let name="i" value="5"/>')
        self.assertEqual(self.proven(too_small), 0)

    def test_a_halving_countdown_is_proven(self):
        # min-heap shape: ``i = parent`` where ``parent = (i - 1) / 2``.
        source = self.program(
            '<while test="i &gt; 0" max="4"><let name="parent" value="(i - 1) / 2"/>'
            '<set name="i" value="parent"/></while>',
            pre='<let name="i" value="7"/>')
        self.assertEqual(self.proven(source), 1)

    def test_a_bound_written_in_the_body_or_loaded_from_an_array_is_not_proven(self):
        cases = (
            '<let name="n" value="4"/><while test="i &lt; n" max="20">'
            '<set name="i" value="i + 1"/><set name="n" value="n - 1"/></while>',
            '<array name="a" type="u64" values="3, 4"/><while test="i &lt; a[0]" max="20">'
            '<set name="i" value="i + 1"/><store name="a" index="0" value="i"/></while>',
        )
        for loop in cases:
            with self.subTest(loop=loop):
                self.assertEqual(self.proven(self.program(loop)), 0)

    def test_a_countdown_loop_computes_the_right_output(self):
        if not HOST:
            return
        source = self.program(
            '<while test="i &gt; 0" max="10"><print value="i"/>'
            '<set name="i" value="i - 1"/></while>',
            pre='<let name="i" value="3"/>', print_tail=False)
        with tempfile.TemporaryDirectory(prefix="htmlk-n250-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"3\n2\n1\n", b""))

    def test_a_signed_counter_is_not_proven(self):
        source = self.program(
            '<while test="i &lt; 4" max="10"><set name="i" value="i + 1"/></while>',
            pre='<let name="i" type="i64" value="0"/>')
        self.assertEqual(self.proven(source), 0)

    def test_a_nested_loop_break_does_not_block_the_outer_proof(self):
        source = self.program(
            '<while test="i &lt; 3" max="10"><let name="j" value="2"/>'
            '<while test="j &gt; 0" max="4"><set name="j" value="j - 1"/>'
            '<break/></while><set name="i" value="i + 1"/></while>')
        # Both loops are bounded: the outer by ``i < 3`` and the inner by the
        # entry range of ``j``.
        self.assertEqual(self.proven(source), 2)

    def test_the_proven_loop_computes_the_right_output(self):
        if not HOST:
            return
        source = self.program(
            '<while test="i &lt; 4" max="10"><print value="i"/>'
            '<set name="i" value="i + 1"/></while>', print_tail=False)
        with tempfile.TemporaryDirectory(prefix="htmlk-n250-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"0\n1\n2\n3\n", b""))

    def test_the_gate_off_kernel_keeps_the_max_counter(self):
        source = ('<kernel arch="x86_64"><onboot>'
                  '<let name="i" value="0"/>'
                  '<while test="i &lt; 4" max="10"><print value="i"/>'
                  '<set name="i" value="i + 1"/></while>'
                  "<halt/></onboot></kernel>")
        self.assertEqual(self.proven(source, kernel=True), 0)


class CodegenMicroTrimTests(unittest.TestCase):
    """N2.53: four small Linux-only codegen trims.

    A homed index plus a literal folds into the load's frame displacement, a
    u64 -> u32 narrowing the range proof keeps inside 32 bits is a free leaf,
    a zero literal goes straight into a select arm register, and a zero-init
    store before a select that overwrites its binding is dead.
    """

    def fib_program(self) -> str:
        return native_program(
            '<array name="a" type="u64" length="5"/>'
            '<store name="a" index="0" value="1"/>'
            '<store name="a" index="1" value="1"/>'
            '<let name="i" type="u64" value="2"/>'
            '<while test="i &lt; 5" max="5">'
            '<store name="a" index="i" value="a[i - 1] + a[i - 2]"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[4]"/>')

    def test_a_homed_index_plus_literal_still_loads_the_right_value(self):
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n253-") as directory:
            observed = run_native(self.fib_program(), Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"5\n", b""))

    def test_a_zero_literal_select_arm_still_selects_the_right_value(self):
        source = native_program(
            '<let name="x" type="u64" value="7"/>'
            '<let name="y" type="u64" value="0"/>'
            '<if test="x &gt; 3"><set name="y" value="0"/>'
            '<else><set name="y" value="x"/></else></if>'
            '<print value="y"/>'
            '<if test="x &gt; 30"><set name="y" value="x"/>'
            '<else><set name="y" value="0"/></else></if>'
            '<print value="y"/>')
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n253-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"0\n0\n", b""))

    def test_select_overwritten_binding_names_the_shared_binding(self):
        source = native_program(
            '<let name="col" type="u64" value="0"/>'
            '<let name="width" type="u64" value="31"/>'
            '<let name="left" type="u64" value="0"/>'
            '<if test="col == 0"><set name="left" value="width - 1"/>'
            '<else><set name="left" value="col - 1"/></else></if>'
            '<print value="left"/>')
        ir = lower(source, target="linux")
        ifs = []

        def walk(node, seen=None):
            seen = set() if seen is None else seen
            if id(node) in seen:
                return
            seen.add(id(node))
            if isinstance(node, IfIR):
                ifs.append(node)
            if isinstance(node, (list, tuple)):
                for child in node:
                    walk(child, seen)
            elif hasattr(node, "__dict__"):
                for child in vars(node).values():
                    walk(child, seen)

        walk(ir)
        self.assertEqual(len(ifs), 1)
        overwritten = native_x86._select_overwritten_binding(ifs[0])
        self.assertIsNotNone(overwritten)
        key, reads = overwritten
        self.assertEqual(key, ifs[0].body[0].binding.id)
        self.assertTrue(reads)

    def test_a_proven_noop_u32_narrowing_is_a_leaf(self):
        source = (ROOT / "examples" / "algorithms" / "rule30.html").read_text(
            encoding="utf-8")
        ir = lower(source, target="linux")
        gen = _CodeGen(ir)
        gen.run()
        conversions = []

        def walk(node, seen=None):
            seen = set() if seen is None else seen
            if id(node) in seen:
                return
            seen.add(id(node))
            if isinstance(node, ConvertIR):
                conversions.append(node)
            if isinstance(node, (list, tuple)):
                for child in node:
                    walk(child, seen)
            elif hasattr(node, "__dict__"):
                for child in vars(node).values():
                    walk(child, seen)

        walk(ir)
        proven = [c for c in conversions if id(c) in gen._exact_u32]
        unproven = [c for c in conversions if id(c) not in gen._exact_u32]
        self.assertTrue(proven)
        self.assertTrue(unproven)
        for conversion in proven:
            self.assertTrue(gen._narrowing_u32_noop(conversion))
        for conversion in unproven:
            self.assertFalse(gen._narrowing_u32_noop(conversion))


if __name__ == "__main__":
    unittest.main()


class CodegenMicroTrimN255Tests(unittest.TestCase):
    """N2.55: four small Linux-only codegen trims (probe B).

    The print helper multiplies by a .data word through a RIP-relative memory
    operand, a single-bit mask (or an unsigned power-of-two remainder)
    compared against its mask is one TEST, an ``if`` whose body is a bare
    break branches true straight to the loop edge, and a slot-homed array
    index plus a literal folds into the load's frame displacement.
    """

    def test_print_helper_reads_the_decimal_reciprocal_from_data(self):
        image = compile_source(native_program(
            '<let name="x" type="u64" value="5"/><print value="x"/>'))
        self.assertIn(bytes.fromhex("48 f7 25"), image.text)   # MUL [RIP+disp32]
        self.assertIn(U64_DIV10_MAGIC.to_bytes(8, "little"), image.data)
        self.assertNotIn(bytes.fromhex("48 b9 cd cc cc cc cc cc cc cc"), image.text)
        self.assertNotIn(bytes.fromhex("48 f7 f1"), image.text)

    def test_the_print_helper_still_prints_with_the_data_reciprocal(self):
        if not HOST:
            return
        source = native_program(
            '<print value="0"/><print value="9"/><print value="10"/>'
            '<print value="18446744073709551615"/>'
            '<print value="7" stream="stderr"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n254-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"0\n9\n10\n18446744073709551615\n", b"7\n"))

    def test_a_single_bit_mask_equality_is_one_test(self):
        source = native_program(
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 6" max="8">'
            '<if test="(i &amp; 1) == 1"><print value="i"/></if>'
            '<set name="i" value="i + 1"/></while>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.test_imm(R12, 1)), image.text)
        self.assertNotIn(bytes.fromhex("48 83 e0 01"), image.text)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n254-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"1\n3\n5\n", b""))

    def test_a_power_of_two_remainder_comparison_is_one_test(self):
        source = native_program(
            '<let name="n" type="u64" value="0"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="16">'
            '<if test="(i % 2) == 1"><set name="n" value="n + 1"/></if>'
            '<if test="(i % 4) == 0"><set name="n" value="n + 10"/></if>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="n"/>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.test_imm(R12, 3)), image.text)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n254-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"24\n", b""))

    def test_an_if_break_branches_straight_to_the_loop_edge(self):
        source = native_program(
            '<let name="i" type="u64" value="0"/>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="i &lt; 10" max="16">'
            '<if test="i == 4"><break/></if>'
            '<set name="s" value="s + i"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="s"/>')
        gen = generated(source)
        # The guard is one conditional branch straight to the loop end, not a
        # branch over a JMP. N2.58 also rotates this provably-entered count-up
        # loop, so its back edge is the bottom Jcc and no unconditional jump
        # remains at all.
        entry = [item for item in gen.asm.branches if item[0] < gen.entry_size]
        self.assertEqual(sum(1 for _, kind in entry if kind == "jmp"), 0)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n254-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"6\n", b""))

    def test_a_slot_index_plus_literal_folds_into_the_displacement(self):
        source = (ROOT / "examples" / "algorithms" / "sort-search.html").read_text(
            encoding="utf-8")
        image = compile_source(source)
        self.assertNotIn(bytes.fromhex("48 ff c8"), image.text)  # no DEC RAX
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n254-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual(observed.returncode, 0)
        self.assertTrue(observed.stdout)


class CodegenTrimN256Tests(unittest.TestCase):
    """N2.56 probe A: helper and loop-shape trims (Linux only).

    write_fd tests its remaining count at the bottom where SUB sets ZF, an
    indexed <for> with a positive literal count tests its counter at the
    bottom, a compile-time constant select arm goes straight into its parked
    register, and the failed-write marker is one immediate store.
    """

    def test_write_fd_tests_its_count_at_the_bottom(self):
        image = compile_source(native_program('<print value="1"/>'))
        xchg = (encoded(lambda a: a.xchg_rr(RDI, RDX))
                + encoded(lambda a: a.xchg_rr(RSI, RDX)))
        self.assertIn(xchg + encoded(lambda a: a.mov_ri(RAX, 1, bits=32))
                      + b"\x0f\x05", image.text)
        self.assertNotIn(xchg + encoded(lambda a: a.alu_rr(_ALU["test"], RDX, RDX)),
                         image.text)
        # The failed-write marker is PUSH 1; POP qword [RIP+disp32] (N2.65).
        # N2.68: the error word is set with a one-byte store (C6 /0 ib).
        self.assertIn(b"\xc6\x05", image.text)
        self.assertNotIn(b"\x48\xc7\x05", image.text)

    def test_an_indexed_for_loop_tests_its_counter_at_the_bottom(self):
        source = native_program(
            '<let name="s" type="u64" value="0"/>'
            '<for name="i" from="0" to="3"><set name="s" value="s + i"/></for>'
            '<print value="s"/>')
        gen = generated(source)
        entry = [item for item in gen.asm.branches if item[0] < gen.entry_size]
        self.assertEqual([kind for _, kind in entry], ["jcc"])
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n256-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"6\n", b""))

    def test_a_constant_select_arm_goes_straight_to_its_parked_register(self):
        source = native_program(
            '<let name="x" type="u64" value="0"/>'
            '<while test="x &lt; 2" max="4">'
            '<let name="y" type="u64" value="0"/>'
            '<if test="x == 0"><set name="y" value="30"/>'
            '<else><set name="y" value="x - 1"/></else></if>'
            '<print value="y"/><set name="x" value="x + 1"/></while>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_ri(RDX, 30)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_rr(RDX, RAX)), image.text)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n256-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"30\n0\n", b""))

    def test_zero_length_stderr_bytes_are_skipped(self):
        source = native_program(
            '<let name="b" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<print value="b" length="n" stream="stderr" newline="false"/>'
            '<print value="1"/>')
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n256-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"1\n", b""))


class RangeChainAndHelperTrimN257Tests(unittest.TestCase):
    """N2.57: consecutive literal equality chains, a 32-bit buffered count load,
    one LEA for the out_bytes capacity check, and loop-if constant folding.

    A chain ``x == a or ... x == b`` over consecutive literals (or its AND-NE
    form) is one unsigned range test; the buffered count is loaded as 32 bits
    where it is at most 0x10000; the capacity check adds count and length with
    one LEA and a 6-byte CMP RAX, imm32; a loop-if test folds constants from
    the loop's known values and an unread scalar let is not stored.
    """

    @staticmethod
    def _chain_program(condition: str) -> str:
        function = ('<function name="f" params="x:u64" returns="u64">'
                    f'<if test="{condition}"><return value="1"/></if>'
                    '<return value="0"/></function>')
        return f'<program>{function}<main><print value="f(2)"/></main></program>'

    def test_a_consecutive_equality_chain_is_one_unsigned_range_check(self):
        gen = generated(self._chain_program(
            "x == 1 or x == 2 or x == 3 or x == 4"))
        region, branches = function_region(gen, "f")
        self.assertEqual([kind for _, kind in branches], ["jcc", "jmp"])
        self.assertIn(encoded(lambda a: a.lea_disp(RAX, RDI, -1))
                      + encoded(lambda a: a.cmp_ri32(RAX, 3)), region)

    def test_a_consecutive_inequality_chain_is_one_unsigned_range_check(self):
        gen = generated(self._chain_program(
            "x != 1 and x != 2 and x != 3"))
        region, branches = function_region(gen, "f")
        self.assertEqual([kind for _, kind in branches], ["jcc", "jmp"])
        self.assertIn(encoded(lambda a: a.lea_disp(RAX, RDI, -1))
                      + encoded(lambda a: a.cmp_ri32(RAX, 2)), region)

    def test_a_non_consecutive_chain_keeps_the_compare_per_operand(self):
        gen = generated(self._chain_program(
            "x == 1 or x == 2 or x == 4"))
        _, branches = function_region(gen, "f")
        self.assertGreater(sum(1 for _, kind in branches if kind == "jcc"), 1)

    def test_the_range_chain_matches_at_its_boundaries(self):
        if not HOST:
            return
        function = ('<function name="f" params="x:u64" returns="u64">'
                    '<if test="x == 1 or x == 2 or x == 3 or x == 4">'
                    '<return value="1"/></if><return value="0"/></function>')
        source = (f'<program>{function}<main>'
                  '<print value="f(0)"/><print value="f(1)"/><print value="f(4)"/>'
                  '<print value="f(5)"/><print value="f(18446744073709551615)"/>'
                  '</main></program>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n257-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"0\n1\n1\n0\n0\n", b""))

    def test_flush_stdout_loads_its_count_as_32_bits(self):
        gen = generated(native_program('<print value="1"/>'))
        code = bytes(gen.asm.code)
        start = gen.asm._labels[gen._helper_labels["flush_stdout"]]
        self.assertEqual(code[start:start + 6],
                         encoded(lambda a: a.mov_load_rip_bss32(RSI, 0)))
        self.assertNotIn(encoded(lambda a: a.mov_load_rip_bss(RSI, 0)),
                         code[start:start + 6])

    def test_out_bytes_adds_count_and_length_in_one_lea(self):
        gen = generated(native_program('<print value="1"/>'))
        code = bytes(gen.asm.code)
        start = gen.asm._labels[gen._helper_labels["out_bytes"]]
        region = code[start:start + 40]
        capacity = native_x86.IO_BUFFER_BYTES
        self.assertIn(encoded(lambda a: a.lea_scaled(RAX, R8, RSI, 1))
                      + encoded(lambda a: a.cmp_rax_imm32(capacity)), region)
        self.assertNotIn(encoded(lambda a: a.mov_ri(RAX, capacity, bits=32)), region)

    def test_a_loop_if_condition_folds_a_known_constant_subtree(self):
        source = native_program(
            '<let name="width" type="u64" value="31"/>'
            '<let name="col" type="u64" value="0"/>'
            '<while test="col &lt; 40" max="64">'
            '<if test="col == width - 1"><print value="7"/></if>'
            '<set name="col" value="col + 1"/></while>')
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.cmp_ri32(R12, 30)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_ri(R13, 31)), image.text)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n257-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"7\n", b""))

    def test_an_unread_scalar_let_is_not_stored(self):
        source = native_program(
            '<let name="k" type="u64" value="305419896"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 3" max="4"><print value="i"/>'
            '<set name="i" value="i + 1"/></while>')
        image = compile_source(source)
        self.assertNotIn((305419896).to_bytes(4, "little"), image.text)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n257-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"0\n1\n2\n", b""))


class LoopTestFoldAndRotateN258Tests(unittest.TestCase):
    """N2.58: bare loop-invariant constants fold into test compares, a
    provably-entered count-up <while> tests its bound at the bottom, and
    out_bytes adds the buffered count to the buffer address in one LEA.

    The constant-bound program sums 0..36; the if-bound program sums p over
    0..2 with p <= 5; the rotated loop sums 0..3; the zero-trip loop assigns
    nothing; the continue loop skips i == 2 so only i == 0 and 1 add.
    """

    @staticmethod
    def _bound_program() -> str:
        return native_program(
            '<let name="limit" type="u64" value="37"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="i &lt; limit" max="64">'
            '<set name="s" value="s + i"/><set name="i" value="i + 1"/></while>'
            '<print value="s"/>')

    def test_a_while_bound_constant_folds_to_an_immediate(self):
        image = compile_source(self._bound_program())
        self.assertIn(encoded(lambda a: a.cmp_ri32(R12, 37)), image.text)
        # The folded bound leaves no 4-byte immediate store in the code.
        self.assertNotIn((37).to_bytes(4, "little"), image.text)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n258-") as directory:
            observed = run_native(self._bound_program(), Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"666\n", b""))

    def test_an_if_test_inside_a_loop_folds_a_bare_constant_bound(self):
        source = native_program(
            '<let name="limit" type="u64" value="5"/>'
            '<let name="n" type="u64" value="0"/>'
            '<for name="p" from="0" to="3">'
            '<if test="p &lt;= limit"><set name="n" value="n + p"/></if></for>'
            '<print value="n"/>')
        with mock.patch("compiler.native_x86._test_truth", return_value=None):
            image = compile_source(source)
        self.assertIn(encoded(lambda a: a.cmp_ri32(RBX, 5)), image.text)
        self.assertNotIn((5).to_bytes(4, "little"), image.text)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n258-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"6\n", b""))

    def test_a_provably_entered_count_up_while_tests_at_the_bottom(self):
        gen = generated(self._bound_program())
        entry = [item for item in gen.asm.branches if item[0] < gen.entry_size]
        # Rotated: the single conditional branch is the bottom back edge and
        # no unconditional jump remains in the entry body.
        self.assertEqual([kind for _, kind in entry if kind == "jmp"], [])
        self.assertEqual([kind for _, kind in entry if kind == "jcc"], ["jcc"])

    def test_a_while_that_may_run_zero_times_keeps_the_head_test(self):
        source = native_program(
            '<let name="i" type="u64" value="4"/>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="i &lt; 4" max="4"><set name="s" value="i"/>'
            '<set name="i" value="i + 1"/></while><print value="s"/>')
        gen = generated(source)
        entry = [item for item in gen.asm.branches if item[0] < gen.entry_size]
        self.assertEqual(sum(1 for _, kind in entry if kind == "jmp"), 1)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n258-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"0\n", b""))

    def test_a_while_with_continue_is_not_rotated(self):
        source = native_program(
            '<let name="i" type="u64" value="0"/>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="i &lt; 4" max="8">'
            '<if test="i == 2"><continue/></if>'
            '<set name="s" value="s + i"/><set name="i" value="i + 1"/></while>'
            '<print value="s"/>')
        gen = generated(source)
        entry = [item for item in gen.asm.branches if item[0] < gen.entry_size]
        self.assertEqual(sum(1 for _, kind in entry if kind == "jmp"), 1)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n258-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"1\n", b""))

    def test_out_bytes_forms_the_buffer_address_with_one_lea(self):
        gen = generated(native_program('<print value="1"/>'))
        code = bytes(gen.asm.code)
        start = gen.asm._labels[gen._helper_labels["out_bytes"]]
        region = code[start:start + 110]
        # LEA RDI, [R8 + disp32] replaces MOV EDI, addr plus ADD RDI, R8.
        self.assertIn(b"\x49\x8D\xB8", region)
        self.assertNotIn(encoded(lambda a: a.alu_rr(_ALU["add"], RDI, R8)), region)

    def test_the_gate_off_kernel_keeps_its_unrotated_while(self):
        source = ('<kernel arch="x86_64"><onboot>'
                  '<let name="i" value="0"/><let name="s" value="0"/>'
                  '<while test="i &lt; 4" max="4"><set name="s" value="s + i"/>'
                  '<set name="i" value="i + 1"/></while>'
                  '<print value="s"/><halt/></onboot></kernel>')
        gen = _CodeGen(lower(source, target="kernel"), kernel=True)
        gen.run()
        self.assertEqual(gen._proven_loop_counters, frozenset())
        self.assertEqual(gen._entered_loop_counters, frozenset())


class BytesStreamAndTinyLoopUnrollN259Tests(unittest.TestCase):
    """N2.59: bytes loads/stores with a register index name
    ``[rbp + index + disp]`` in one instruction, a tiny provably-entered
    counted ``<while>`` inside a positive ``<repeat>`` is classified, rotated
    and unrolled, and ``x = x + <expression>`` updates the home in place.

    The 64-byte program fills ``buf[i] = i`` and sums it four times with a
    reset ``k`` inside each repeat (8,064); the non-divisible program sums
    0..36 (666); the reset-every-iteration repeat sums 0..7 four times (112);
    the counter declared outside the repeat runs only on the first iteration
    (0+1+2+3 = 6).
    """

    def _stream(self) -> str:
        return native_program(
            '<print value="mix(0)"/>',
            '<function name="mix" params="x:u64" returns="u64">'
            '<let name="buf" type="bytes" length="64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 64" max="64">'
            '<store name="buf" index="i" value="i + x"/>'
            '<set name="i" value="i + 1"/></while>'
            '<let name="s" type="u64" value="0"/>'
            '<repeat times="4"><let name="k" type="u64" value="0"/>'
            '<while test="k &lt; 64" max="64">'
            '<set name="s" value="s + buf[k]"/>'
            '<set name="k" value="k + 1"/></while></repeat>'
            '<return value="s"/></function>')

    def test_scaled_frame_byte_load_and_store_encodings(self):
        self.assertEqual(encoded(lambda a: a.movzx_load_indexed_disp(RAX, R8, 1, -132)),
                         bytes.fromhex("42 0f b6 84 05 7c ff ff ff"))
        self.assertEqual(encoded(lambda a: a.movzx_load_indexed_disp(RAX, R8, 1, -64)),
                         bytes.fromhex("42 0f b6 44 05 c0"))
        # RAX as both destination and index needs no REX prefix.
        self.assertEqual(encoded(lambda a: a.movzx_load_indexed_disp(RAX, RAX, 1, -132)),
                         bytes.fromhex("0f b6 84 05 7c ff ff ff"))
        # R12 is a normal SIB index through REX.X.
        self.assertEqual(encoded(lambda a: a.movzx_load_indexed_disp(RAX, R12, 1, -132)),
                         bytes.fromhex("42 0f b6 84 25 7c ff ff ff"))
        self.assertEqual(encoded(lambda a: a.mov_byte_store_indexed_disp(R8, 1, -132, RAX)),
                         bytes.fromhex("42 88 84 05 7c ff ff ff"))
        self.assertEqual(encoded(lambda a: a.mov_byte_store_indexed_disp(R8, 1, -64, RAX)),
                         bytes.fromhex("42 88 44 05 c0"))

    def test_stream_loop_rotates_unrolls_and_updates_the_home_in_place(self):
        source = (ROOT / "benchmarks" / "compute" / "stream.html").read_text(encoding="utf-8")
        gen = generated(source)
        region, branches = function_region(gen, "mix")
        self.assertEqual([kind for _, kind in branches if kind == "jcc"],
                         ["jcc", "jcc", "jcc"])
        self.assertEqual([kind for _, kind in branches if kind == "jmp"], [])
        # N2.60 supersedes the scalar unroll of the 1024-byte sum loop with
        # the SSE2 16-byte reduction; no scalar tiny loop remains to unroll.
        self.assertEqual(gen._unrolled_loops, {})
        self.assertEqual([(plan.source, plan.start, plan.count)
                          for plan in gen._simd_byte_sums.values()],
                         [("while", 0, 1024)])
        # Add RAX directly into the accumulator home R8 (no MOV R8, RAX).
        self.assertIn(encoded(lambda a: a.alu_rr(_ALU["add"], R8, RAX)), region)
        self.assertNotIn(encoded(lambda a: a.mov_rr(R8, RAX)), region[:40])
        # The sum loop is the baseline SSE2 reduction (PSADBW against zero,
        # PADDQ accumulation, horizontal MOVQ/PSRLDQ) over 16-byte blocks.
        self.assertIn(b"\x66\x0f\xef\xc0", region)          # PXOR XMM0, XMM0
        self.assertIn(b"\xf3\x42\x0f\x6f\x94\x15", region)  # MOVDQU XMM2, [RBP+R10+d]
        self.assertIn(b"\x66\x0f\xf6\xd0", region)          # PSADBW XMM2, XMM0
        self.assertIn(b"\x66\x0f\xd4\xca", region)          # PADDQ XMM1, XMM2
        self.assertIn(b"\x66\x0f\x73\xd9\x08", region)      # PSRLDQ XMM1, 8
        # Fill-loop byte stores are still named through one SIB memory operand.
        self.assertIn(b"\x88\x84", region)

    def test_tiny_counted_while_in_repeat_rotates_and_unrolls(self):
        gen = generated(self._stream())
        _, branches = function_region(gen, "mix")
        self.assertEqual([kind for _, kind in branches if kind == "jmp"], [])
        self.assertEqual([kind for _, kind in branches if kind == "jcc"],
                         ["jcc", "jcc", "jcc"])
        # N2.60: the fill loop still unrolls 4x; the 64-byte sum loop is the
        # SSE2 reduction instead of a second unrolled scalar loop.
        self.assertEqual(sorted(gen._unrolled_loops.values()), [4])
        self.assertEqual([(plan.source, plan.start, plan.count)
                          for plan in gen._simd_byte_sums.values()],
                         [("while", 0, 64)])
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n259-") as directory:
            observed = run_native(self._stream(), Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"8064\n", b""))

    def test_a_repeat_with_a_reset_counter_gets_the_factor_two_unroll(self):
        source = native_program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="8">'
            '<store name="buf" index="i" value="i"/>'
            '<set name="i" value="i + 1"/></while>'
            '<let name="s" type="u64" value="0"/>'
            '<repeat times="4"><let name="k" type="u64" value="0"/>'
            '<while test="k &lt; 8" max="8">'
            '<set name="s" value="s + buf[k]"/>'
            '<set name="k" value="k + 1"/></while></repeat>'
            '<print value="s"/>')
        gen = generated(source)
        self.assertEqual(sorted(gen._unrolled_loops.values()), [2, 2])
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n259-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"112\n", b""))

    def test_a_repeat_does_not_assume_the_counter_restarts(self):
        source = native_program(
            '<let name="k" type="u64" value="0"/>'
            '<let name="s" type="u64" value="0"/>'
            '<repeat times="3"><while test="k &lt; 4" max="8">'
            '<set name="s" value="s + k"/><set name="k" value="k + 1"/></while></repeat>'
            '<print value="s"/>')
        gen = generated(source)
        self.assertEqual(gen._entered_loop_counters, frozenset())
        self.assertEqual(gen._unrolled_loops, {})
        entry = [item for item in gen.asm.branches if item[0] < gen.entry_size]
        self.assertEqual(sum(1 for _, kind in entry if kind == "jmp"), 1)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n259-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"6\n", b""))

    def test_a_non_divisible_trip_count_is_not_unrolled(self):
        source = native_program(
            '<let name="i" type="u64" value="0"/>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="i &lt; 37" max="37">'
            '<set name="s" value="s + i"/><set name="i" value="i + 1"/></while>'
            '<print value="s"/>')
        gen = generated(source)
        self.assertEqual(gen._unrolled_loops, {})
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n259-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"666\n", b""))


class LoopHeadTestBoundsAndTrimN267Tests(unittest.TestCase):
    """N2.67: loop-head test range facts remove the remaining bounds guards in
    min-heap and sort-search, ``out_bytes`` adds the copied length straight
    into its .bss count, loop counters in memory advance with INC/DEC, and a
    ``delta == 1`` conditional increment adds the 0/1 spare register.

    The guard count is read from the lazily registered ``fault_array_bounds``
    helper: a program that needs no guard never names it.
    """

    def test_alu_store_rip_bss_encoding(self) -> None:
        # The disp32 is a ripbss fixup, so it reads as zero before linking.
        self.assertEqual(
            encoded(lambda a: a.alu_store_rip_bss(_ALU["add"], RCX, 0)),
            bytes.fromhex("48 01 0d 00 00 00 00"))
        # R8 as the source needs REX.R; REX.W is always set (qword store).
        self.assertEqual(
            encoded(lambda a: a.alu_store_rip_bss(_ALU["add"], R8, 0)),
            bytes.fromhex("4c 01 05 00 00 00 00"))

    def test_mem_inc_dec_encoding(self) -> None:
        self.assertEqual(encoded(lambda a: a.mem_inc_dec(-8, True)),
                         bytes.fromhex("48 ff 45 f8"))
        self.assertEqual(encoded(lambda a: a.mem_inc_dec(-8, False)),
                         bytes.fromhex("48 ff 4d f8"))
        self.assertEqual(encoded(lambda a: a.mem_inc_dec(-132, True)),
                         bytes.fromhex("48 ff 85 7c ff ff ff"))

    def test_loop_head_test_facts_drop_the_last_array_guards(self) -> None:
        for name in ("min-heap", "sort-search"):
            source = (ROOT / "examples" / "algorithms" / f"{name}.html").read_text(
                encoding="utf-8")
            self.assertNotIn("fault_array_bounds", generated(source)._helper_labels, name)
        # The two remaining guards need element-level content reasoning.
        for name in ("graph-bfs", "rle-roundtrip"):
            source = (ROOT / "examples" / "algorithms" / f"{name}.html").read_text(
                encoding="utf-8")
            self.assertIn("fault_array_bounds", generated(source)._helper_labels, name)

    def test_out_bytes_adds_the_length_into_the_bss_count(self) -> None:
        source = (ROOT / "examples" / "algorithms" / "fibonacci.html").read_text(
            encoding="utf-8")
        gen = generated(source)
        code = bytes(gen.asm.code)
        start = gen.asm._labels[gen._helper_labels["out_bytes"]]
        later = sorted(pos for pos in (gen.asm._labels[label]
                                       for label in gen._helper_labels.values())
                       if pos > start)
        region = code[start:later[0] if later else len(code)]
        # ADD qword [RIP+disp32], RCX before REP MOVSB; no R8 count store.
        self.assertEqual(region.count(bytes.fromhex("48 01 0d")), 1)
        self.assertEqual(region.count(bytes.fromhex("4c 89 05")), 0)

    def test_loop_counters_in_memory_advance_with_inc_dec(self) -> None:
        for name, at_least in (("monte-carlo-pi", 4), ("xoshiro256", 6)):
            inc_dec: list[tuple[int, bool]] = []
            add_imm8: list[tuple[int, int]] = []
            original_inc_dec = _Assembler.mem_inc_dec
            original_add = _Assembler.mem_add_imm8

            def spy_inc_dec(self, disp, inc, _original=original_inc_dec, _seen=inc_dec):
                _seen.append((disp, inc))
                return _original(self, disp, inc)

            def spy_add(self, disp, value, _original=original_add, _seen=add_imm8):
                _seen.append((disp, value))
                return _original(self, disp, value)

            source = (ROOT / "examples" / "algorithms" / f"{name}.html").read_text(
                encoding="utf-8")
            with mock.patch.object(_Assembler, "mem_inc_dec", spy_inc_dec), \
                    mock.patch.object(_Assembler, "mem_add_imm8", spy_add):
                compile_source(source)
            self.assertGreaterEqual(len(inc_dec), at_least, name)
            self.assertEqual(add_imm8, [], name)

    def test_delta_one_conditional_increment_adds_instead_of_lea(self) -> None:
        loop = ('<program><function name="mix" params="x:u64" returns="u64">'
                '<let name="v" value="x"/><repeat times="64">'
                '<if test="(v &amp; 1) == 0"><set name="v" value="v + {delta}"/></if>'
                '</repeat><return value="v"/></function>'
                '<main><print value="mix(20261212)"/><halt/></main></program>')
        counts = {}
        for delta in (1, 2):
            calls: list[tuple] = []
            original = _Assembler.lea_scaled_disp

            def spy(self, *arguments, _original=original, _seen=calls):
                _seen.append(arguments)
                return _original(self, *arguments)

            with mock.patch.object(_Assembler, "lea_scaled_disp", spy):
                gen = generated(loop.format(delta=delta))
            counts[delta] = len(calls)
            region, _ = function_region(gen, "mix")
            self.assertIn(bytes.fromhex("0f 94"), region)          # SETE
        # delta == 1 uses ADD r, spare; delta == 2 keeps the scaled LEA.
        self.assertEqual(counts[2] - counts[1], 1)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n267-") as directory:
            observed = run_native(loop.format(delta=1), Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"20261213\n", b""))


class PrologueAndHelperTrimN268Tests(unittest.TestCase):
    """N2.68: ENTER frame prologues, 32-bit helper encodings, an out_bytes tail
    JMP and merged consecutive literal stdout prints."""

    def test_helper_prologues_use_the_three_instruction_frame(self) -> None:
        # N2.68's ENTER prologue was reverted after the 2026-12-31 timing check
        # (it cost ~10 % CPU on output-heavy Linux programs).
        gen = generated(native_program('<print value="7"/><halt/>'))
        code = bytes(gen.asm.code)
        start = gen.asm._labels[gen._helper_labels["print_u64"]]
        self.assertEqual(code[start:start + 8],
                         b"\x55\x48\x89\xe5\x48\x83\xc4\xe0")  # PUSH RBP; MOV RBP,RSP; ADD RSP,-32

    def test_enter_frame_emits_push_mov_sub(self) -> None:
        assembler = _Assembler()
        assembler.enter_frame(0xFFFF)
        self.assertEqual(bytes(assembler.code),
                         b"\x55\x48\x89\xe5\x48\x81\xc4\x01\x00\xff\xff")
        compact = _Assembler(compact_immediates=True)
        compact.enter_frame(32)
        self.assertEqual(bytes(compact.code),
                         b"\x55\x48\x89\xe5\x48\x83\xc4\xe0")
        bare = _Assembler()
        bare.enter_frame(0)
        self.assertEqual(bytes(bare.code), b"\x55\x48\x89\xe5")

    def test_out_bytes_tail_jumps_to_write_fd(self) -> None:
        source = (ROOT / "examples" / "algorithms" / "fibonacci.html").read_text(
            encoding="utf-8")
        gen = generated(source)
        code = bytes(gen.asm.code)
        labels = gen.asm._labels
        start = labels[gen._helper_labels["out_bytes"]]
        after = [labels[item] for item in gen._helper_labels.values()
                 if labels[item] > start]
        end = min(after) if after else len(code)
        region = code[start:end]
        target = labels[gen._helper_labels["write_fd"]]
        if region[-5] == 0xE9:
            destination = end + struct.unpack_from("<i", region, len(region) - 4)[0]
        else:
            self.assertEqual(region[-2], 0xEB)
            destination = end + struct.unpack_from("<b", region, len(region) - 1)[0]
        self.assertEqual(destination, target)
        self.assertNotEqual(region[-1], 0xC3)  # no RET after the tail jump

    def test_adjacent_literal_prints_merge_into_one_call(self) -> None:
        merged = native_program('<print>ab</print><print>cd</print><halt/>')
        calls: list[int] = []
        original = _Assembler.call

        def spy(self, label, _original=original, _seen=calls):
            _seen.append(label)
            return _original(self, label)

        with mock.patch.object(_Assembler, "call", spy):
            gen = generated(merged)
        self.assertEqual(calls.count(gen._helper_labels["out_bytes"]), 1)
        self.assertIn(b"ab\ncd\n", compile_source(merged).data)
        # A value print between the literals keeps the three calls apart.
        separated = native_program('<print>ab</print><print value="1"/><print>cd</print><halt/>')
        calls.clear()
        with mock.patch.object(_Assembler, "call", spy):
            other = generated(separated)
        self.assertEqual(calls.count(other._helper_labels["out_bytes"]), 3)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n268-") as directory:
            observed = run_native(merged, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"ab\ncd\n", b""))

    def test_helper_32bit_encodings(self) -> None:
        self.assertEqual(encoded(lambda a: a.cmp_r32_imm(RDI, 1)),
                         bytes.fromhex("83 ff 01"))
        self.assertEqual(encoded(lambda a: a.mov_store_rip_bss_imm8(1, 0))[:2],
                         b"\xc6\x05")
        self.assertEqual(encoded(lambda a: a.mov_store_rip_bss32(RAX, 0))[:2],
                         b"\x89\x05")


class RepeatIndexAliasAndHelperTrimN269Tests(unittest.TestCase):
    """N2.69: a zero-based <for> index shares the counter slot, print helpers
    swap RAX/RDI with XCHG and i64/eprint helpers tail-jump to the u64 form."""

    @staticmethod
    def _crowded_loop(loop: str) -> str:
        lets = "".join(f'<let name="v{j}" value="{j}"/>' for j in range(8))
        return native_program(lets + loop)

    def test_zero_based_for_index_aliases_the_counter_slot(self) -> None:
        source = self._crowded_loop(
            '<let name="s" value="0"/><for name="i" from="0" to="4">'
            '<set name="s" value="s + i + v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7"/>'
            '</for><print value="s"/><halt/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        loop = next(node for node in entry if type(node).__name__ == "RepeatIR")
        self.assertIn(loop.index.id, frame.repeat_index_aliases)
        self.assertEqual(frame.slots[loop.index.id], frame.temps[id(loop)])
        self.assertNotIn(loop.index.id, frame.registers or {})
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n269-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"150\n", b""))

    def test_alias_declined_for_nonzero_first_or_written_index(self) -> None:
        nonzero = self._crowded_loop(
            '<let name="s" value="0"/><for name="i" from="1" to="5">'
            '<set name="s" value="s + i + v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7"/>'
            '</for><print value="s"/><halt/>')
        written = self._crowded_loop(
            '<let name="s" value="0"/><for name="i" from="0" to="4">'
            '<set name="i" value="i + 1"/>'
            '<set name="s" value="s + i + v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7"/>'
            '</for><print value="s"/><halt/>')
        for source in (nonzero, written):
            entry = lower(source, target="linux").entry
            frame = _make_frame(entry, register_locals=True, compact_layout=True)
            self.assertEqual(frame.repeat_index_aliases, frozenset())

    def test_print_helpers_swap_rax_and_rdi_with_xchg(self) -> None:
        self.assertEqual(encoded(lambda a: a.xchg_rr(RAX, RDI)), b"\x48\x97")
        source = native_program(
            '<let name="x" type="i64" value="-5"/><print value="x"/>'
            '<print value="x" newline="false"/>'
            '<print value="x" stream="stderr"/>'
            '<print value="x" stream="stderr" newline="false"/>'
            '<halt/>')
        gen = generated(source)
        code = bytes(gen.asm.code)
        labels = gen.asm._labels
        for name in ("print_u64", "print_u64_raw", "eprint_u64", "eprint_u64_raw"):
            start = labels[gen._helper_labels[name]]
            after = [labels[item] for item in gen._helper_labels.values()
                     if labels[item] > start]
            end = min(after) if after else len(code)
            region = code[start:end]
            self.assertIn(b"\x48\x97", region, name)
            self.assertNotIn(b"\x48\x89\xf8", region, name)  # MOV RAX, RDI

    def test_i64_and_eprint_helpers_tail_jump(self) -> None:
        source = native_program(
            '<let name="x" type="i64" value="-5"/><print value="x"/>'
            '<print value="x" newline="false"/>'
            '<print value="x" stream="stderr"/>'
            '<print value="x" stream="stderr" newline="false"/>'
            '<halt/>')
        gen = generated(source)
        code = bytes(gen.asm.code)
        labels = gen.asm._labels
        targets = {
            "print_i64": "print_u64", "print_i64_raw": "print_u64_raw",
            "eprint_i64": "eprint_u64", "eprint_i64_raw": "eprint_u64_raw",
            "eprint_u64": "write_fd", "eprint_u64_raw": "write_fd",
        }
        for name, target_name in targets.items():
            start = labels[gen._helper_labels[name]]
            after = [labels[item] for item in gen._helper_labels.values()
                     if labels[item] > start]
            end = min(after) if after else len(code)
            region = code[start:end]
            target = labels[gen._helper_labels[target_name]]
            self.assertNotEqual(region[-1], 0xC3, name)  # no RET
            if region[-1] == 0xC9:  # the jump fell through into the next helper
                self.assertEqual(end, target, name)
            elif region[-2] == 0xEB:  # LEAVE; JMP rel8
                self.assertEqual(region[-3], 0xC9, name)
                destination = end + struct.unpack_from("<b", region, len(region) - 1)[0]
                self.assertEqual(destination, target, name)
            else:  # LEAVE; JMP rel32 (displacement patched at link time)
                self.assertEqual(region[-5], 0xE9, name)
                self.assertEqual(region[-6], 0xC9, name)
                fixups = {item.offset: item.label for item in gen.asm._fixups}
                self.assertEqual(fixups.get(end - 4),
                                 gen._helper_labels[target_name], name)
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n269-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"-5\n-5", b"-5\n-5"))

    def test_read_count_into_the_index_declines_the_counter_alias(self) -> None:
        # Audit 2026-12-31 (P1 #500 regression): <read count="i"> writes i,
        # which must count as a write so the index never shares the counter slot.
        source = self._crowded_loop(
            '<let name="b" type="bytes" length="16"/>'
            '<for name="i" from="0" to="2">'
            '<read into="b" count="i" mode="line"/>'
            '<print value="i + v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7"/>'
            '</for>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        self.assertEqual(frame.repeat_index_aliases, frozenset())
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n269-readcount-") as directory:
            observed = run_native(source, Path(directory), stdin=b"aa\nbb\ncc\n")
        self.assertEqual((observed.returncode, observed.stderr), (0, b""))
        self.assertEqual(observed.stdout, b"30\n30\n30\n")

    def test_bytes_count_into_the_index_declines_the_counter_alias(self) -> None:
        source = self._crowded_loop(
            '<for name="i" from="0" to="2">'
            '<let name="s" type="bytes" length="16" text="hello" count="i"/>'
            '<print value="i + v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7"/>'
            '</for>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        self.assertEqual(frame.repeat_index_aliases, frozenset())
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n269-bytescount-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"33\n33\n33\n", b""))

    def test_register_alias_also_declines_a_read_count_write(self) -> None:
        source = native_program(
            '<let name="b" type="bytes" length="16"/>'
            '<for name="i" from="0" to="1">'
            '<read into="b" count="i" mode="line"/><print value="i"/>'
            '</for><halt/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        loop = next(node for node in entry if type(node).__name__ == "RepeatIR")
        self.assertNotIn(loop.index.id, frame.registers or {})
        self.assertNotEqual(frame.slots.get(loop.index.id), frame.temps.get(id(loop)))
        if not HOST:
            return
        with tempfile.TemporaryDirectory(prefix="htmlk-n269-regread-") as directory:
            observed = run_native(source, Path(directory), stdin=b"hello\nworld\n")
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"5\n5\n", b""))

    def test_binding_written_matches_written_bindings_on_every_effect(self) -> None:
        source = native_program(
            '<let name="a" type="u64" value="0"/><let name="b" type="u64" value="0"/>'
            '<let name="c" type="u64" value="0"/><let name="d" type="u64" value="0"/>'
            '<let name="buf" type="bytes" length="8"/>'
            '<if test="a &lt; 1"><set name="a" value="1"/></if>'
            '<for name="j" from="0" to="1"><set name="b" value="j"/></for>'
            '<while test="c &lt; 1"><set name="c" value="1"/><set name="d" value="2"/></while>'
            '<print value="a"/>')
        entry = lower(source, target="linux").entry
        written = native_x86._written_bindings(entry)
        for node in entry:
            binding = getattr(node, "binding", None)
            if binding is not None and hasattr(binding, "id"):
                self.assertEqual(native_x86._binding_written(entry, binding.id),
                                 binding.id in written, binding.name)
        for name in ("a", "b", "c", "d"):
            binding = next(node.binding for node in entry
                           if getattr(getattr(node, "binding", None), "name", None) == name)
            self.assertIn(binding.id, written)


class HotPathTrimN270Tests(unittest.TestCase):
    """N2.70: measured hot-path trims for the Linux workloads.

    A magic-reciprocal remainder compared with zero is one CMP; a magic
    remainder re-reads a leaf dividend from its home or slot; a bytes RMW
    names the indexed frame byte directly; the stdin helpers compare and
    store through memory operands; and the print helpers step two decimal
    digits per multiply-high from a 100-entry .data table.
    """

    FUNCTIONS = (
        '<function name="f" params="x:u64" returns="u64">'
        '<if test="x % 15 == 0"><return value="1"/></if><return value="0"/></function>'
        '<function name="ne" params="x:u64" returns="u64">'
        '<if test="x % 15 != 0"><return value="1"/></if><return value="0"/></function>'
        '<function name="r" params="x:u64" returns="u64">'
        '<return value="x % 26"/></function>')

    @staticmethod
    def _function_bytes(gen, name: str) -> bytes:
        code = bytes(gen.asm.code)
        labels = gen.asm._labels
        start = labels[gen._function_labels[name]]
        after = [labels[value]
                 for key, value in list(gen._function_labels.items())
                 + list(gen._helper_labels.items())
                 if key != name and labels[value] > start]
        end = min(after) if after else len(code)
        return code[start:end]

    def test_magic_modulo_zero_test_is_one_cmp(self):
        source = native_program(
            '<print value="f(30)"/><print value="ne(30)"/><print value="r(30)"/>',
            self.FUNCTIONS)
        gen = generated(source)
        fused = self._function_bytes(gen, "f")
        # N2.81: the dividend's home register (here RDI) is compared in place.
        self.assertIn(bytes.fromhex("48 39 d7"), fused)       # CMP RDI, RDX
        self.assertEqual(fused.count(bytes.fromhex("48 89 f8")), 1)  # MOV RAX, RDI only
        self.assertNotIn(bytes.fromhex("48 29 d0"), fused)    # no SUB remainder
        self.assertNotIn(bytes.fromhex("48 85 c0"), fused)    # no TEST RAX
        flipped = self._function_bytes(gen, "ne")
        self.assertIn(bytes.fromhex("48 39 d7"), flipped)
        self.assertIn(bytes.fromhex("74 05"), flipped)        # JE skips when x == q*d
        # the plain remainder keeps SUB RDX from RAX and re-reads the home
        remainder = self._function_bytes(gen, "r")
        self.assertEqual(remainder.count(bytes.fromhex("48 89 f8")), 2)  # MOV RAX, RDI
        self.assertIn(bytes.fromhex("48 29 d0"), remainder)
        self.assertNotIn(bytes.fromhex("49 89 c0"), remainder)  # no scratch save
        self.assertNotIn(bytes.fromhex("4c 89 c0"), remainder)  # no scratch restore

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_magic_modulo_zero_results_match_python_at_boundaries(self):
        values = (0, 1, 14, 15, 16, 29, 30, 31, 44, 45, 46, 74, 75, 76,
                  2 ** 32 - 1, 2 ** 32, 2 ** 32 + 1, 2 ** 63, 2 ** 64 - 1,
                  2 ** 64 - 16, 2 ** 64 - 15)
        body = "".join(f'<print value="f({value})"/><print value="ne({value})"/>'
                       f'<print value="r({value})"/>' for value in values)
        source = native_program(body, self.FUNCTIONS)
        expected = "".join(
            f"{int(value % 15 == 0)}\n{int(value % 15 != 0)}\n{value % 26}\n"
            for value in values).encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-n270-mod-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stderr), (0, b""))
        self.assertEqual(observed.stdout, expected)

    def test_magic_modulo_zero_falls_back_for_non_magic_divisors(self):
        source = native_program('<print value="g(100)"/>',
                                '<function name="g" params="x:u64" returns="u64">'
                                '<if test="x % 7 == 0"><return value="1"/></if>'
                                '<return value="0"/></function>')
        gen = generated(source)
        region = self._function_bytes(gen, "g")
        self.assertIn(bytes.fromhex("48 f7 f1"), region)     # DIV RCX fallback
        self.assertIn(bytes.fromhex("48 85 c0"), region)     # TEST RAX, RAX
        self.assertNotIn(bytes.fromhex("48 39 d0"), region)  # no fused CMP

    def test_bytes_rmw_names_the_indexed_frame_byte_directly(self):
        source = native_program(
            '<let name="text" type="bytes" length="8"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="8">'
            '<store name="text" index="i" value="text[i] - 3"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="text[2]"/>')
        image = compile_source(source)
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        i_id = next(node.binding.id for node in entry
                    if isinstance(node, LetIR) and node.binding.name == "i")
        text_id = next(node.binding.id for node in entry
                       if getattr(getattr(node, "binding", None), "name", None) == "text")
        rmw = _Assembler(compact_frame=True, compact_immediates=True)
        rmw.alu8_mem_imm_indexed(5, frame.registers[i_id], 1,
                                 frame.slot(text_id), 3)
        self.assertIn(bytes(rmw.code), image.text)
        self.assertNotIn(b"\x80\x29", image.text)   # no LEA RCX + SUBB [RCX]

    def test_stdin_helpers_compare_and_store_through_memory(self):
        # N2.70's stdin_getc trim (in-place CMP against the .bss end word) is
        # kept; N2.71 replaced read_word's per-byte stdin_getc loop with the
        # register-resident table scanner, so the read_word assertions name
        # that loop's encodings (its dedicated tests live in
        # test_native_word_scan_n271).
        source = native_program(
            '<let name="b" type="bytes" length="16"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="done" type="bool" value="false"/>'
            '<while test="done == false">'
            '<read into="b" count="n" mode="word" eof="done"/></while>'
            '<print value="n"/>')
        image = compile_source(source)
        self.assertIn(bytes.fromhex("48 3b 35"), image.text)  # stdin_getc: CMP RSI, [RIP+stdin_end]
        self.assertIn(bytes.fromhex("42 88 04 07"), image.text)  # N2.71 MOV [rdi+r8], al
        self.assertIn(bytes.fromhex("41 80 3c 03 00"), image.text)  # N2.71 CMP byte [r11+rax], 0
        self.assertIn(bytes.fromhex("83 f8 ff"), image.text)     # CMP eax, -1 (refill EOF)
        self.assertNotIn(bytes.fromhex("48 8d 14 02"), image.text)  # no LEA rdx,[rdx+r8]

    def test_input_parse_folds_the_space_and_digit_subtract_into_lea(self):
        source = native_program(
            '<input name="a" type="u64"/><input name="b" type="u64"/>'
            '<print value="a + b"/>')
        image = compile_source(source)
        self.assertIn(bytes.fromhex("48 8d 48 f7"), image.text)  # LEA rcx, [rax-9]
        self.assertIn(bytes.fromhex("48 8d 48 d0"), image.text)  # LEA rcx, [rax-0x30]
        self.assertIn(bytes.fromhex("83 f8 ff"), image.text)     # CMP eax, -1

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_input_helpers_match_python_across_whitespace_and_refills(self):
        source = native_program(
            '<input name="c" type="u64"/>'
            '<let name="b" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="done" type="bool" value="false"/>'
            '<let name="words" type="u64" value="0"/>'
            '<let name="total" type="u64" value="0"/>'
            '<while test="done == false">'
            '<read into="b" count="n" mode="word" eof="done"/>'
            '<if test="done == false"><set name="words" value="words + 1"/>'
            '<set name="total" value="total + n"/></if></while>'
            '<print value="words"/><print value="total"/><print value="c"/>')
        text = ("alpha beta\tgamma\n delta\r\tepsilon " * 3000).encode()
        expected_words = len(text.split())
        expected_bytes = sum(len(word) for word in text.split())
        with tempfile.TemporaryDirectory(prefix="htmlk-n270-input-") as directory:
            observed = run_native(source, Path(directory), stdin=b"77\n" + text)
        self.assertEqual((observed.returncode, observed.stderr), (0, b""))
        self.assertEqual(observed.stdout,
                         f"{expected_words}\n{expected_bytes}\n77\n".encode())

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_two_digit_printer_matches_python_for_a_range(self):
        source = native_program(
            '<for name="i" from="0" to="220"><print value="i"/></for>'
            '<print value="9999999999999999999"/>'
            '<let name="m" type="i64" value="-1000000007"/>'
            '<print value="m" stream="stderr"/>')
        expected = "".join(f"{value}\n" for value in range(221))
        expected += "9999999999999999999\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-n270-print-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stderr),
                         (0, b"-1000000007\n"))
        self.assertEqual(observed.stdout.decode(), expected)

    def test_linux_only_trims_never_run_for_ring3_or_kernel(self) -> None:
        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2.70 lowering ran on a non-Linux target")

        target_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" value="a"/>'
            '<if test="x % 15 == 0"><set name="x" value="x + b % 26"/></if>'
            '<return value="x"/></function>'
            '<onboot><print value="mix(30, 9)"/><halt/></onboot></kernel>')
        expected_user = compile_user_source(target_source).image
        expected_kernel = compile_kernel_source(target_source).obj
        with mock.patch.object(_CodeGen, "_emit_magic_mod_zero_test", refuse), \
                mock.patch.object(native_x86._Assembler, "alu8_mem_imm_indexed", refuse), \
                mock.patch.object(native_x86._Assembler, "mov_byte_store_base_indexed", refuse), \
                mock.patch.object(native_x86._Assembler, "cmp_r64_rip_bss", refuse), \
                mock.patch.object(native_x86._Assembler, "lea_rip_data_linux", refuse), \
                mock.patch.object(native_x86._Assembler, "movzx_load_base_indexed", refuse), \
                mock.patch.object(native_x86._Assembler, "mov_store16_base", refuse):
            self.assertEqual(compile_user_source(target_source).image, expected_user)
            self.assertEqual(compile_kernel_source(target_source).obj, expected_kernel)

    def test_ring3_and_kernel_keep_the_one_digit_print_helper(self) -> None:
        user_source = (ROOT / "examples" / "user-programs" / "html-hello.html").read_text(
            encoding="utf-8")
        user = compile_user_source(user_source)
        self.assertNotIn(TWO_DIGIT_TABLE, user.data)
        self.assertNotIn(TWO_DIGIT_TABLE, user.code)
        kernel_source = (ROOT / "examples" / "kernel.html").read_text(encoding="utf-8")
        kernel = compile_kernel_source(kernel_source)
        self.assertNotIn(TWO_DIGIT_TABLE, kernel.text)
        self.assertNotIn(TWO_DIGIT_TABLE, kernel.rodata)
        # A Ring3 program that prints a value inside a loop still stays on the
        # div-based helper and emits no table.
        loop_user = ('<program><main><let name="i" type="u64" value="0"/>'
                     '<while test="i &lt; 3" max="4"><print value="i"/>'
                     '<set name="i" value="i + 1"/></while><print value="1"/><halt/></main></program>')
        ring = compile_user_source(loop_user)
        self.assertNotIn(TWO_DIGIT_TABLE, ring.code)
        self.assertNotIn(U64_DIV100_MAGIC.to_bytes(8, "little"), ring.code)

    def test_two_digit_printer_is_loop_only(self) -> None:
        plain = compile_source(native_program('<print value="42"/>'))
        looped = compile_source(native_program(
            '<for name="i" from="0" to="3"><print value="i"/></for>'))
        self.assertNotIn(TWO_DIGIT_TABLE, plain.data)
        self.assertNotIn(U64_DIV100_MAGIC.to_bytes(8, "little"), plain.data)
        self.assertIn(TWO_DIGIT_TABLE, looped.data)
        self.assertIn(U64_DIV100_MAGIC.to_bytes(8, "little"), looped.data)
        self.assertIn(bytes.fromhex("41 0f b7 14 4b"), looped.text)
