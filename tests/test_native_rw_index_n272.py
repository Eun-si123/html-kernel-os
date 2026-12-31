"""N2.72: a computed-index read-modify-write of one static .bss word element.

``<store name="a" index="m / 64" value="a[m / 64] | (1 << (m % 64))"/>`` on a
static (.bss) word array is a read-modify-write of one element. Before N2.72
the store index and the matching load inside the value were each evaluated and
bounds-guarded: two index computations, two guards, two base LEAs, a PUSH/POP
of the index and a separate load plus OR. N2.72 evaluated and guarded the index
once, kept it in a reserved scratch register while the other operand was
lowered, and combined through one memory-operand ALU instruction followed by
the store. N2.75 tightened that encoding: the guard sits on the index scratch
itself, a leaf index expression is computed straight into that register (no
RAX copy), and the element is read-modify-written in place through absolute
SIB addressing (``OR [R10*8 + abs32], RAX``) with no base-register LEA and no
separate store. These tests pin the updated encoding and predicate, the gate
(the Linux-only ``_optimize_operands`` path; Ring3/kernel never emit it), and
the observable contract against the independent C backend: every commutative op
with the load on either side, subtraction with the load on the left, indexes
that are runtime-checked, statically proven, or out of range (fault marker and
exit status), a faulting or calling other operand, mismatching load indexes
that must keep the general path, i64 elements and small stack arrays.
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
from compiler.ir import (  # noqa: E402
    ArrayLoadIR, BinaryIR, BinaryOp, Binding, BoundsRule, CallIR,
    ConversionRule, ConvertIR, FaultRule, LiteralIR, OverflowRule, Pos, Type,
    UnaryIR, UnaryOp, VarIR,
)
from compiler.native_x86 import (  # noqa: E402
    RAX, RBP, RCX, RDI, R8, R10, R11, RSP, _Assembler, _pure_scalar_key,
    compile_kernel_source, compile_source, compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
LENGTH = 128
# CMP RAX, 128 / CMP R10, 128 (cmp_ri32 with a non-imm8 immediate). N2.75
# guards the scratch register directly when a leaf index is computed into it.
GUARD = bytes.fromhex("48 81 f8 80 00 00 00")
GUARD_INDEX = bytes.fromhex("49 81 fa 80 00 00 00")
# ADD/OR/AND/XOR [R10*8 + abs32], RAX — one read-modify-write instruction on
# the static .bss element with absolute SIB addressing (N2.75); the 4-byte
# .bss displacement follows the SIB byte.
MEM_ALU = {
    BinaryOp.ADD: bytes.fromhex("4a 01 04 d5"),  # ADD [R10*8 + abs32], RAX
    BinaryOp.OR: bytes.fromhex("4a 09 04 d5"),   # OR  [R10*8 + abs32], RAX
    BinaryOp.AND: bytes.fromhex("4a 21 04 d5"),  # AND [R10*8 + abs32], RAX
    BinaryOp.XOR: bytes.fromhex("4a 31 04 d5"),  # XOR [R10*8 + abs32], RAX
}
# The non-commutative SUB arm keeps its load/subtract/store shape with the
# same absolute SIB addressing.
ABS_LOAD = bytes.fromhex("4a 8b 04 d5")    # MOV RAX, [R10*8 + abs32]
ABS_STORE = bytes.fromhex("4a 89 04 d5")   # MOV [R10*8 + abs32], RAX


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


def rmw_loop(index: str, value: str, length: int = LENGTH,
             body_tail: str = "", loop: str = "i &lt; n") -> str:
    """Read-modify-write loop over a static array with an input-driven limit."""
    return program(
        f'<array name="a" type="u64" length="{length}"/>'
        '<input name="n" type="u64"/>'
        '<let name="i" type="u64" value="0"/>'
        f'<while test="{loop}">'
        f'<store name="a" index="{index}" value="{value}"/>'
        '<set name="i" value="i + 1"/>'
        '</while>'
        f'{body_tail}')


class PredicateAndEncodingTests(unittest.TestCase):
    def test_alu_r64_indexed_base_encodings(self):
        for op, expected in ((0x0B, "4a 0b 04 d1"), (0x03, "4a 03 04 d1"),
                             (0x2B, "4a 2b 04 d1"), (0x23, "4a 23 04 d1"),
                             (0x33, "4a 33 04 d1")):
            asm = _Assembler(compact_immediates=True)
            asm.alu_r64_indexed_base(op, RAX, RCX, R10)
            self.assertEqual(bytes(asm.code), bytes.fromhex(expected))
        # R8 index needs REX.X; RDI base stays a low register
        asm = _Assembler(compact_immediates=True)
        asm.alu_r64_indexed_base(0x0B, RAX, RDI, R8)
        self.assertEqual(bytes(asm.code), bytes.fromhex("4a 0b 04 c7"))
        for base, index in ((RBP, RAX), (RSP, RAX), (RDI, RSP)):
            bad = _Assembler(compact_immediates=True)
            with self.assertRaises(native_x86.NativeBackendError):
                bad.alu_r64_indexed_base(0x0B, RAX, base, index)

    def test_pure_scalar_key_ignores_positions_and_rejects_memory(self):
        binding = Binding(7, "m", Type.U64, 1, "local", Pos(1, 1))
        other = Binding(8, "j", Type.U64, 1, "local", Pos(1, 1))

        def index(pos: Pos, divisor: int = 64) -> BinaryIR:
            return BinaryIR(Type.U64, pos, BinaryOp.DIV,
                            VarIR(Type.U64, pos, binding),
                            LiteralIR(Type.U64, pos, divisor))

        self.assertEqual(_pure_scalar_key(index(Pos(3, 5))), _pure_scalar_key(index(Pos(9, 2))))
        self.assertNotEqual(_pure_scalar_key(index(Pos(3, 5))),
                            _pure_scalar_key(index(Pos(3, 5), 32)))
        shifted = BinaryIR(Type.U64, Pos(4, 1), BinaryOp.ADD,
                           VarIR(Type.U64, Pos(4, 1), other), index(Pos(4, 1)))
        self.assertIsNotNone(_pure_scalar_key(shifted))
        self.assertEqual(_pure_scalar_key(UnaryIR(Type.U64, Pos(1, 1), UnaryOp.INVERT, index(Pos(1, 1)), OverflowRule.NONE)),
                         _pure_scalar_key(UnaryIR(Type.U64, Pos(5, 5), UnaryOp.INVERT, index(Pos(5, 5)), OverflowRule.NONE)))
        self.assertEqual(_pure_scalar_key(ConvertIR(Type.U64, Pos(1, 1), index(Pos(1, 1)),
                                                    Type.U32, ConversionRule.ZERO_EXTEND)),
                         _pure_scalar_key(ConvertIR(Type.U64, Pos(2, 2), index(Pos(2, 2)),
                                                    Type.U32, ConversionRule.ZERO_EXTEND)))
        # memory reads and calls are not pure scalar expressions
        load = ArrayLoadIR(Type.U64, Pos(1, 1), binding, index(Pos(1, 1)),
                           BoundsRule.RUNTIME_CHECKED, FaultRule.ARRAY_BOUNDS)
        call = CallIR(Type.U64, Pos(1, 1), "f", (LiteralIR(Type.U64, Pos(1, 1), 1),), (Type.U64,))
        self.assertIsNone(_pure_scalar_key(load))
        self.assertIsNone(_pure_scalar_key(call))
        self.assertIsNone(_pure_scalar_key(BinaryIR(Type.U64, Pos(1, 1), BinaryOp.ADD, load, call)))
        self.assertIsNone(_pure_scalar_key(BinaryIR(Type.U64, Pos(1, 1), BinaryOp.DIV,
                                                    VarIR(Type.U64, Pos(1, 1), binding), load)))

    def test_generated_rmw_uses_one_guard_and_a_memory_operand_alu(self):
        source = program(
            f'<array name="a" type="u64" length="{LENGTH}"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="i / 8" value="a[i / 8] | (1 &lt;&lt; (i % 8))"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/>')
        image = compile_source(source)
        text = image.text
        self.assertEqual(text.count(GUARD_INDEX), 1)         # one guard, on the index scratch
        self.assertNotIn(GUARD, text)                        # no extra RAX guard
        self.assertIn(MEM_ALU[BinaryOp.OR], text)            # OR [R10*8 + abs32], RAX
        self.assertIn(bytes.fromhex("4d 89 e2"), text)       # MOV R10, R12 (index from home)
        self.assertIn(bytes.fromhex("49 c1 ea 03"), text)    # SHR R10, 3
        self.assertNotIn(bytes.fromhex("49 89 c2"), text)    # no RAX index copy
        self.assertNotIn(ABS_STORE, text)                    # no separate store: one RMW
        self.assertNotIn(bytes.fromhex("4a 0b 04 d1"), text)  # no base-register LEA form
        # the general path's PUSH index / recomputed index / POP pair is gone:
        # the loop no longer pushes the index or reloads it from the stack.
        self.assertNotIn(bytes.fromhex("59 48 8d 15"), text)   # POP RCX; LEA RDX, [RIP+base]

    def test_statically_proven_index_needs_no_guard_at_all(self):
        source = program(
            f'<array name="a" type="u64" length="{LENGTH}"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 40">'
            '<store name="a" index="i / 8" value="a[i / 8] | (1 &lt;&lt; (i % 8))"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/>')
        text = compile_source(source).text
        self.assertNotIn(GUARD, text)
        self.assertNotIn(GUARD_INDEX, text)
        self.assertIn(MEM_ALU[BinaryOp.OR], text)

    def test_other_shapes_keep_the_general_path(self):
        # load on the right of a non-commutative op, a mismatching index, a
        # multiplication, and a call in the index all stay on the general path
        load_right_sub = rmw_loop("i / 4", "(i + 100) - a[i / 4]", body_tail='<print value="a[0]"/>')
        mismatch = rmw_loop("i / 4", "a[i / 8] | (i * 3)", body_tail='<print value="a[0]"/>')
        multiply = rmw_loop("i / 8", "a[i / 8] * 3 + i", body_tail='<print value="a[0]"/>')
        called = program(
            '<array name="a" type="u64" length="128"/>'
            '<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="id(i) / 4" value="a[id(i) / 4] | (i % 4)"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/>',
            functions='<function name="id" params="x:u64" returns="u64">'
                      '<return value="x"/></function>')
        for source in (load_right_sub, mismatch, multiply, called):
            text = compile_source(source).text
            for code in MEM_ALU.values():
                self.assertNotIn(code, text)

    def test_ring3_and_kernel_never_emit_the_indexed_memory_alu(self):
        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2.72 indexed memory ALU ran on a non-Linux target")

        user_source = (
            '<program><main>'
            '<array name="a" type="u64" length="32"/><let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="8">'
            '<store name="a" index="i / 8" value="a[i / 8] | (1 &lt;&lt; (i % 8))"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><halt/></main></program>')
        kernel_source = (
            '<kernel arch="x86_64"><onboot>'
            '<array name="a" type="u64" length="32"/><let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="8">'
            '<store name="a" index="i / 8" value="a[i / 8] | (1 &lt;&lt; (i % 8))"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><halt/></onboot></kernel>')
        expected_user = compile_user_source(user_source).image
        expected_kernel = compile_kernel_source(kernel_source).obj
        with mock.patch.object(_Assembler, "alu_r64_indexed_abs_bss_rm", refuse), \
                mock.patch.object(_Assembler, "mov_load_indexed_abs_bss", refuse), \
                mock.patch.object(_Assembler, "mov_store_indexed_abs_bss", refuse):
            user = compile_user_source(user_source)
            kernel = compile_kernel_source(kernel_source)
        self.assertEqual(user.image, expected_user)
        self.assertEqual(kernel.obj, expected_kernel)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class ReadModifyWriteExecutionTests(unittest.TestCase):
    def check(self, source: str, stdin: bytes = b"", expect_new_path: bool = True):
        with tempfile.TemporaryDirectory(prefix="htmlk-n272-rw-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            if GCC:
                oracle = run_c(source, work, stdin)
                self.assertEqual((native.returncode, native.stdout, native.stderr),
                                 (oracle.returncode, oracle.stdout, oracle.stderr))
            text = compile_source(source).text
            present = any(code in text for code in MEM_ALU.values())
            if expect_new_path:
                self.assertTrue(present, "expected the N2.72 memory-operand ALU")
        return native

    def test_commutative_ops_with_the_load_on_either_side(self):
        for op, symbol in (("add", "+"), ("or", "|"), ("and", "&amp;"), ("xor", "^")):
            left = self.check(rmw_loop("(i + 3) / 5", f"a[(i + 3) / 5] {symbol} (i * 7 + 11)",
                                       body_tail='<print value="a[0]"/><print value="a[5]"/><print value="a[20]"/>'),
                              stdin=b"60\n")
            right = self.check(rmw_loop("(i + 3) / 5", f"(i * 7 + 11) {symbol} a[(i + 3) / 5]",
                                        body_tail='<print value="a[0]"/><print value="a[5]"/><print value="a[20]"/>'),
                               stdin=b"60\n")
            self.assertEqual((left.returncode, left.stderr), (0, b""), op)
            self.assertEqual((left.stdout, left.stderr), (right.stdout, right.stderr), op)

    def test_bitset_shift_shape_matches_the_c_backend(self):
        result = self.check(rmw_loop("i / 8", "a[i / 8] | (1 &lt;&lt; (i % 8))",
                                     body_tail='<print value="a[0]"/><print value="a[3]"/><print value="a[7]"/>'),
                            stdin=b"40\n")
        self.assertEqual(result.stdout, b"255\n255\n0\n")
        static = self.check(program(
            '<array name="a" type="u64" length="128"/><let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 100">'
            '<store name="a" index="i / 8" value="a[i / 8] | (1 &lt;&lt; (i % 8))"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><print value="a[12]"/>'))
        self.assertEqual(static.stdout, b"255\n15\n")

    def test_subtraction_with_the_load_on_the_left(self):
        source = rmw_loop("i / 4", "a[i / 4] - (i + 1)",
                          body_tail='<print value="a[0]"/><print value="a[10]"/><print value="a[31]"/>')
        result = self.check(source, stdin=b"60\n", expect_new_path=False)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        text = compile_source(source).text
        self.assertEqual(text.count(GUARD_INDEX), 1)
        self.assertIn(ABS_LOAD, text)
        self.assertIn(ABS_STORE, text)
        signed = self.check(program(
            '<array name="a" type="i64" length="128"/><input name="n" type="i64"/>'
            '<let name="i" type="i64" value="0"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="i / 4" value="a[i / 4] - (i - 20)"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><print value="a[10]"/><print value="a[20]"/>'), stdin=b"60\n",
            expect_new_path=False)
        self.assertEqual(signed.stdout, b"74\n-86\n0\n")

    def test_other_shapes_and_fallbacks_match_the_c_backend(self):
        self.check(rmw_loop("i / 4", "(i + 100) - a[i / 4]",
                            body_tail='<print value="a[0]"/><print value="a[10]"/>'), stdin=b"60\n",
                   expect_new_path=False)
        self.check(rmw_loop("i / 4", "a[i / 8] | (i * 3)",
                            body_tail='<print value="a[0]"/><print value="a[10]"/><print value="a[20]"/>'),
                   stdin=b"60\n", expect_new_path=False)
        self.check(rmw_loop("i / 8", "a[i / 8] * 3 + i",
                            body_tail='<print value="a[0]"/><print value="a[8]"/>'), stdin=b"60\n",
                   expect_new_path=False)
        self.check(program(
            '<array name="a" type="u64" length="128"/><input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="i / 4" value="a[i / 4] + a[i / 4]"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><print value="a[10]"/>'), stdin=b"20\n")
        self.check(program(
            '<array name="a" type="u64" length="128"/><input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="i / 4" value="a[i / 4] ^ ((i + 5) &lt;&lt; 3)"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><print value="a[5]"/><print value="a[30]"/>'), stdin=b"100\n")
        # small stack arrays keep the general path and the same values
        self.check(program(
            '<array name="a" type="u64" length="16"/><input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="i / 4" value="a[i / 4] | (1 &lt;&lt; (i % 4))"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><print value="a[3]"/>'), stdin=b"60\n", expect_new_path=False)

    def test_calls_in_index_or_value_keep_the_general_path(self):
        ident = ('<function name="id" params="x:u64" returns="u64">'
                 '<return value="x"/></function>')
        self.check(program(
            '<array name="a" type="u64" length="128"/><input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="id(i) / 4" value="a[id(i) / 4] | (i % 4)"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><print value="a[2]"/>', functions=ident),
            stdin=b"10\n", expect_new_path=False)
        self.check(program(
            '<array name="a" type="u64" length="128"/><input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n">'
            '<store name="a" index="i / 4" value="a[i / 4] | id(i + 1)"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="a[0]"/><print value="a[1]"/>', functions=ident),
            stdin=b"10\n", expect_new_path=False)

    def test_out_of_range_index_faults_once_with_the_bounds_marker(self):
        out_of_range = self.check(rmw_loop("i / 4", "a[i / 4] | (i % 4)",
                                           body_tail='<print value="a[0]"/>'), stdin=b"600\n")
        self.assertEqual((out_of_range.returncode, out_of_range.stderr),
                         (66, BOUNDS_MARKER))
        self.assertEqual(out_of_range.stdout, b"")
        # the other operand's own checked load still faults at the same point
        other_fault = self.check(rmw_loop("i / 4", "a[i / 4] | a[i * 100]",
                                          body_tail='<print value="a[0]"/>'), stdin=b"60\n")
        self.assertEqual((other_fault.returncode, other_fault.stderr),
                         (66, BOUNDS_MARKER))
        self.assertEqual(other_fault.stdout, b"")


if __name__ == "__main__":
    unittest.main()
