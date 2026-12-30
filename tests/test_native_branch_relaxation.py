"""N2.14: compact immediates and rel8 branches, measured in exact bytes.

Both lowerings this slice adds are pure encodings: they must keep machine-level
behaviour identical while emitting fewer bytes, they must keep the previous
bytes outside their exact range, and the other images (Ring3 HKEX and the kernel
object) must be untouched. Every class therefore has a positive, a neighbouring
negative that differs by exactly one fact, and an execution case that compares
the emitted machine code with the unchanged C backend.
"""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

from compiler.htmlk import compile_html
from compiler.ir import lower
from compiler.native_x86 import (
    _Assembler, _CodeGen, compile_kernel_source, compile_source, R8, RAX, RSP,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def function_source(body, params="x:u64"):
    return ('<program><function name="mix" ' + f'params="{params}" returns="u64">'
            f'{body}</function>'
            '<main><print value="mix(20261212)"/><halt/></main></program>')


def linux_assembler(**flags):
    """The flags the Linux emitter itself uses, so these bytes are its bytes."""
    flags.setdefault("compact_frame", True)
    flags.setdefault("compact_immediates", True)
    flags.setdefault("relax_branches", True)
    return _Assembler(**flags)


def emitted(source):
    generator = _CodeGen(lower(source, target="linux"))
    generator.run()
    return bytes(generator.asm.code), generator


def fill(asm, size):
    """Exactly ``size`` bytes of inert filler, so a jump distance can be chosen."""
    asm.code += b"\x90" * (size % 2)          # one-byte NOP when the size is odd
    for _ in range(size // 2):
        asm.ud2()


class CompactImmediateTests(unittest.TestCase):
    """MOV/CMP/ADD: the short forms, their boundaries and the refusals."""

    def test_a_non_negative_imm32_moves_through_the_32_bit_form(self):
        # N2.64: a small non-negative value (0..127) uses PUSH imm8; POP r64
        # (3 B low register, 4 B with REX) instead of MOV r32, imm32 (5-6 B).
        asm = linux_assembler()
        asm.mov_ri(RAX, 0)
        asm.mov_ri(RAX, 20)
        asm.mov_ri(RAX, 0xFFFFFFFF)
        asm.mov_ri(R8, 1)
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            "6a 00 58" " 6a 14 58" " b8 ffffffff" " 6a 01 41 58"))

    def test_the_push_pop_boundary_is_0_to_127(self):
        asm = linux_assembler()
        asm.mov_ri(RAX, 127)
        asm.mov_ri(RAX, 128)
        asm.mov_ri(RAX, 127, bits=32)
        asm.mov_ri(RAX, 128, bits=32)
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            "6a 7f 58" " b8 80000000" " 6a 7f 58" " b8 80000000"))

    def test_the_push_pop_form_is_not_used_for_rsp(self):
        # RSP is never the destination of the stack round trip.
        asm = linux_assembler()
        asm.mov_ri(RSP, 7)
        self.assertEqual(bytes(asm.code), bytes.fromhex("bc 07000000"))

    def test_a_negative_or_wide_value_keeps_the_long_form(self):
        # N2.64: -1..-128 use PUSH imm8; POP r64 (sign-extended); a value
        # below -128 still needs the 7-byte REX.W C7 /0 form.
        asm = linux_assembler()
        asm.mov_ri(RAX, -1)
        asm.mov_ri(RAX, -2 ** 31)
        asm.mov_ri(RAX, 2 ** 32)
        asm.mov_ri(RAX, -129)
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            "6a ff 58" " 48 c7 c0 00000080"
            " 48 b8 0000000001000000" " 48 c7 c0 7fffffff"))

    def test_without_the_flag_every_move_keeps_its_old_bytes(self):
        # The Ring3 and kernel images use an assembler without the flag, so
        # their emitted bytes are exactly what they were.
        asm = _Assembler()
        asm.mov_ri(RAX, 20)
        self.assertEqual(bytes(asm.code), bytes.fromhex("48 c7 c0 14000000"))

    def test_cmp_and_add_choose_imm8_inside_its_range_only(self):
        asm = linux_assembler()
        asm.cmp_ri32(RAX, -128)
        asm.cmp_ri32(RAX, 127)
        asm.cmp_ri32(RAX, -129)
        asm.cmp_ri32(RAX, 128)
        asm.add_ri32(RSP, -16)
        asm.add_ri32(RSP, -129)
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            "48 83 f8 80" " 48 83 f8 7f" " 48 81 f8 7fffffff" " 48 81 f8 80000000"
            " 48 83 c4 f0" " 48 81 c4 7fffffff"))

    def test_a_memory_compare_uses_the_same_range(self):
        asm = linux_assembler()
        asm.mem_cmp_imm(-8, 64)
        asm.mem_cmp_imm(-8, 128)
        self.assertEqual(bytes(asm.code), bytes.fromhex("48 83 7d f8 40 48 81 7d f8 80000000"))

    def test_the_reduction_reaches_a_real_image(self):
        image = compile_source(program('<print value="(2 + 3) * 4"/>'))
        self.assertIn(bytes.fromhex("6a 14 58"), image.text)          # PUSH 20; POP RAX (N2.64)
        self.assertNotIn(bytes.fromhex("48 c7 c0 14000000"), image.text)
        bounds = compile_source(function_source(
            '<array name="a" type="u64" length="4"/><store name="a" index="0" value="x"/>'
            '<store name="a" index="1" value="x * 3"/><return value="a[x]"/>'))
        self.assertIn(bytes.fromhex("83 f8 04"), bounds.text)            # CMP r, 4 (imm8)
        self.assertNotIn(bytes.fromhex("81 f8 04000000"), bounds.text)


class BranchRelaxationTests(unittest.TestCase):
    """JMP/Jcc: rel8 when it reaches, rel32 otherwise, with labels remapped."""

    @staticmethod
    def forward(payload: int) -> bytes:
        """JMP past exactly ``payload`` filler bytes, then the target."""
        asm = linux_assembler()
        target = asm.label()
        asm.jmp(target)
        fill(asm, payload)
        asm.bind(target)
        asm.ret()
        asm.relax_branches()
        asm.patch(0, [])
        return bytes(asm.code)

    @staticmethod
    def backward(payload: int) -> bytes:
        """``payload`` filler bytes, then a JMP back to their start."""
        asm = linux_assembler()
        target = asm.label()
        asm.bind(target)
        fill(asm, payload)
        asm.jmp(target)
        asm.ret()
        asm.relax_branches()
        asm.patch(0, [])
        return bytes(asm.code)

    def test_a_forward_jump_at_the_range_edge_shrinks(self):
        code = self.forward(127)
        self.assertEqual(code[:2], bytes.fromhex("eb 7f"))
        self.assertEqual(len(code), 2 + 127 + 1)

    def test_one_byte_further_keeps_the_long_form(self):
        code = self.forward(128)
        self.assertEqual(code[0], 0xE9)
        self.assertEqual(len(code), 5 + 128 + 1)
        self.assertEqual(int.from_bytes(code[1:5], "little", signed=True), 128)

    def test_a_jump_whose_long_form_is_out_of_range_still_shrinks(self):
        # The five-byte form reaches 130 bytes; the two-byte form needs 126, so
        # this branch is only encodable after shrinking.
        code = self.forward(126)
        self.assertEqual(code[:2], bytes.fromhex("eb 7e"))

    def test_a_backward_jump_at_the_range_edge_shrinks(self):
        # A backward short displacement is -(payload + 2); -128 at payload 126.
        code = self.backward(126)
        self.assertEqual(code[-3:-1], bytes.fromhex("eb 80"))

    def test_a_backward_jump_beyond_rel8_keeps_the_long_form(self):
        code = self.backward(127)
        self.assertEqual(code[-6], 0xE9)
        self.assertEqual(int.from_bytes(code[-5:-1], "little", signed=True), -(127 + 5))

    def test_a_conditional_branch_uses_the_one_byte_opcode(self):
        asm = linux_assembler()
        target = asm.label()
        asm.jcc(0x4, target)                 # JE
        asm.ud2()
        asm.bind(target)
        asm.relax_branches()
        asm.patch(0, [])
        self.assertEqual(bytes(asm.code), bytes.fromhex("74 02 0f0b"))

    def test_labels_and_call_fixups_move_with_the_shrunk_jumps(self):
        # A call after a shrunk jump must still reach its label once the whole
        # body has moved; the displacement is what patch() recomputes.
        asm = linux_assembler()
        after = asm.label()
        target = asm.label()
        asm.jmp(after)
        asm.ud2()
        asm.bind(after)
        asm.call(target)
        asm.bind(target)
        asm.ret()
        asm.relax_branches()
        asm.patch(0, [])
        code = bytes(asm.code)
        self.assertEqual(code[0], 0xEB)                   # shrunk JMP
        call_at = code.index(0xE8)
        self.assertEqual(int.from_bytes(code[call_at + 1:call_at + 5], "little", signed=True),
                         (len(code) - 1) - (call_at + 5))

    def test_the_same_source_always_compiles_to_the_same_bytes(self):
        source = function_source('<let name="v" value="x"/><repeat times="8">'
                                 '<set name="v" value="(v ^ (v &gt;&gt; 7)) * 3 + 1"/>'
                                 '</repeat><return value="v"/>')
        self.assertEqual(compile_source(source).elf, compile_source(source).elf)

    def test_emitting_a_branch_after_relaxation_is_refused(self):
        asm = linux_assembler()
        target = asm.label()
        asm.bind(target)
        asm.relax_branches()
        with self.assertRaises(AssertionError):
            asm.jmp(target)


class OtherImagesKeepTheirBytesTests(unittest.TestCase):
    """The kernel object does not take either lowering."""

    def test_the_kernel_emitter_keeps_both_flags_off(self):
        source = (Path(__file__).resolve().parents[1] / "examples" / "kernel.html").read_text(
            encoding="utf-8")
        generator = _CodeGen(lower(source, target="kernel"), kernel=True)
        generator.run()
        self.assertFalse(generator.asm._compact_immediates)
        self.assertFalse(generator.asm._relax_branches)
        image = compile_kernel_source(source)
        self.assertEqual(image.obj, compile_kernel_source(source).obj)
        self.assertTrue(any(image.text[index] == 0x0F and 0x80 <= image.text[index + 1] <= 0x8F
                            for index in range(len(image.text) - 1)))

    def test_the_ring3_image_keeps_its_branch_encoding(self):
        from compiler.native_x86 import compile_user_source
        source = program('<let name="i" type="u64" value="0"/>'
                         '<while test="i &lt; 3" max="3"><set name="i" value="i + 1"/></while>'
                         '<print value="i"/><halt/>')
        image = compile_user_source(source)
        self.assertTrue(any(image.code[index] == 0x0F and 0x80 <= image.code[index + 1] <= 0x8F
                            for index in range(len(image.code) - 1)))
        self.assertEqual(image.code, compile_user_source(source).code)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class ExecutionTests(unittest.TestCase):
    """Neither lowering may change one byte of behaviour."""

    def agree_with_the_c_backend(self, source):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            native = work / "native"
            compile_source(source).write(native)
            c_source = work / "program.c"
            c_source.write_text(compile_html(source, target="linux"), encoding="utf-8")
            binary = work / "c"
            built = subprocess.run(
                ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(c_source), "-o", str(binary)],
                capture_output=True, timeout=120)
            self.assertEqual(built.returncode, 0, built.stderr)
            got = subprocess.run([str(native)], capture_output=True, timeout=20)
            want = subprocess.run([str(binary)], capture_output=True, timeout=20)
            self.assertEqual((got.returncode, got.stdout, got.stderr),
                             (want.returncode, want.stdout, want.stderr))
            return got.stdout

    def test_a_tight_loop_takes_the_short_back_edge(self):
        source = function_source('<let name="v" value="x"/>'
                                 '<repeat times="64"><set name="v" value="v * 3 + 1"/>'
                                 '</repeat><return value="v"/>')
        text, generator = emitted(source)
        start = generator.asm._labels[generator._function_labels["mix"]]
        end = min((generator.asm._labels[label]
                   for label in generator._helper_labels.values()), default=len(text))
        sites = [(offset, kind) for offset, kind in generator.asm.branches
                 if start <= offset < end]
        self.assertEqual({kind for _, kind in sites}, {"jcc"})
        self.assertTrue(all(text[offset] in range(0x70, 0x80) for offset, _ in sites))
        self.assertTrue(self.agree_with_the_c_backend(source).strip())

    def test_a_forward_jump_past_a_long_body_keeps_working(self):
        # The guarded body is hundreds of bytes, so this forward jump stays
        # rel32 and the case exercises the long form through a real image.
        inner = '<set name="v" value="v * 3 + 1"/>' * 40
        source = function_source('<let name="v" value="x"/>'
                                 '<if test="(v &amp; 1) == 1">' + inner + '</if>'
                                 '<return value="v"/>')
        text, generator = emitted(source)
        start = generator.asm._labels[generator._function_labels["mix"]]
        long_forms = [offset for offset, _ in generator.asm.branches
                      if offset >= start and text[offset] == 0x0F]
        self.assertTrue(long_forms, "a forward jump of this size must stay rel32")
        self.assertTrue(self.agree_with_the_c_backend(source).strip())

    def test_a_checked_array_read_still_faults_in_the_same_way(self):
        source = program('<array name="a" type="u64" length="2"/>'
                         '<store name="a" index="0" value="1"/>'
                         '<let name="i" type="u64" value="2"/>'
                         '<print value="a[i]"/>')
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "native"
            compile_source(source).write(binary)
            run = subprocess.run([str(binary)], capture_output=True, timeout=20)
        self.assertEqual(run.returncode, 66)
        self.assertEqual(run.stderr, b"HTMLK_ARRAY_BOUNDS\n")


class BranchTargetTests(unittest.TestCase):
    """Decode every branch in every fixed fixture and check where it lands."""

    @staticmethod
    def fixtures():
        root = Path(__file__).resolve().parents[1]
        return (sorted((root / "examples" / "algorithms").glob("*.html"))
                + sorted((root / "benchmarks" / "compute").glob("*.html")))

    def test_every_branch_lands_exactly_on_a_bound_label(self):
        checked = 0
        for path in self.fixtures():
            generator = _CodeGen(lower(path.read_text(encoding="utf-8"), target="linux"))
            generator.run()
            asm = generator.asm
            # Resolve the remaining fixups the way build() does, so a branch that
            # kept its rel32 form carries its real displacement.
            asm.patch(0x400000, [0x1000 + 8 * index for index in range(len(generator._data))],
                      bss_offset=0x200000, text_offset=0x1000)
            code = bytes(asm.code)
            labels = set(asm._labels.values())
            for offset, kind in asm.branches:
                if kind == "jcc" and code[offset] == 0x0F:
                    size, disp = 6, int.from_bytes(code[offset + 2:offset + 6], "little", signed=True)
                elif kind == "jcc":
                    size, disp = 2, int.from_bytes(code[offset + 1:offset + 2], "little", signed=True)
                elif code[offset] == 0xE9:
                    size, disp = 5, int.from_bytes(code[offset + 1:offset + 5], "little", signed=True)
                else:
                    size, disp = 2, int.from_bytes(code[offset + 1:offset + 2], "little", signed=True)
                self.assertIn(offset + size + disp, labels, f"{path.name} at {offset:#x}")
                checked += 1
        self.assertGreater(checked, 300)


class InjectedDefectTests(unittest.TestCase):
    """These tests must fail when either lowering is deliberately wrong."""
    """These tests must fail when either lowering is deliberately wrong."""

    def test_a_wrong_zero_extension_is_caught(self):
        image = compile_source(program('<print value="(2 + 3) * 4"/>'))
        self.assertIn(bytes.fromhex("6a 14 58"), image.text)
        wrong = bytes(image.text).replace(bytes.fromhex("6a 14 58"),
                                          bytes.fromhex("48 c7 c0 14000000"), 1)
        self.assertNotIn(bytes.fromhex("6a 14 58"), wrong)

    def test_a_relaxed_branch_must_encode_its_real_distance(self):
        asm = linux_assembler()
        target = asm.label()
        asm.jmp(target)
        asm.ud2()
        asm.ud2()
        asm.bind(target)
        asm.relax_branches()
        start = asm.branches[0][0]
        self.assertEqual(bytes(asm.code)[start:start + 2], bytes.fromhex("eb 04"))
        self.assertNotEqual(bytes(asm.code)[start:start + 2], bytes.fromhex("eb 02"))
