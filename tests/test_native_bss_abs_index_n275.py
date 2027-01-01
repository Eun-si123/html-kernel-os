"""N2.75: absolute-addressed static .bss word indexing and shift-base trims.

The fixed-address Linux ELF image (``ELF_BASE = 0x00400000``) can name a
static ``.bss`` word-array element as ``[index*8 + abs32]`` with no base
register. N2.75 uses that SIB form for the flat word load, the flat word store
and the computed-index read-modify-write (one in-place ALU instruction), and
computes a leaf index expression straight into the scratch register instead of
copying it out of RAX. It also materialises a small literal shift base of a
bounded variable shift (``1 << (x % 64)``) with one ``MOV r32, imm32`` uop
instead of the compact ``PUSH imm8; POP r64`` pair.

Everything is gated behind the Linux-only ``_optimize_operands`` path and the
absolute SIB displacement is resolved only for the fixed-address Linux image
(``bss_offset`` present) inside the signed 32-bit addressing range, so Ring3
and kernel images never emit it. These tests pin the new encodings, the
displacement range/never-non-Linux guard, the rule boundaries, the Ring3/kernel
gate, and C <-> ``--native`` parity of the affected programs.
"""
from __future__ import annotations

from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    R8, R10, RAX, RCX, RSP, _Assembler, compile_kernel_source, compile_source,
    compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"

# MOV r32, imm32
MOV_EAX_1 = bytes.fromhex("b8 01 00 00 00")
# PUSH imm8; POP r64 (the compact-immediate pair the shift base used before)
PUSH1_POP_RAX = bytes.fromhex("6a 01 58")
# MOV RAX, [RAX*8 + abs32]; MOV RAX, [R10*8 + abs32]; MOV [R10*8 + abs32], RAX
ABS_LOAD_RAX = bytes.fromhex("48 8b 04 c5")
ABS_LOAD_R10 = bytes.fromhex("4a 8b 04 d5")
ABS_STORE_R10 = bytes.fromhex("4a 89 04 d5")
# OR/ADD/AND/XOR [R10*8 + abs32], RAX
ABS_RMW_OR = bytes.fromhex("4a 09 04 d5")


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def build_native(source: str, work: Path, name: str = "native") -> Path:
    binary = work / name
    compile_source(source).write(binary)
    return binary


def run_native(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([str(build_native(source, work))], input=stdin,
                          capture_output=True, timeout=30, check=False)


def build_c(source: str, work: Path, name: str = "c") -> Path:
    c_path = work / f"{name}.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / name
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return binary


def run_c(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([str(build_c(source, work))], input=stdin,
                          capture_output=True, timeout=30, check=False)


class AssemblerEncodingTests(unittest.TestCase):
    def test_mov_r32_imm_encodings(self):
        asm = _Assembler(compact_immediates=True)
        asm.mov_r32_imm(RAX, 1)
        self.assertEqual(bytes(asm.code), MOV_EAX_1)
        asm = _Assembler(compact_immediates=True)
        asm.mov_r32_imm(R8, 0x12345678)
        self.assertEqual(bytes(asm.code), bytes.fromhex("41 b8 78 56 34 12"))
        asm = _Assembler(compact_immediates=True)
        asm.mov_r32_imm(R10, 0xFFFFFFFF)
        self.assertEqual(bytes(asm.code), bytes.fromhex("41 ba ff ff ff ff"))

    def test_mov_r32_imm_rejects_out_of_range(self):
        for value in (-1, 2 ** 32):
            asm = _Assembler(compact_immediates=True)
            with self.assertRaises(native_x86.NativeBackendError):
                asm.mov_r32_imm(RAX, value)

    def test_absolute_sib_bss_encodings(self):
        asm = _Assembler(compact_immediates=True)
        asm.mov_load_indexed_abs_bss(RAX, RAX, 0x28)
        self.assertEqual(bytes(asm.code), ABS_LOAD_RAX + bytes(4))
        self.assertEqual([(f.kind, f.data) for f in asm._fixups], [("absbss32", 0x28)])

        asm = _Assembler(compact_immediates=True)
        asm.mov_load_indexed_abs_bss(RAX, R10, 0x28)
        self.assertEqual(bytes(asm.code), ABS_LOAD_R10 + bytes(4))

        asm = _Assembler(compact_immediates=True)
        asm.mov_store_indexed_abs_bss(R10, 0x28, RAX)
        self.assertEqual(bytes(asm.code), ABS_STORE_R10 + bytes(4))

        for opcode, expected in ((0x01, "4a 01 04 d5"), (0x09, "4a 09 04 d5"),
                                 (0x21, "4a 21 04 d5"), (0x29, "4a 29 04 d5"),
                                 (0x31, "4a 31 04 d5")):
            asm = _Assembler(compact_immediates=True)
            asm.alu_r64_indexed_abs_bss_rm(opcode, RAX, R10, 0x28)
            self.assertEqual(bytes(asm.code), bytes.fromhex(expected) + bytes(4))

        for call in (lambda a: a.mov_load_indexed_abs_bss(RAX, RSP, 0),
                     lambda a: a.mov_store_indexed_abs_bss(RSP, 0, RAX),
                     lambda a: a.alu_r64_indexed_abs_bss_rm(0x09, RAX, RSP, 0)):
            bad = _Assembler(compact_immediates=True)
            with self.assertRaises(native_x86.NativeBackendError):
                call(bad)

    def test_absbss32_fixup_resolves_within_signed_32_bit_range(self):
        asm = _Assembler(compact_immediates=True)
        asm.mov_load_indexed_abs_bss(RAX, R10, 0x128)
        asm.patch(0x400000, [], bss_offset=0x1000)
        # 0x400000 + 0x1000 + 0x128 = 0x401128, sign-extended unchanged
        self.assertEqual(bytes(asm.code), ABS_LOAD_R10 + bytes.fromhex("28 11 40 00"))

    def test_absbss32_fixup_rejects_unrepresentable_and_non_linux_images(self):
        # >= 2**31 would be sign-extended to a non-canonical address.
        asm = _Assembler(compact_immediates=True)
        asm.mov_load_indexed_abs_bss(RAX, R10, 0)
        with self.assertRaises(native_x86.NativeBackendError):
            asm.patch(0x400000, [], bss_offset=0x7FFF0000)
        # no .bss segment: Ring3/kernel images cannot resolve this form.
        asm = _Assembler(compact_immediates=True)
        asm.mov_store_indexed_abs_bss(R10, 0, RAX)
        with self.assertRaises(native_x86.NativeBackendError):
            asm.patch(0, [], relative_data_base=0x200)


class CodegenRuleTests(unittest.TestCase):
    def test_bounded_shift_literal_base_uses_one_mov_imm32(self):
        for source, expected in (
                (program('<input name="x" type="u64"/>'
                         '<print value="1 &lt;&lt; (x % 64)"/>'), "b8 01 00 00 00"),
                (program('<input name="x" type="u64"/>'
                         '<print value="3 &lt;&lt; (x &amp; 63)"/>'), "b8 03 00 00 00"),
                (program('<input name="x" type="u64"/>'
                         '<print value="1 &lt;&lt; (x &amp; 63)"/>'), "b8 01 00 00 00")):
            text = compile_source(source).text
            self.assertIn(bytes.fromhex(expected), text)
            # the bounded-shift main code no longer pushes/pops the base
            main = text.split(bytes.fromhex("48 89 c7"))[0]  # before the print call setup
            self.assertNotIn(PUSH1_POP_RAX, main)
            self.assertNotIn(bytes.fromhex("6a 03 58"), main)

    def test_other_shift_shapes_keep_push_pop_or_their_own_form(self):
        # Variable count (not the bounded `x % 64` / `x & 63` shift operand).
        bound = program('<input name="x" type="u64"/>'
                        '<let name="c" type="u64" value="x % 64"/>'
                        '<print value="1 &lt;&lt; c"/>')
        main = compile_source(bound).text.split(bytes.fromhex("48 89 c7"))[0]
        self.assertIn(PUSH1_POP_RAX, main)
        # Right shift: the rule is SHL only.
        shr = program('<input name="x" type="u64"/>'
                      '<print value="1 &gt;&gt; (x % 64)"/>')
        main = compile_source(shr).text.split(bytes.fromhex("48 89 c7"))[0]
        self.assertIn(PUSH1_POP_RAX, main)
        # 32-bit count is not a bounded 64-bit shift.
        u32 = program('<input name="x" type="u32"/>'
                      '<print value="1 &lt;&lt; (x % 64)"/>')
        main = compile_source(u32).text.split(bytes.fromhex("48 89 c7"))[0]
        self.assertIn(PUSH1_POP_RAX, main)

    def test_flat_load_uses_absolute_sib_bss(self):
        # A top-level word array above MAX_ARRAY_LENGTH is a static .bss array.
        source = program(
            '<array name="a" type="u64" length="128"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="i &lt; n">'
            '<set name="s" value="s + a[i]"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="s"/>')
        calls = []
        original = _Assembler.mov_load_indexed_abs_bss

        def spy(self, *args, **kwargs):
            calls.append(args)
            return original(self, *args, **kwargs)

        with mock.patch.object(_Assembler, "mov_load_indexed_abs_bss", spy), \
                mock.patch.object(_Assembler, "mov_load_indexed_base",
                                  side_effect=AssertionError("base-register load used")), \
                mock.patch.object(native_x86, "_version_bounded_loops",
                                  side_effect=lambda statements: (statements, frozenset())):
            text = compile_source(source).text
        self.assertEqual(len(calls), 1)
        self.assertIn(ABS_LOAD_RAX, text)

    def test_flat_store_uses_absolute_sib_bss_for_every_value_shape(self):
        source = program(
            '<array name="a" type="u64" length="128"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="v" type="u64" value="11"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="i" value="v"/>'
            '<store name="a" index="i + 1" value="7"/>'
            '<store name="a" index="i + 2" value="v + 1"/>'
            '<set name="i" value="i + 3"/></while>'
            '<print value="a[0]"/><print value="a[1]"/><print value="a[2]"/>')
        calls = []
        original = _Assembler.mov_store_indexed_abs_bss

        def spy(self, *args, **kwargs):
            calls.append(args)
            return original(self, *args, **kwargs)

        with mock.patch.object(_Assembler, "mov_store_indexed_abs_bss", spy), \
                mock.patch.object(_Assembler, "mov_store_indexed_base",
                                  side_effect=AssertionError("base-register store used")), \
                mock.patch.object(native_x86, "_version_bounded_loops",
                                  side_effect=lambda statements: (statements, frozenset())):
            text = compile_source(source).text
        # homed value, leaf literal value and general expression value
        self.assertEqual(len(calls), 3)
        # abs store with index in RAX and a leaf value in RCX, and the general
        # expression value in RAX with the index popped into RCX
        self.assertIn(bytes.fromhex("48 89 0c c5"), text)
        self.assertIn(bytes.fromhex("48 89 04 cd"), text)

    def test_by_reference_array_keeps_its_pointer_base(self):
        source = program(
            '<array name="vals" type="u64" length="128"/>'
            '<let name="r" type="u64" value="bump(vals, 3)"/>'
            '<print value="r"/>',
            functions='<function name="bump" params="a:u64[],i:u64" returns="u64">'
                      '<store name="a" index="i" value="a[i] + 1"/>'
                      '<return value="a[i]"/></function>')
        base_calls = []
        original_load = _Assembler.mov_load_indexed_base
        original_store = _Assembler.mov_store_indexed_base

        def spy_load(self, *args, **kwargs):
            base_calls.append("load")
            return original_load(self, *args, **kwargs)

        def spy_store(self, *args, **kwargs):
            base_calls.append("store")
            return original_store(self, *args, **kwargs)

        with mock.patch.object(_Assembler, "mov_load_indexed_abs_bss",
                               side_effect=AssertionError("absolute load on a ref array")), \
                mock.patch.object(_Assembler, "mov_store_indexed_abs_bss",
                                  side_effect=AssertionError("absolute store on a ref array")), \
                mock.patch.object(_Assembler, "mov_load_indexed_base", spy_load), \
                mock.patch.object(_Assembler, "mov_store_indexed_base", spy_store):
            compile_source(source)
        # `a[i]` is read twice (the store value and the return) and stored once.
        self.assertEqual(base_calls.count("load"), 2)
        self.assertEqual(base_calls.count("store"), 1)

    def test_ring3_and_kernel_never_emit_the_new_linux_only_forms(self):
        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2.75 form ran on a non-Linux target")

        user_source = (
            '<program><main>'
            '<array name="a" type="u64" length="32"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="8">'
            '<store name="a" index="i / 2" value="a[i / 2] | (1 &lt;&lt; (i % 64))"/>'
            '<print value="1 &lt;&lt; (i % 64)"/>'
            '<set name="i" value="i + 1"/></while><print value="a[0]"/><halt/></main></program>')
        kernel_source = (
            '<kernel arch="x86_64"><onboot>'
            '<array name="a" type="u64" length="32"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="8">'
            '<store name="a" index="i / 2" value="a[i / 2] ^ (1 &lt;&lt; (i % 64))"/>'
            '<print value="1 &lt;&lt; (i % 64)"/>'
            '<set name="i" value="i + 1"/></while><print value="a[0]"/><halt/></onboot></kernel>')
        expected_user = compile_user_source(user_source).image
        expected_kernel = compile_kernel_source(kernel_source).obj
        with mock.patch.object(_Assembler, "mov_r32_imm", refuse), \
                mock.patch.object(_Assembler, "mov_load_indexed_abs_bss", refuse), \
                mock.patch.object(_Assembler, "mov_store_indexed_abs_bss", refuse), \
                mock.patch.object(_Assembler, "alu_r64_indexed_abs_bss_rm", refuse):
            user = compile_user_source(user_source)
            kernel = compile_kernel_source(kernel_source)
        self.assertEqual(user.image, expected_user)
        self.assertEqual(kernel.obj, expected_kernel)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class ExecutionParityTests(unittest.TestCase):
    def check(self, source: str, stdin: bytes = b"") -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory(prefix="htmlk-n275-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            if GCC:
                oracle = run_c(source, work, stdin)
                self.assertEqual((native.returncode, native.stdout, native.stderr),
                                 (oracle.returncode, oracle.stdout, oracle.stderr))
            return native

    def test_static_array_loads_stores_and_bounds_fault_match_c(self):
        source = program(
            '<array name="a" type="u64" length="128"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="v" type="u64" value="11"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="i" value="v"/>'
            '<store name="a" index="i + 1" value="7"/>'
            '<store name="a" index="i + 2" value="v + 1"/>'
            '<set name="i" value="i + 3"/></while>'
            '<let name="s" type="u64" value="0"/>'
            '<let name="j" type="u64" value="0"/>'
            '<while test="j &lt; n">'
            '<set name="s" value="s + a[j]"/>'
            '<set name="j" value="j + 1"/></while>'
            '<print value="s"/><print value="a[2]"/>')
        for n in (b"0\n", b"1\n", b"6\n", b"9\n", b"125\n"):
            self.assertEqual(self.check(source, n).returncode, 0)
        # index i + 2 = 128 on the last iteration is out of bounds for length 128
        fault = self.check(source, b"128\n")
        self.assertEqual((fault.returncode, fault.stderr), (66, BOUNDS_MARKER))
        # the unguarded read `a[j]` faults at the same point when n = 128
        read_fault = self.check(program(
            '<array name="a" type="u64" length="128"/>'
            '<input name="n" type="u64"/>'
            '<let name="j" type="u64" value="0"/>'
            '<let name="s" type="u64" value="0"/>'
            '<while test="j &lt; n"><set name="s" value="s + a[j]"/>'
            '<set name="j" value="j + 1"/></while><print value="s"/>'), b"129\n")
        self.assertEqual((read_fault.returncode, read_fault.stderr),
                         (66, BOUNDS_MARKER))

    def test_i64_static_array_with_negative_values_matches_c(self):
        source = program(
            '<array name="a" type="i64" length="128"/>'
            '<input name="n" type="i64"/>'
            '<let name="i" type="i64" value="0"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="i" value="i * 3 - 20"/>'
            '<set name="i" value="i + 1"/></while>'
            '<let name="s" type="i64" value="0"/>'
            '<let name="j" type="i64" value="0"/>'
            '<while test="j &lt; n">'
            '<store name="a" index="j" value="a[j] - 15"/>'
            '<set name="s" value="s + a[j]"/>'
            '<set name="j" value="j + 1"/></while>'
            '<print value="s"/><print value="a[3]"/><print value="a[10]"/>')
        result = self.check(source, b"100\n")
        self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_bounded_shift_literal_bases_match_c(self):
        source = program(
            '<input name="x" type="u64"/>'
            '<print value="1 &lt;&lt; (x % 64)"/>'
            '<print value="3 &lt;&lt; (x % 64)"/>'
            '<print value="127 &lt;&lt; (x &amp; 63)"/>'
            '<print value="1 &lt;&lt; (x &amp; 63)"/>')
        for x in (0, 1, 2, 31, 63, 64, 65, 127, 128, 2 ** 32, 2 ** 64 - 1):
            result = self.check(source, f"{x}\n".encode())
            self.assertEqual((result.returncode, result.stderr), (0, b""), x)

    def test_sieve_and_linux_algorithm_examples_match_c(self):
        worktree = ROOT
        sieve = (worktree / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        self.assertEqual(self.check(sieve, b"1000\n").stdout, b"168\n76127\n")
        self.check(sieve, b"10000\n")
        quicksort = (worktree / "examples" / "quicksort-input.html").read_text(encoding="utf-8")
        result = self.check(quicksort, b"10\n9 -3 7 0 12 5 -8 2 15 1 -4\n")
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        heap = (worktree / "examples" / "sort-input.html").read_text(encoding="utf-8")
        result = self.check(heap, b"8\n40 3 17 9 25 1 12 6\n")
        self.assertEqual((result.returncode, result.stderr), (0, b""))


if __name__ == "__main__":
    unittest.main()
