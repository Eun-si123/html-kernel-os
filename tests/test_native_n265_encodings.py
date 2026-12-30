"""N2.65: byte-width TEST, small immediate slot/BSS stores via PUSH/POP, and
the print digit step's accumulator XCHG.

All four pieces stay behind the Linux ``_optimize_operands`` gate (the
assembler's ``_compact_immediates`` / codegen gates), so Ring3 and kernel
emission keeps every byte:

* ``TEST r/m64, imm32`` with a mask in ``0..255`` becomes ``TEST r/m8, imm8``
  (``TEST AL, imm8`` for RAX).  The mask has no bit above bit 7, so ZF is the
  same ``(operand & mask) == 0`` question; every caller reads only ZF.
* A small literal store into a frame slot is ``PUSH imm8; POP qword [rbp+disp]``
  (5 B for a disp8 slot instead of the 8-byte ``REX.W C7 /0`` form).
* The failed-write .bss marker is ``PUSH imm8; POP qword [RIP+disp32]`` (8 B
  instead of 11 B), and the entry exit path reads that 0/1 word with a 32-bit
  load (6 B instead of 7 B).
* The decimal print helpers swap the quotient into RAX with the 2-byte
  accumulator ``XCHG RAX, RDX`` and multiply from RAX (``IMUL rdx, rax, -10``),
  one byte shorter per digit than ``MOV rax, rdx`` + ``IMUL rdx, rdx, -10``.

Each execution test compares real process output with a Python model.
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
    RAX, RCX, RDX, RDI, R8, R12, _Assembler, compile_kernel_source,
    compile_source, compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


def native_program(body: str) -> str:
    return f"<program><main>{body}</main></program>"


def encoded(action, *, compact: bool = True) -> bytes:
    asm = _Assembler(compact_frame=compact, compact_immediates=compact,
                     relax_branches=compact)
    action(asm)
    return bytes(asm.code)


def run_native(source: str, work: Path, *, stdout=None, stdin=b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    compile_source(source).write(binary)
    if stdout is not None:
        return subprocess.run([str(binary)], stdout=stdout, stderr=subprocess.PIPE,
                              timeout=30, check=False, input=stdin)
    return subprocess.run([str(binary)], capture_output=True, timeout=30,
                          check=False, input=stdin)


class ByteTestImmediateTests(unittest.TestCase):
    def test_small_masks_use_the_byte_form_for_rax_and_other_registers(self) -> None:
        cases = (
            (lambda a: a.test_imm(RAX, 1), "a8 01"),             # TEST AL, 1
            (lambda a: a.test_imm(RAX, 255), "a8 ff"),
            (lambda a: a.test_imm(RCX, 3), "f6 c1 03"),          # TEST CL, 3
            (lambda a: a.test_imm(RDI, 0x20), "40 f6 c7 20"),    # REX for DIL
            (lambda a: a.test_imm(R12, 1), "41 f6 c4 01"),       # REX.B for R12B
        )
        for action, hexbytes in cases:
            with self.subTest(hexbytes=hexbytes):
                self.assertEqual(encoded(action), bytes.fromhex(hexbytes))

    def test_boundaries_and_wider_masks_keep_the_64_bit_form(self) -> None:
        self.assertEqual(encoded(lambda a: a.test_imm(RAX, 256)),
                         bytes.fromhex("48 f7 c0 00010000"))
        self.assertEqual(encoded(lambda a: a.test_imm(RAX, -1)),
                         bytes.fromhex("48 f7 c0 ffffffff"))
        self.assertEqual(encoded(lambda a: a.test_imm(R12, 0x12345678)),
                         bytes.fromhex("49 f7 c4 78563412"))

    def test_without_the_gate_the_64_bit_form_is_kept(self) -> None:
        asm = _Assembler()
        asm.test_imm(RAX, 1)
        asm.test_imm(R12, 3)
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            "48 f7 c0 01000000" " 49 f7 c4 03000000"))

    def test_zero_and_128_masks_use_the_byte_form_too(self) -> None:
        # Value 0 is in range and still a valid TEST (ZF = 1); 128 too.
        self.assertEqual(encoded(lambda a: a.test_imm(RCX, 0)), bytes.fromhex("f6 c1 00"))
        self.assertEqual(encoded(lambda a: a.test_imm(RCX, 128)), bytes.fromhex("f6 c1 80"))


class SmallStoreEncodingTests(unittest.TestCase):
    def test_frame_slot_store_uses_push_pop_for_small_values(self) -> None:
        cases = (
            (-8, 123, "6a 7b 8f 45 f8"),        # PUSH 123; POP qword [rbp-8]
            (-8, -1, "6a ff 8f 45 f8"),
            (-8, 0, "6a 00 8f 45 f8"),
            (-8, 127, "6a 7f 8f 45 f8"),
            (-8, -128, "6a 80 8f 45 f8"),
            (-16, 3, "6a 03 8f 45 f0"),
            (-200, 5, "6a 05 8f 85 38ffffff"),  # disp32 slot: 2 + 6 B
        )
        for disp, value, hexbytes in cases:
            with self.subTest(disp=disp, value=value):
                self.assertEqual(
                    encoded(lambda a: a.mov_store_imm32(disp, value)),
                    bytes.fromhex(hexbytes))

    def test_out_of_range_frame_store_keeps_the_c7_form(self) -> None:
        self.assertEqual(encoded(lambda a: a.mov_store_imm32(-8, 128)),
                         bytes.fromhex("48 c7 45 f8 80000000"))
        self.assertEqual(encoded(lambda a: a.mov_store_imm32(-8, -129)),
                         bytes.fromhex("48 c7 45 f8 7fffffff"))
        self.assertEqual(encoded(lambda a: a.mov_store_imm32(-8, 2 ** 31 - 1)),
                         bytes.fromhex("48 c7 45 f8 ffffff7f"))

    def test_rip_bss_small_store_and_wide_fallback(self) -> None:
        self.assertEqual(encoded(lambda a: a.mov_store_rip_bss_imm32(1, 16)),
                         bytes.fromhex("6a 01 8f 05 00000000"))
        self.assertEqual(encoded(lambda a: a.mov_store_rip_bss_imm32(-1, 16)),
                         bytes.fromhex("6a ff 8f 05 00000000"))
        self.assertEqual(encoded(lambda a: a.mov_store_rip_bss_imm32(200, 16)),
                         bytes.fromhex("48 c7 05 00000000 c8000000"))

    def test_without_the_gate_the_c7_stores_are_kept(self) -> None:
        asm = _Assembler()
        asm.mov_store_imm32(-8, 123)
        asm.mov_store_rip_bss_imm32(1, 16)
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            "48 c7 85 f8ffffff 7b000000" " 48 c7 05 00000000 01000000"))


class AccumulatorXchgTests(unittest.TestCase):
    def test_rax_pairs_use_the_two_byte_accumulator_form(self) -> None:
        self.assertEqual(encoded(lambda a: a.xchg_rr(RAX, RDX), compact=False),
                         bytes.fromhex("48 92"))
        self.assertEqual(encoded(lambda a: a.xchg_rr(RDX, RAX), compact=False),
                         bytes.fromhex("48 92"))
        self.assertEqual(encoded(lambda a: a.xchg_rr(RAX, R12), compact=False),
                         bytes.fromhex("49 94"))
        self.assertEqual(encoded(lambda a: a.xchg_rr(RAX, RAX), compact=False),
                         bytes.fromhex("48 90"))

    def test_other_pairs_keep_the_87_form(self) -> None:
        self.assertEqual(encoded(lambda a: a.xchg_rr(RDI, RDX), compact=False),
                         bytes.fromhex("48 87 d7"))
        self.assertEqual(encoded(lambda a: a.xchg_rr(R8, RDX), compact=False),
                         bytes.fromhex("49 87 d0"))


class N265CompilerEncodingTests(unittest.TestCase):
    def test_linux_emits_the_byte_test_and_small_slot_store(self) -> None:
        masked = compile_source(native_program(
            '<let name="v" type="u64" value="6"/>'
            '<repeat times="3"><if test="(v &amp; 1) == 0"><print value="v"/></if></repeat>'))
        self.assertIn(bytes.fromhex("41 f6 c4 01"), masked.text)  # TEST R12B, 1
        self.assertNotIn(bytes.fromhex("49 f7 c4 01000000"), masked.text)
        stored = compile_source(native_program(
            '<array name="a" type="u64" length="4"/>'
            '<store name="a" index="3" value="123"/><print value="a[2]"/>'))
        self.assertIn(bytes.fromhex("6a 7b 8f 45 f8"), stored.text)
        self.assertNotIn(bytes.fromhex("48 c7 45 f8 7b000000"), stored.text)

    def test_ring3_and_kernel_images_keep_the_old_encodings(self) -> None:
        source = ('<kernel arch="x86_64"><onboot>'
                  '<array name="a" type="u64" length="4"/>'
                  '<store name="a" index="3" value="123"/>'
                  '<let name="v" type="u64" value="6"/>'
                  '<if test="(v &amp; 1) == 0"><print value="a[2]"/></if>'
                  '<print value="a[2]"/><halt/></onboot></kernel>')
        for label, blob in (("user", compile_user_source(source).code),
                            ("kernel", compile_kernel_source(source).text)):
            with self.subTest(target=label):
                self.assertNotIn(bytes.fromhex("6a 7b 8f 45"), blob)
                self.assertNotIn(bytes.fromhex("41 f6 c4 01"), blob)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class N265ExecutionTests(unittest.TestCase):
    def test_byte_test_matches_python_for_values_with_high_bits(self) -> None:
        # Masks 1..255 must ignore every bit above bit 7.  The values carry
        # high bits and every mask edge (0, 1, 3, 8, 15, 128, 255).
        values = (0, 1, 2, 3, 8, 15, 128, 255, 256, 257, 0xFF00,
                  0x100000001, 0xFFFFFFFFFFFFFF00, (1 << 64) - 1)
        masks = (1, 2, 3, 8, 15, 128, 255)
        lines = []
        for i, value in enumerate(values):
            lines.append(f'<let name="x{i}" type="u64" value="{value}"/>')
            for j, mask in enumerate(masks):
                lines.append(
                    f'<if test="(x{i} &amp; {mask}) == 0"><print value="{i * 10 + j}"/></if>')
                lines.append(
                    f'<if test="(x{i} &amp; {mask}) != 0"><print value="{1000 + i * 10 + j}"/></if>')
        source = native_program("".join(lines))
        expected_lines = []
        for i, value in enumerate(values):
            for j, mask in enumerate(masks):
                expected_lines.append(str(i * 10 + j) if (value & mask) == 0
                                      else str(1000 + i * 10 + j))
        expected = ("".join(line + "\n" for line in expected_lines)).encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-n265-mask-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    def test_small_and_wide_slot_stores_round_trip(self) -> None:
        values = (0, 1, 127, 128, 129, 255, 1000, -1, -128, -129,
                  -(1 << 31), (1 << 31))
        stores = "".join(
            f'<store name="a" index="{index}" value="{value}"/>'
            for index, value in enumerate(values))
        prints = "".join(f'<print value="a[{index}]"/>'
                         for index in range(len(values)))
        source = native_program(
            '<array name="a" type="i64" length="16"/>' + stores + prints)
        expected = "".join(f"{v}\n" for v in values).encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-n265-store-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    @unittest.skipUnless(Path("/dev/full").exists(), "needs /dev/full")
    def test_failed_stdout_write_exits_with_status_one(self) -> None:
        # flush_stdout / write_fd mark the 0/1 .bss word; the entry exit path
        # reads it with a 32-bit load (N2.65) and still exits 1.
        source = native_program('<print value="12345"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n265-full-") as directory:
            with open("/dev/full", "w") as full:
                observed = run_native(source, Path(directory), stdout=full)
        self.assertEqual(observed.returncode, 1)
        self.assertEqual(observed.stderr, b"")

    def test_input_error_and_nonfatal_paths_keep_their_behaviour(self) -> None:
        fatal = native_program('<input name="v" type="u64"/><print value="v"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n265-input-") as directory:
            observed = run_native(fatal, Path(directory), stdin=b"")
        self.assertEqual(observed.returncode, 67)
        self.assertEqual(observed.stdout, b"")
        self.assertIn(b"HTMLK_INPUT_ERROR", observed.stderr)

        flag = native_program(
            '<let name="ok" type="bool" value="false"/>'
            '<input name="v" type="u64" ok="ok"/>'
            '<if test="ok"><print value="v"/><else><print value="999"/></else></if>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n265-flag-") as directory:
            rejected = run_native(flag, Path(directory), stdin=b"not-a-number\n")
            accepted = run_native(flag, Path(directory), stdin=b"42\n")
        self.assertEqual((rejected.returncode, rejected.stdout, rejected.stderr),
                         (0, b"999\n", b""))
        self.assertEqual((accepted.returncode, accepted.stdout, accepted.stderr),
                         (0, b"42\n", b""))


if __name__ == "__main__":
    unittest.main()
