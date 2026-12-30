"""N2.63: MOVABS-only 64-bit literals as RIP-relative .data operands.

On the Linux optimize path a literal below ``-2**31`` or at/above ``2**32``
has no immediate form shorter than the ten-byte MOVABS. Entry and runtime
helper code now name its pooled .data word directly: a seven-byte
``MOV reg, [RIP + disp32]`` for a load, a seven-byte ALU/CMP memory operand,
or an eight-byte IMUL. A language ``<function>`` body keeps MOVABS because the
compute-kernel extraction (``benchmark_compute.function_bytes``) accepts no
data fixup inside its function region. Ring3 and kernel emission stays behind
the same ``_optimize_operands`` gate and is byte-identical.

Every execution case compares the real process output (or fault exit/status)
with the exact integer value computed by Python.
"""
from __future__ import annotations

from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.ir import lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    RAX, RBX, RCX, RDX, RDI, RSI, R8, R12, _ALU_RM, _Assembler, _CodeGen,
    _make_frame, _rip_literal, compile_kernel_source, compile_source,
    compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK = (1 << 64) - 1
WIDE = 13787848793156543929  # the splitmix64 mixing constant, > 2**32
WIDE2 = 10723151780598845931
I64_WIDE = 9223372036854775807
I64_MIN = -9223372036854775808


def native_program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def encoded(action, *, compact: bool = True) -> bytes:
    asm = _Assembler(compact_frame=compact, compact_immediates=compact,
                     relax_branches=compact)
    action(asm)
    return bytes(asm.code)


def run_native(source: str, work: Path, argv: tuple[str, ...] = (),
               stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    compile_source(source).write(binary)
    return subprocess.run([str(binary), *argv], input=stdin, capture_output=True,
                          timeout=30, check=False)


class RipLiteralSelectionTests(unittest.TestCase):
    def test_only_literals_whose_immediate_is_movabs_qualify(self) -> None:
        qualified = (-2 ** 31 - 1, 2 ** 32, 1 << 32, WIDE, 1 << 63, (1 << 64) - 1)
        immediate = (-2 ** 31, -1, 0, 1, 2 ** 31 - 1, 2 ** 31, 2 ** 32 - 1)
        for value in qualified:
            with self.subTest(value=value):
                self.assertTrue(_rip_literal(value))
                self.assertEqual(len(encoded(
                    lambda a: a.mov_ri(RAX, value), compact=True)), 10)
        for value in immediate:
            with self.subTest(value=value):
                self.assertFalse(_rip_literal(value))
                self.assertLess(len(encoded(
                    lambda a: a.mov_ri(RAX, value), compact=True)), 10)


class RipOperandEncodingTests(unittest.TestCase):
    def test_alu_r64_rip_encodings(self) -> None:
        cases = (
            (0x03, RBX, "48031d00000000"),   # add rbx, [rip+0]
            (0x0B, RAX, "480b0500000000"),   # or  rax, [rip+0]
            (0x23, R12, "4c232500000000"),   # and r12, [rip+0]
            (0x2B, RSI, "482b3500000000"),   # sub rsi, [rip+0]
            (0x33, R8, "4c330500000000"),    # xor r8,  [rip+0]
            (0x3B, RDI, "483b3d00000000"),   # cmp rdi, [rip+0]
        )
        for opcode, reg, expected in cases:
            with self.subTest(opcode=hex(opcode), reg=reg):
                self.assertEqual(encoded(lambda a: a.alu_r64_rip(opcode, reg, 0)),
                                 bytes.fromhex(expected))

    def test_imul_and_load_encodings(self) -> None:
        self.assertEqual(encoded(lambda a: a.imul_r64_rip(RAX, 0)),
                         bytes.fromhex("480faf0500000000"))
        self.assertEqual(encoded(lambda a: a.imul_r64_rip(RDX, 0)),
                         bytes.fromhex("480faf1500000000"))
        self.assertEqual(encoded(lambda a: a.mov_load_rip_data(R12, 0)),
                         bytes.fromhex("4c8b2500000000"))

    def test_rip_operand_displacement_is_resolved_against_data(self) -> None:
        asm = _Assembler(compact_frame=True, compact_immediates=True,
                         relax_branches=True)
        asm.alu_r64_rip(_ALU_RM["add"], RAX, 1, 0)
        # text at 0x401000, disp32 field at 0x401002 (next IP 0x401006),
        # data blob 1 at 0x402000.
        asm.patch(0x400000, [0x401000, 0x402000], text_offset=0)
        # disp32 field starts at offset 3; data blob 1 sits at 0x402000.
        self.assertEqual(bytes(asm.code),
                         b"\x48\x03\x05" + struct.pack("<i", 0x402000 - 7))


@unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
class RipLiteralExecutionTests(unittest.TestCase):
    def test_entry_wide_add_and_xor_use_one_data_word_and_no_movabs(self) -> None:
        source = native_program(
            '<let name="a" type="u64" value="7"/>'
            f'<let name="b" type="u64" value="a + {WIDE}"/>'
            f'<let name="c" type="u64" value="b ^ {WIDE}"/>'
            '<print value="b"/><print value="c"/>')
        image = compile_source(source)
        expected = (f"{(7 + WIDE) & MASK}\n{(7 + WIDE) & MASK ^ WIDE}\n").encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-n263-add-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))
        self.assertEqual(image.data.count(struct.pack("<Q", WIDE)), 1)
        self.assertNotIn(encoded(lambda a: a.mov_ri(RCX, WIDE)), image.text)
        self.assertNotIn(encoded(lambda a: a.mov_ri(RAX, WIDE)), image.text)

    def test_entry_wide_mul_sub_and_signed_wrap_match_python(self) -> None:
        cases = (
            ("u64", "0", WIDE, "mul", 0),
            ("u64", "1", WIDE, "mul", WIDE),
            ("u64", str(WIDE), WIDE, "mul", (WIDE * WIDE) & MASK),
            ("u64", "0", WIDE, "sub", (-WIDE) & MASK),
            ("i64", "-1", I64_WIDE, "mul", (-I64_WIDE) & MASK),
            ("i64", "-1", I64_WIDE, "sub", (-1 - I64_WIDE) & MASK),
        )
        ops = {"mul": "*", "sub": "-"}
        for kind, start, wide, op, raw in cases:
            with self.subTest(kind=kind, start=start, op=op):
                source = native_program(
                    f'<let name="v" type="{kind}" value="{start}"/>'
                    f'<set name="v" value="v {ops[op]} {wide}"/>'
                    '<print value="v"/>')
                with tempfile.TemporaryDirectory(prefix="htmlk-n263-arith-") as directory:
                    observed = run_native(source, Path(directory))
                signed = raw - (1 << 64) if kind == "i64" and raw >= 1 << 63 else raw
                self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                                 (0, f"{signed}\n".encode(), b""))
                self.assertNotIn(encoded(lambda a: a.mov_ri(RCX, wide)),
                                 compile_source(source).text)

    def test_compare_with_wide_literal_matches_at_both_boundaries(self) -> None:
        values = (WIDE - 1, WIDE, WIDE + 1, (1 << 64) - 1)
        source = native_program(
            '<array name="vals" type="u64" values="'
            + ", ".join(str(v) for v in values) + '"/>'
            '<for name="j" from="0" to="3">'
            '<let name="x" type="u64" value="vals[j]"/>'
            f'<if test="x &lt; {WIDE}"><print>lt</print>'
            '<else><print>ge</print></else></if>'
            '</for>')
        expected = "".join("lt\n" if v < WIDE else "ge\n" for v in values).encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-n263-cmp-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))
        image = compile_source(source)
        self.assertEqual(image.data.count(struct.pack("<Q", WIDE)), 1)

    def test_signed_compare_and_negative_wide_literal(self) -> None:
        source = native_program(
            '<array name="vals" type="i64" values="-9223372036854775807, '
            f'{I64_MIN}, {I64_WIDE}"/>'
            '<for name="j" from="0" to="2">'
            '<let name="x" type="i64" value="vals[j]"/>'
            f'<if test="x &lt; {I64_MIN + 1}"><print>min</print>'
            '<else><print>other</print></else></if>'
            '</for>'
            f'<let name="c" type="i64" value="{I64_MIN} - {I64_WIDE}"/>'
            '<print value="c"/>')
        c = (I64_MIN - I64_WIDE) & MASK
        c = c - (1 << 64) if c >= 1 << 63 else c
        with tempfile.TemporaryDirectory(prefix="htmlk-n263-signed-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, f"other\nmin\nother\n{c}\n".encode(), b""))

    def test_entry_constant_home_loads_from_data_once(self) -> None:
        source = native_program(
            '<let name="v" type="u64" value="3"/>'
            f'<repeat times="4"><set name="v" value="v * {WIDE}"/></repeat>'
            '<print value="v"/>')
        gen = _CodeGen(lower(source, target="linux"))
        gen.run()
        frame = _make_frame(gen.program.entry, register_locals=True)
        self.assertIn(WIDE, frame.constants)
        home = frame.constants[WIDE]
        entry = gen.asm.code[:gen.entry_size]
        data_index = gen._wide_const(WIDE)
        self.assertEqual(entry.count(encoded(
            lambda a: a.mov_load_rip_data(home, data_index))), 1)
        self.assertNotIn(encoded(lambda a: a.mov_ri(home, WIDE)), entry)
        expected = 3
        for _ in range(4):
            expected = (expected * WIDE) & MASK
        with tempfile.TemporaryDirectory(prefix="htmlk-n263-home-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, f"{expected}\n".encode(), b""))

    def test_function_body_keeps_movabs_and_adds_no_data_word(self) -> None:
        fn = ('<function name="f" params="x:u64" returns="u64">'
              '<let name="low" type="u64" value="x &amp; 1"/>'
              f'<if test="low == 1"><return value="x ^ {WIDE}"/></if>'
              '<return value="x"/></function>')
        source = native_program('<print value="f(20261213)"/>', fn)
        image = compile_source(source)
        self.assertIn(encoded(lambda a: a.mov_ri(RCX, WIDE)), image.text)
        self.assertNotIn(struct.pack("<Q", WIDE), image.data)
        with tempfile.TemporaryDirectory(prefix="htmlk-n263-fn-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, f"{20261213 ^ WIDE}\n".encode(), b""))

    def test_input_helper_bounds_compare_through_data_words(self) -> None:
        signed = native_program(
            '<input name="v" type="i64" arg="1"/><print value="v"/>')
        cases = (
            ("9223372036854775807", 0, b"9223372036854775807\n", b""),
            ("-9223372036854775808", 0, b"-9223372036854775808\n", b""),
            ("9223372036854775808", 67, b"", b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"),
            ("-9223372036854775809", 67, b"", b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-n263-in-") as directory:
            for argument, code, stdout, stderr in cases:
                with self.subTest(argument=argument):
                    observed = run_native(signed, Path(directory), (argument,))
                    self.assertEqual((observed.returncode, observed.stdout,
                                      observed.stderr), (code, stdout, stderr))
        image = compile_source(signed)
        self.assertNotIn(encoded(lambda a: a.mov_ri(
            RAX, 9223372036854775807)), image.text)
        self.assertIn(struct.pack("<Q", 9223372036854775807), image.data)
        self.assertIn(struct.pack("<Q", 9223372036854775808), image.data)

        unsigned = native_program(
            '<input name="v" type="u64" arg="1"/><print value="v"/>')
        ok_cases = (
            ("0", 0, b"0\n", b""),
            ("18446744073709551615", 0, b"18446744073709551615\n", b""),
            ("18446744073709551616", 67, b"", b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-n263-in-u-") as directory:
            for argument, code, stdout, stderr in ok_cases:
                with self.subTest(kind="u64", argument=argument):
                    observed = run_native(unsigned, Path(directory), (argument,))
                    self.assertEqual((observed.returncode, observed.stdout,
                                      observed.stderr), (code, stdout, stderr))
        self.assertIn(struct.pack("<Q", 1844674407370955161),
                      compile_source(unsigned).data)

    def test_ring3_and_kernel_keep_movabs(self) -> None:
        source = ('<kernel arch="x86_64"><onboot>'
                  f'<let name="v" type="u64" value="{WIDE}"/>'
                  '<print value="v"/><halt/></onboot></kernel>')
        user = compile_user_source(source)
        self.assertIn(encoded(lambda a: a.mov_ri(RAX, WIDE), compact=False),
                      user.code)
        self.assertNotIn(encoded(lambda a: a.mov_load_rip_data(RAX, 0),
                                 compact=False), user.code)
        kernel = compile_kernel_source(source)
        self.assertIn(encoded(lambda a: a.mov_ri(RAX, WIDE), compact=False),
                      kernel.text)
        for target, flags in (("ring3", {"ring3": True}),
                              ("kernel", {"kernel": True})):
            with self.subTest(target=target):
                gen = _CodeGen(lower(native_program(
                    f'<let name="v" type="u64" value="{WIDE}"/><print value="v"/>'),
                    target="linux"), **flags)
                self.assertFalse(gen._allow_rip_literal())


if __name__ == "__main__":
    unittest.main()
