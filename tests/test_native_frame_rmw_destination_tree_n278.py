"""N2.78: two Linux-only hot-path trims in the direct x86-64 backend.

* **A nested leaf-binary chain computes straight into its destination home.**
  N2.19's destination form covered ``dst = left op right`` only when both
  operands were single loads, so ``a = (word >> 8) & 15`` (and any left chain
  over loads) was still materialised in RAX and then copied to its home.
  ``_emit_leaf_binary`` now recurses through its left operand
  (``_emit_destination_left``), emitting ``MOV dst, leaf`` followed by one
  in-place operation per level: ``MOV R15, RBX; SHR R15, 8; AND R15, 15``.
  A zero-result shift (count >= width) or multiply-by-zero of a nested tree
  still keeps the general path, because that tree may contain a division that
  must keep faulting.
* **``a[i] = a[i] op x`` for a frame word array becomes one indexed
  read-modify-write for any call-free ``x``.** N2.38 extended only a literal
  operand (``a[i] = a[i] op k``) to a memory-destination instruction. Now a
  non-literal call-free value, such as ``regs[a] = regs[a] + regs[b]``, uses
  ``ADD [rbp + index*8 + disp], RCX`` (or ``..., RAX``) when the index is a
  stable register home: the duplicate load of the destination and its store
  back disappear, while the index's guard is still emitted before the value and
  the matching load's unguarded status is honoured. A subtraction keeps the
  load on the left, a calling or non-home-indexed value keeps the general
  path, and Ring3/kernel images never take either form.

These tests pin the encoder vectors, the emitted forms and their negative
predicates, the target gates, the fault-order contract (a division in the
value still faults, an out-of-range index still exits 66 first), and the
observable result against the independent C backend.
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
    RAX, RCX, R12, R14, R15, RSP, _Assembler, compile_kernel_source,
    compile_source, compile_user_source,
)
from scripts.benchmark_linux import tiny_cpu_input, tiny_cpu_reference  # noqa: E402

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
DIVIDE_ZERO = b"HTMLK_DIVIDE_BY_ZERO\n"
ARRAY_BOUNDS = b"HTMLK_ARRAY_BOUNDS\n"

# The indexed read-modify-write forms of the small fixtures below: frame word
# arrays at rbp-0x20 (regs) and rbp-0x40 (vals), index in R12, value in RAX.
RMW_ADD = bytes.fromhex("4a 01 44 e5 e0")
RMW_SUB = bytes.fromhex("4a 29 44 e5 e0")
RMW_XOR = bytes.fromhex("4a 31 44 e5 e0")
RMW_OR = bytes.fromhex("4a 09 44 e5 e0")
RMW_AND = bytes.fromhex("4a 21 44 e5 e0")
LOAD_VAL = bytes.fromhex("4a 8b 44 e5 c0")
LOAD_DEST = bytes.fromhex("4a 8b 44 e5 e0")


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, stdin: bytes = b"") -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory(prefix="htmlk-n278-") as directory:
        binary = Path(directory) / "native"
        compile_source(source).write(binary)
        return subprocess.run([str(binary)], input=stdin,
                              capture_output=True, timeout=20)


def check_parity(case: unittest.TestCase, source: str, stdin: bytes,
                 outcome: tuple[int, bytes, bytes]) -> None:
    if not HOST:
        case.skipTest("executes Linux x86-64 machine code")
    got = run_native(source, stdin)
    case.assertEqual((got.returncode, got.stdout, got.stderr), outcome)
    if GCC:
        with tempfile.TemporaryDirectory(prefix="htmlk-n278-gcc-") as directory:
            c_path = Path(directory) / "oracle.c"
            c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
            oracle = Path(directory) / "oracle"
            built = subprocess.run(
                ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(c_path), "-o", str(oracle)],
                capture_output=True, text=True, timeout=60)
            case.assertEqual(built.returncode, 0, built.stderr)
            want = subprocess.run([str(oracle)], input=stdin,
                                  capture_output=True, timeout=20)
            case.assertEqual((want.returncode, want.stdout, want.stderr), outcome)


class EncoderTests(unittest.TestCase):
    """The new indexed memory-destination encoder."""

    @staticmethod
    def enc(compact: bool, *args) -> bytes:
        asm = _Assembler(compact_frame=compact)
        asm.mem_alu_rr_indexed(*args)
        return bytes(asm.code)

    def test_mem_alu_rr_indexed_encodings(self):
        # ADD [rbp + r12*8 - 0x20], RAX (disp8, compact frame).
        self.assertEqual(self.enc(True, 0x01, R12, -0x20, RAX), RMW_ADD)
        # SUB [rbp + r12*8 - 0x20], RAX and the other r/m,r opcodes.
        self.assertEqual(self.enc(True, 0x29, R12, -0x20, RAX), RMW_SUB)
        self.assertEqual(self.enc(True, 0x31, R12, -0x20, RAX), RMW_XOR)
        self.assertEqual(self.enc(True, 0x09, R12, -0x20, RAX), RMW_OR)
        self.assertEqual(self.enc(True, 0x21, R12, -0x20, RAX), RMW_AND)
        # RCX source, R15 index, disp8.
        self.assertEqual(self.enc(True, 0x01, R15, -0x38, RCX),
                         bytes.fromhex("4a 01 4c fd c8"))
        # A low index register and a disp32 frame displacement.
        self.assertEqual(self.enc(True, 0x29, R14, -0x30, RCX),
                         bytes.fromhex("4a 29 4c f5 d0"))
        self.assertEqual(self.enc(True, 0x21, R12, -0xd0, RCX),
                         bytes.fromhex("4a 21 8c e5 30 ff ff ff"))
        self.assertEqual(self.enc(False, 0x01, R15, -0x38, RCX),
                         bytes.fromhex("4a 01 8c fd c8 ff ff ff"))

    def test_rsp_is_rejected_as_an_index_register(self):
        # SIB index 100b means "no index", so RSP can never be an index.
        with self.assertRaises(native_x86.NativeBackendError):
            self.enc(True, 0x01, RSP, -8, RAX)


class FrameRmwTests(unittest.TestCase):
    """``regs[i] = regs[i] op x`` for a call-free value ``x``."""

    SHAPE = ('<array name="regs" type="u64" length="4"/>'
             '<array name="vals" type="u64" length="4"/>'
             '<input name="i" type="u64"/>')

    def test_the_frame_element_update_uses_one_indexed_memory_destination(self):
        source = program(
            self.SHAPE
            + '<store name="regs" index="i" value="regs[i] + vals[i]"/>'
            + '<store name="regs" index="i" value="regs[i] - vals[i]"/>'
            + '<print value="regs[1]"/>')
        text = compile_source(source).text
        self.assertIn(RMW_ADD, text)
        self.assertIn(RMW_SUB, text)
        # The value load names vals[i] directly, and the destination element is
        # no longer loaded into RAX for a separate add and store back.
        self.assertIn(LOAD_VAL, text)
        self.assertNotIn(LOAD_DEST, text)

    def test_every_commutative_op_with_the_load_on_either_side(self):
        source = program(
            self.SHAPE
            + '<store name="regs" index="i" value="vals[i] + regs[i]"/>'
            + '<store name="regs" index="i" value="regs[i] ^ vals[i]"/>'
            + '<store name="regs" index="i" value="regs[i] | vals[i]"/>'
            + '<store name="regs" index="i" value="regs[i] &amp; vals[i]"/>'
            + '<print value="regs[1]"/>')
        text = compile_source(source).text
        for encoded in (RMW_ADD, RMW_XOR, RMW_OR, RMW_AND):
            self.assertIn(encoded, text)

    def test_i64_elements_update_in_place(self):
        source = program(
            '<array name="regs" type="i64" length="4"/>'
            '<array name="vals" type="i64" length="4"/>'
            '<input name="i" type="u64"/>'
            '<store name="regs" index="i" value="regs[i] - vals[i]"/>'
            '<print value="regs[1]"/>')
        self.assertIn(RMW_SUB, compile_source(source).text)

    def test_subtraction_with_the_load_on_the_right_keeps_the_general_path(self):
        source = program(
            self.SHAPE
            + '<store name="regs" index="i" value="vals[i] - regs[i]"/>'
            + '<print value="regs[1]"/>')
        text = compile_source(source).text
        self.assertNotIn(RMW_SUB, text)

    def test_a_calling_value_keeps_the_general_path(self):
        source = program(
            '<array name="regs" type="u64" length="4"/>'
            '<input name="i" type="u64"/>'
            '<store name="regs" index="i" value="regs[i] + f(i)"/>'
            '<print value="regs[1]"/>',
            functions='<function name="f" params="k:u64" returns="u64">'
                      '<return value="k * 3"/></function>')
        self.assertNotIn(RMW_ADD, compile_source(source).text)

    def test_a_non_variable_index_keeps_the_general_path(self):
        source = program(
            self.SHAPE
            + '<store name="regs" index="i + 0" value="regs[i] + vals[i]"/>'
            + '<print value="regs[1]"/>')
        self.assertNotIn(RMW_ADD, compile_source(source).text)

    def test_the_values_match_the_c_backend(self):
        # Fill vals[1] and regs[1], then update through index i = 1.
        source = program(
            self.SHAPE
            + '<store name="vals" index="1" value="9"/>'
            + '<store name="regs" index="1" value="4"/>'
            + '<store name="regs" index="i" value="regs[i] + vals[i]"/>'
            + '<store name="regs" index="i" value="regs[i] - vals[i]"/>'
            + '<store name="regs" index="i" value="vals[i] + regs[i]"/>'
            + '<store name="regs" index="i" value="regs[i] ^ vals[i]"/>'
            + '<print value="regs[0]"/><print value="regs[1]"/><print value="regs[2]"/>')
        # 4 + 9 = 13; 13 - 9 = 4; 9 + 4 = 13; 13 ^ 9 = 4.
        check_parity(self, source, b"1\n", (0, b"0\n4\n0\n", b""))

    def test_the_update_reads_the_old_element_once(self):
        # regs[i] + regs[i] must double the old value, not read the new one.
        source = program(
            '<array name="regs" type="u64" length="4"/>'
            '<input name="i" type="u64"/>'
            '<store name="regs" index="1" value="21"/>'
            '<store name="regs" index="i" value="regs[i] + regs[i]"/>'
            '<print value="regs[1]"/>')
        check_parity(self, source, b"1\n", (0, b"42\n", b""))

    def test_an_out_of_range_index_faults_before_the_value(self):
        # The store guard (exit 66) runs before the value's division (65).
        source = program(
            '<array name="regs" type="u64" length="4"/>'
            '<array name="vals" type="u64" length="4"/>'
            '<input name="i" type="u64"/>'
            '<let name="z" type="u64" value="0"/>'
            '<store name="regs" index="i" value="regs[i] + vals[i] / z"/>'
            '<print value="regs[1]"/>')
        check_parity(self, source, b"4\n", (66, b"", ARRAY_BOUNDS))
        check_parity(self, source, b"1\n", (65, b"", DIVIDE_ZERO))

    def test_the_gate_off_targets_never_emit_the_indexed_rmw(self):
        kernel_source = (
            '<kernel arch="x86_64"><onboot>'
            '<array name="regs" type="u64" length="4"/>'
            '<array name="vals" type="u64" length="4"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 4" max="4">'
            '<store name="regs" index="i" value="regs[i] + vals[i]"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="regs[1]"/><halt/></onboot></kernel>')
        user_source = (
            '<program><main>'
            '<array name="regs" type="u64" length="4"/>'
            '<let name="i" type="u64" value="1"/>'
            '<store name="regs" index="i" value="regs[i] + regs[i]"/>'
            '<print value="regs[1]"/><halt/></main></program>')
        with mock.patch.object(_Assembler, "mem_alu_rr_indexed",
                               side_effect=AssertionError("gate")):
            compile_kernel_source(kernel_source)
            compile_user_source(user_source)
        # The Linux build does take the new form, so the gate is not vacuous.
        with mock.patch.object(_Assembler, "mem_alu_rr_indexed",
                               side_effect=AssertionError("gate")):
            with self.assertRaises(AssertionError):
                compile_source(program(
                    self.SHAPE
                    + '<store name="regs" index="i" value="regs[i] + vals[i]"/>'
                    + '<print value="regs[1]"/>'))


class DestinationTreeTests(unittest.TestCase):
    """A nested leaf-binary chain computed straight into its home."""

    TREE = program(
        '<input name="w" type="u64"/>'
        '<let name="a" value="(w &gt;&gt; 8) &amp; 15"/>'
        '<let name="b" value="(w &gt;&gt; 4) &amp; 15"/>'
        '<let name="c" value="(w + 1) * 3"/>'
        '<print value="a"/><print value="a"/>'
        '<print value="b"/><print value="b"/>'
        '<print value="c"/><print value="c"/>')
    # MOV R14, R12 / SHR R14, 4 / AND R14, 15: (w >> 4) & 15 in the home R14.
    DIRECT = bytes.fromhex("4d 89 e6 49 c1 ee 04 49 83 e6 0f")
    # The old RAX round trip: MOV RAX, R12 / SHR RAX, 4 / AND RAX, 15 / MOV R14, RAX.
    VIA_RAX = bytes.fromhex("4c 89 e0 48 c1 e8 04 48 83 e0 0f 49 89 c6")

    def test_the_nested_chain_is_computed_in_the_destination_home(self):
        text = compile_source(self.TREE).text
        self.assertIn(self.DIRECT, text)
        self.assertNotIn(self.VIA_RAX, text)

    def test_the_nested_chain_matches_the_c_backend(self):
        for w in (0, 1, 25092, 2 ** 64 - 1):
            a = (w >> 8) & 15
            b = (w >> 4) & 15
            c = (w + 1) * 3 & (2 ** 64 - 1)
            expected = "".join(f"{v}\n" for v in (a, a, b, b, c, c)).encode()
            check_parity(self, self.TREE, f"{w}\n".encode(), (0, expected, b""))

    def test_a_local_cse_kernel_shrinks(self):
        # (v ^ (v >> 7)) * 3 used to compute in RAX; the multiply's LEA now
        # applies straight to a destination-form left tree in the home.
        from scripts import benchmark_compute as bench
        source = (ROOT / "benchmarks" / "compute" / "local-cse.html").read_text()
        exact = bench.function_bytes(
            source, helpers=bench.WORKLOAD_HELPERS.get("local-cse", ()),
            external_helpers=bench.WORKLOAD_EXTERNAL.get("local-cse", ()))
        self.assertEqual(len(exact), 42)

    def test_an_overshift_of_a_faulting_tree_keeps_the_fault(self):
        # (x % (x - x)) >> 100 is defined as zero, but the division by zero in
        # the left tree must still run (found by fuzz seed 20270132 case 16).
        for expression in ("(x % (x - x)) &gt;&gt; 100",
                           "(x % (x - x)) &gt;&gt; 11400714819323198485",
                           "(x % (x - x)) * 0"):
            source = program(
                '<let name="x" type="u64" value="1"/>'
                f'<let name="y" value="{expression}"/>'
                '<print value="y"/><print value="y"/>')
            check_parity(self, source, b"", (65, b"", DIVIDE_ZERO))

    def test_a_nested_tree_chain_keeps_evaluation_order(self):
        # Left-associative subtraction and mixed shifts stay exact.
        source = program(
            '<input name="w" type="u64"/>'
            '<let name="a" value="((w &gt;&gt; 12) &amp; 255) - ((w &gt;&gt; 4) &amp; 15)"/>'
            '<let name="b" value="(((w + 3) &gt;&gt; 2) ^ 7) &amp; 31"/>'
            '<print value="a"/><print value="a"/>'
            '<print value="b"/><print value="b"/>')
        for w in (0, 99, 25092, 2 ** 64 - 1):
            a = ((w >> 12) & 255) - ((w >> 4) & 15) & (2 ** 64 - 1)
            b = (((w + 3) & (2 ** 64 - 1)) >> 2 ^ 7) & 31
            expected = f"{a}\n{a}\n{b}\n{b}\n".encode()
            check_parity(self, source, f"{w}\n".encode(), (0, expected, b""))

    def test_the_gate_off_targets_never_call_the_destination_tree(self):
        kernel_source = (
            '<kernel arch="x86_64"><onboot>'
            '<let name="x" type="u64" value="40"/>'
            '<let name="a" value="(x &gt;&gt; 3) &amp; 7"/>'
            '<let name="b" value="(x &gt;&gt; 1) &amp; 7"/>'
            '<print value="a"/><print value="a"/>'
            '<print value="b"/><print value="b"/><halt/></onboot></kernel>')
        user_source = (
            '<program><main>'
            '<let name="x" type="u64" value="40"/>'
            '<let name="a" value="(x &gt;&gt; 3) &amp; 7"/>'
            '<print value="a"/><print value="a"/><halt/></main></program>')
        with mock.patch.object(native_x86._CodeGen, "_emit_destination_left",
                               side_effect=AssertionError("gate")):
            compile_kernel_source(kernel_source)
            compile_user_source(user_source)
        with mock.patch.object(native_x86._CodeGen, "_emit_destination_left",
                               side_effect=AssertionError("gate")):
            with self.assertRaises(AssertionError):
                compile_source(program(
                    '<input name="w" type="u64"/>'
                    '<let name="a" value="(w &gt;&gt; 8) &amp; 15"/>'
                    '<let name="b" value="(w &gt;&gt; 4) &amp; 15"/>'
                    '<print value="a"/><print value="a"/>'
                    '<print value="b"/><print value="b"/>'))


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class TinyCpuTests(unittest.TestCase):
    """The tiny-cpu benchmark loop takes both N2.78 forms and keeps its output."""

    def test_the_hot_loop_uses_the_in_place_element_update(self):
        source = (ROOT / "benchmarks" / "linux" / "tiny-cpu.html").read_text()
        text = compile_source(source).text
        # ADD/SUB [rbp + r15*8 - 0x38], RCX: regs[a] += / -= regs[b].
        self.assertIn(bytes.fromhex("4a 01 4c fd c8"), text)
        self.assertIn(bytes.fromhex("4a 29 4c fd c8"), text)
        # a = (word >> 8) & 15 directly in R15.
        self.assertIn(bytes.fromhex("49 89 df 49 c1 ef 08 49 83 e7 0f"), text)

    def test_the_output_matches_the_tiny_cpu_oracle(self):
        source = (ROOT / "benchmarks" / "linux" / "tiny-cpu.html").read_text()
        for limit in (1, 9, 200):
            got = run_native(source, tiny_cpu_input(limit))
            self.assertEqual((got.returncode, got.stderr), (0, b""))
            self.assertEqual(got.stdout, tiny_cpu_reference(4 * limit + 16, limit))


if __name__ == "__main__":
    unittest.main()
