"""N2.64: compact small immediate moves and the print helper digit step.

On the Linux optimize path a small immediate in ``-128..127`` is moved
with ``PUSH imm8; POP r64`` (3 bytes for a low register, 4 with REX) instead
of ``MOV r32, imm32`` (5 or 6 bytes) for non-negative values or ``REX.W C7
/0`` (7 bytes) for negative ones.  The stack round trip leaves the flags
untouched and loads the same sign-extended 64-bit value; values outside
that range keep their existing forms, a 32-bit move of a negative value
keeps the zero-extending MOV (PUSH would sign-extend), and ``RSP`` never
takes the push/pop form because the stack pointer is what the pair moves.

The decimal print helpers (``print_u64``, ``print_u64_raw`` and their stderr
twins) also keep the original digit in RCX and compute ``x + (-10*q) + '0'``
with one IMUL by -10 and one LEA, which is two bytes shorter and one
instruction shorter per digit than the old R9 SUB/ADD pair.

Ring3 and kernel emission stay behind the same ``_optimize_operands`` gate and
are byte-identical.  Every execution case compares real process output with
an exact integer value computed by Python.
"""
from __future__ import annotations

from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.native_x86 import (  # noqa: E402
    RAX, RBX, RCX, RDX, RSP, R8, R12, _Assembler, compile_kernel_source,
    compile_source, compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK = (1 << 64) - 1


def native_program(body: str) -> str:
    return f"<program><main>{body}</main></program>"


def encoded(action, *, compact: bool = True) -> bytes:
    asm = _Assembler(compact_frame=compact, compact_immediates=compact,
                     relax_branches=compact)
    action(asm)
    return bytes(asm.code)


def run_native(source: str, work: Path) -> subprocess.CompletedProcess:
    binary = work / "native"
    compile_source(source).write(binary)
    return subprocess.run([str(binary)], capture_output=True, timeout=30,
                          check=False)


class SmallImmediateEncodingTests(unittest.TestCase):
    def test_zero_to_127_uses_push_pop_for_low_and_high_registers(self) -> None:
        cases = (
            (RAX, 0, "6a 00 58"),          # PUSH 0; POP RAX
            (RAX, 20, "6a 14 58"),         # PUSH 20; POP RAX
            (RDX, 2, "6a 02 5a"),          # PUSH 2; POP RDX
            (R12, 123, "6a 7b 41 5c"),     # PUSH 123; POP R12
            (R8, 1, "6a 01 41 58"),        # PUSH 1; POP R8
        )
        for reg, value, hexbytes in cases:
            with self.subTest(reg=reg, value=value):
                self.assertEqual(encoded(lambda a: a.mov_ri(reg, value)),
                                 bytes.fromhex(hexbytes))

    def test_bits_32_takes_the_same_push_pop_form(self) -> None:
        asm = _Assembler(compact_frame=True, compact_immediates=True)
        asm.mov_ri(RAX, 1, bits=32)
        asm.mov_ri(RDX, 1, bits=32)
        asm.mov_ri(RAX, 127, bits=32)
        asm.mov_ri(R8, 1, bits=32)
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            "6a 01 58" " 6a 01 5a" " 6a 7f 58" " 6a 01 41 58"))

    def test_127_is_the_last_compact_value_and_128_keeps_mov_r32(self) -> None:
        cases = (
            (RAX, 127, "6a 7f 58"),
            (RAX, 128, "b8 80000000"),
            (R8, 127, "6a 7f 41 58"),
            (R8, 128, "41 b8 80000000"),
            (RAX, 0xFFFFFFFF, "b8 ffffffff"),
        )
        for reg, value, hexbytes in cases:
            with self.subTest(reg=reg, value=value):
                self.assertEqual(encoded(lambda a: a.mov_ri(reg, value)),
                                 bytes.fromhex(hexbytes))

    def test_negative_boundaries_use_push_pop_only_down_to_minus_128(self) -> None:
        cases = (
            (RAX, -1, "6a ff 58"),            # PUSH -1 (sign-extended); POP RAX
            (RAX, -128, "6a 80 58"),
            (R8, -1, "6a ff 41 58"),
            (RAX, -129, "48 c7 c0 7fffffff"),
            (RAX, -2 ** 31, "48 c7 c0 00000080"),
            (RAX, 2 ** 32, "48 b8 0000000001000000"),
        )
        for reg, value, hexbytes in cases:
            with self.subTest(reg=reg, value=value):
                self.assertEqual(encoded(lambda a: a.mov_ri(reg, value)),
                                 bytes.fromhex(hexbytes))

    def test_bits_32_negative_keeps_the_zero_extending_mov(self) -> None:
        # A 32-bit move of a negative value zero-extends to 64 bits, which
        # PUSH's sign extension would not reproduce; it keeps MOV r32, imm32.
        asm = _Assembler(compact_frame=True, compact_immediates=True)
        asm.mov_ri(RAX, -1, bits=32)
        self.assertEqual(bytes(asm.code), bytes.fromhex("b8 ffffffff"))

    def test_rsp_never_takes_the_stack_round_trip(self) -> None:
        self.assertEqual(encoded(lambda a: a.mov_ri(RSP, 7)),
                         bytes.fromhex("bc 07000000"))

    def test_without_the_gate_every_move_keeps_the_old_form(self) -> None:
        asm = _Assembler()
        asm.mov_ri(RAX, 0)
        asm.mov_ri(RAX, 20)
        asm.mov_ri(R8, 1)
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            "48 c7 c0 00000000" " 48 c7 c0 14000000" " 49 c7 c0 01000000"))

    def test_ring3_and_kernel_images_keep_the_old_short_constants(self) -> None:
        source = ('<kernel arch="x86_64"><onboot>'
                  '<let name="v" type="u64" value="20"/>'
                  '<print value="v"/><halt/></onboot></kernel>')
        old_form = bytes.fromhex("48 c7 c0 14000000")  # MOV RAX, 20
        compact = bytes.fromhex("6a 14 58")
        user = compile_user_source(source)
        self.assertIn(old_form, user.code)
        self.assertNotIn(compact, user.code)
        kernel = compile_kernel_source(source)
        self.assertIn(old_form, kernel.text)
        self.assertNotIn(compact, kernel.text)
        linux = compile_source(source)
        self.assertIn(compact, linux.text)
        self.assertNotIn(old_form, linux.text)

    def test_cmp_and_branch_keep_the_push_pop_pair_between_them(self) -> None:
        # CMP sets the flags, PUSH imm8/POP r64 leave them untouched, and the
        # following JE still jumps on the CMP result (relaxed to rel8).
        asm = _Assembler(compact_frame=True, compact_immediates=True,
                         relax_branches=True)
        taken = asm.label()
        asm.cmp_ri32(RAX, 5)
        asm.mov_ri(RAX, 7)             # PUSH 7; POP RAX, no flags
        asm.jcc(0x4, taken)            # JE taken
        asm.mov_ri(RAX, 0)
        asm.bind(taken)
        asm.ret()
        asm.relax_branches()
        asm.patch(0, [])
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            "48 83 f8 05" " 6a 07 58" " 74 03" " 6a 00 58" " c3"))


class PrintDigitStepTests(unittest.TestCase):
    def test_print_helpers_use_one_imul_and_one_lea_per_digit(self) -> None:
        image = compile_source(native_program('<print value="12345"/>'))
        # XCHG rax, rdx (N2.65) ; IMUL rdx, rax, -10 ; LEA rcx, [rcx + rdx + 0x30]
        self.assertIn(bytes.fromhex("48 92"), image.text)
        self.assertIn(bytes.fromhex("48 6b d0 f6"), image.text)
        self.assertIn(bytes.fromhex("48 8d 4c 11 30"), image.text)
        self.assertIn(bytes.fromhex("88 0e"), image.text)
        self.assertNotIn(bytes.fromhex("44 88 0e"), image.text)

    def test_stderr_print_helper_takes_the_same_step(self) -> None:
        image = compile_source(native_program(
            '<print value="99" stream="stderr"/>'))
        self.assertIn(bytes.fromhex("48 92"), image.text)
        self.assertIn(bytes.fromhex("48 6b d0 f6"), image.text)
        self.assertIn(bytes.fromhex("48 8d 4c 11 30"), image.text)

    def test_raw_and_signed_print_helpers_take_the_same_step(self) -> None:
        for body in ('<print value="7" newline="false"/>',
                     '<let name="s" type="i64" value="-123"/>'
                     '<print value="s"/>',
                     '<let name="s" type="i64" value="-9"/>'
                     '<print value="s" stream="stderr"/>'):
            with self.subTest(body=body):
                image = compile_source(native_program(body))
                self.assertIn(bytes.fromhex("48 92"), image.text)
                self.assertIn(bytes.fromhex("48 6b d0 f6"), image.text)
                self.assertIn(bytes.fromhex("48 8d 4c 11 30"), image.text)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class SmallImmediateExecutionTests(unittest.TestCase):
    def test_print_boundaries_and_wraparound_values_match_python(self) -> None:
        values = (0, 1, 7, 9, 10, 11, 99, 100, 127, 128, 255, 999,
                  12345, 2 ** 32 - 1, 2 ** 32, 10 ** 12, MASK)
        body = "".join(f'<print value="{value}"/>' for value in values)
        source = native_program(body)
        expected = "".join(f"{value}\n" for value in values).encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-n264-print-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_negative_signed_print_values_match_python(self) -> None:
        values = (-1, -9, -10, -99, -128, -12345, -(1 << 31), -(1 << 63))
        body = "".join(
            f'<let name="s{i}" type="i64" value="{value}"/><print value="s{i}"/>'
            for i, value in enumerate(values))
        source = native_program(body)
        expected = "".join(f"{value}\n" for value in values).encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-n264-signed-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_small_constants_flow_through_loops_and_comparisons(self) -> None:
        source = native_program(
            '<let name="sum" type="u64" value="0"/>'
            '<for name="i" from="0" to="127">'
            '<if test="i == 5"><set name="sum" value="sum + 1"/></if>'
            '<if test="i == 127"><set name="sum" value="sum + 2"/></if>'
            '<set name="sum" value="sum + i"/>'
            '</for>'
            '<let name="big" type="u64" value="128"/>'
            '<print value="sum"/>'
            '<print value="big"/>')
        expected_sum = sum(range(128)) + 3
        expected = f"{expected_sum}\n128\n".encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-n264-loop-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

if __name__ == "__main__":
    unittest.main()
