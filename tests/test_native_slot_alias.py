"""Slot-homed scalar self-alias in the destination-directed ``<set>`` update.

A 64-bit ``<set name="v" value="..."/>`` left chain that can be applied in
place to v's own home skips the general load / apply / store round trip. The
right operand of each step must not be a second read of the destination: once
a step has updated the home, reading v again yields the new value. The
register branch already excludes its own home (``reg != dst``); the stack-slot
branch accepted any slot operand, including v's own slot (N2.34, #374). Under
enough register pressure for v to live in a stack slot (five hotter top-level
scalars fill the callee-saved pool), ``(v + 3) - v`` evaluated as
``(v + 3) - (v + 3)`` = 0 and ``(v + 3) & v`` as ``4 & 4`` = 4 on Linux
``--native`` instead of the C results 3 and 0.

These tests pin the C <-> native parity for the reported repros and a matrix
of operators, both home kinds (register and stack slot), u64, i64 and u32, the
structural slot-homing precondition, that the self-read keeps the general
path, and that a different slot operand still updates in place.
"""
from __future__ import annotations

from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    RAX, _ALU, _Assembler, _CodeGen, _make_frame, compile_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
HOT_NAMES = ("a", "b", "c", "d", "e")
HOT_SUM = "a + b + c + d + e"
HOT_PRINT = f'<print value="{HOT_SUM}"/>'
MASK = (1 << 64) - 1

# The seed 20261261 case 675 reproducer reduced in the post-#513 audit.
MINIMAL_REPRO = (
    '<program><main><let name="a" value="1"/><let name="b" value="2"/>'
    '<let name="c" value="3"/><let name="d" value="4"/><let name="e" value="5"/>'
    '<let name="v" value="1"/><print value="a + b + c + d + e"/>'
    '<print value="a + b + c + d + e"/><set name="v" value="(v + 3) - v"/>'
    '<print value="v"/><print value="a + b + c + d + e"/>'
    '<print value="a + b + c + d + e"/></main></program>'
)


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def encoding(action) -> bytes:
    asm = _Assembler(compact_frame=True)
    action(asm)
    return bytes(asm.code)


def hot_locals() -> str:
    return "".join(f'<let name="{name}" value="{i + 1}"/>'
                   for i, name in enumerate(HOT_NAMES))


def slot_source(expr: str, value: int = 1, kind: str = "u64") -> str:
    """Five hotter scalars keep v in a stack slot; the hot sum is read twice
    before and twice after the update, exactly like the minimal repro."""
    return program(f'{hot_locals()}<let name="v" type="{kind}" value="{value}"/>'
                   f'{HOT_PRINT}{HOT_PRINT}<set name="v" value="{expr}"/>'
                   f'<print value="v"/>{HOT_PRINT}{HOT_PRINT}')


def register_source(expr: str, value: int = 1, kind: str = "u64") -> str:
    """No other scalar competes for the homes, so v lives in a register."""
    return program(f'<let name="v" type="{kind}" value="{value}"/>'
                   f'<set name="v" value="{expr}"/><print value="v"/>')


def slot_output(result: int) -> bytes:
    return f"15\n15\n{result}\n15\n15\n".encode()


def register_output(result: int) -> bytes:
    return f"{result}\n".encode()


NON_ALIAS_SOURCE = program(
    f'{hot_locals()}<let name="v" value="1"/><let name="w" value="2"/>'
    f'{HOT_PRINT}{HOT_PRINT}<set name="v" value="(v + 3) - w"/>'
    f'<print value="v"/>{HOT_PRINT}{HOT_PRINT}')


def entry_code(source: str) -> tuple[bytes, object]:
    """Entry machine code and its register-locals frame for ``source``."""
    gen = _CodeGen(lower(source, target="linux"))
    gen.run()
    return bytes(gen.asm.code[:gen.entry_size]), _make_frame(
        gen.program.entry, register_locals=True)


def binding_id(source: str, name: str) -> int:
    entry = lower(source, target="linux").entry
    return next(node.binding.id for node in entry
                if getattr(getattr(node, "binding", None), "name", None) == name)


# (HTML-escaped expression, initial v, expected u64 result)
OPERATOR_CASES = (
    ("(v + 3) - v", 1, 3),
    ("(v + 3) &amp; v", 1, 0),
    ("(v + 3) | v", 1, 5),
    ("(v + 3) ^ v", 1, 5),
    ("(v - 3) + v", 9, 15),
    ("(v &lt;&lt; 2) - v", 3, 9),
    ("(v &gt;&gt; 1) + v", 8, 12),
    ("(v * 3) - v", 1, 2),
    ("(v + 3) * v", 1, 4),
    ("(v + v) - v", 1, 1),
    ("v - v", 5, 0),
    ("v + v", 5, 10),
    ("v &amp; v", 5, 5),
    ("v | v", 5, 5),
    ("v ^ v", 5, 0),
    ("v &lt;&lt; v", 1, 2),
    ("v &gt;&gt; v", 16, 0),
    ("v * v", 5, 25),
    ("v - (v + 1)", 5, MASK),
    ("v * (v + 1)", 5, 30),
    ("(v ^ 5) ^ v", 1, 5),
    ("(v + 3) - (v + 1)", 1, 2),
    ("100 - v", 7, 93),
)

# (HTML-escaped expression, initial i64 v, expected i64 result)
SIGNED_CASES = (
    ("(v + 3) - v", -1, 3),
    ("(v - 3) + v", -10, -23),
    ("(v + 3) * v", -4, 4),
    ("v - (v + 1)", -7, -1),
    ("(v + 3) - (v * 2)", -5, 8),
    ("(v - v)", -9, 0),
)


class StructuralTests(unittest.TestCase):
    def test_repro_frame_keeps_v_in_a_stack_slot(self):
        frame = _make_frame(lower(MINIMAL_REPRO, target="linux").entry,
                            register_locals=True)
        self.assertEqual(len(frame.registers), 5)
        self.assertNotIn(binding_id(MINIMAL_REPRO, "v"), frame.registers)

    def test_register_counterpart_keeps_v_in_a_register(self):
        source = register_source("(v + 3) - v")
        frame = _make_frame(lower(source, target="linux").entry,
                            register_locals=True)
        self.assertIn(binding_id(source, "v"), frame.registers)

    def test_self_read_does_not_alias_the_slot_destination(self):
        # The buggy plan emitted ADD qword [v], 3; MOV RAX, [v];
        # SUB qword [v], RAX. The fixed build keeps the general path and never
        # names v's own slot as the source of the subtraction.
        code, frame = entry_code(MINIMAL_REPRO)
        slot = frame.slot(binding_id(MINIMAL_REPRO, "v"))
        self.assertNotIn(encoding(lambda a: a.mem_alu_imm(0, slot, 3)), code)
        self.assertNotIn(
            encoding(lambda a: a.mem_alu_rr(_ALU["sub"], slot, RAX)), code)

    def test_other_slot_operand_still_updates_in_place(self):
        # A different slot variable is not an alias and keeps the in-place
        # chain: v = (v + 3) - w with both v and w in stack slots.
        code, frame = entry_code(NON_ALIAS_SOURCE)
        self.assertNotIn(binding_id(NON_ALIAS_SOURCE, "v"), frame.registers)
        self.assertNotIn(binding_id(NON_ALIAS_SOURCE, "w"), frame.registers)
        v = frame.slot(binding_id(NON_ALIAS_SOURCE, "v"))
        w = frame.slot(binding_id(NON_ALIAS_SOURCE, "w"))
        self.assertNotEqual(v, w)
        self.assertIn(encoding(lambda a: a.mem_alu_imm(0, v, 3)), code)
        self.assertIn(encoding(lambda a: a.mem_alu_rr(_ALU["sub"], v, RAX)), code)
        self.assertIn(encoding(lambda a: a.mov_load(RAX, w)), code)


@unittest.skipUnless(HOST and GCC, "needs Linux x86-64 and gcc")
class ParityTests(unittest.TestCase):
    def run_both(self, source: str) -> tuple[subprocess.CompletedProcess,
                                             subprocess.CompletedProcess]:
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            native = work / "native"
            compile_source(source).write(native)
            c_path = work / "c.c"
            c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
            c_bin = work / "c"
            built = subprocess.run(
                ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(c_path), "-o", str(c_bin)],
                capture_output=True, text=True, timeout=60, check=False)
            if built.returncode:
                raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
            c_run = subprocess.run([str(c_bin)], capture_output=True, timeout=10,
                                   check=False)
            n_run = subprocess.run([str(native)], capture_output=True, timeout=10,
                                   check=False)
            return c_run, n_run

    def assert_parity(self, source: str, expected: bytes) -> None:
        c_run, n_run = self.run_both(source)
        self.assertEqual((c_run.returncode, c_run.stdout, c_run.stderr),
                         (0, expected, b""))
        self.assertEqual((n_run.returncode, n_run.stdout, n_run.stderr),
                         (c_run.returncode, c_run.stdout, c_run.stderr))

    def test_minimal_repro_subtraction(self):
        self.assertEqual(self.run_both(MINIMAL_REPRO)[0].stdout,
                         slot_output(3))
        self.assert_parity(MINIMAL_REPRO, slot_output(3))

    def test_minimal_repro_and(self):
        source = slot_source("(v + 3) &amp; v")
        self.assert_parity(source, slot_output(0))

    def test_operator_matrix_slot_homed(self):
        for expr, value, expected in OPERATOR_CASES:
            with self.subTest(expr=expr, value=value):
                self.assert_parity(slot_source(expr, value), slot_output(expected))

    def test_operator_matrix_register_homed(self):
        for expr, value, expected in OPERATOR_CASES:
            with self.subTest(expr=expr, value=value):
                self.assert_parity(register_source(expr, value),
                                   register_output(expected))

    def test_signed_i64_slot_homed(self):
        for expr, value, expected in SIGNED_CASES:
            with self.subTest(expr=expr, value=value):
                self.assert_parity(slot_source(expr, value, "i64"),
                                   slot_output(expected))

    def test_signed_i64_register_homed(self):
        for expr, value, expected in SIGNED_CASES:
            with self.subTest(expr=expr, value=value):
                self.assert_parity(register_source(expr, value, "i64"),
                                   register_output(expected))

    def test_u32_falls_back_and_matches_c(self):
        source = slot_source("(v + 3) - v", 1, "u32")
        self.assert_parity(source, slot_output(3))

    def test_non_alias_slot_operand(self):
        self.assert_parity(NON_ALIAS_SOURCE, slot_output(2))


if __name__ == "__main__":
    unittest.main()
