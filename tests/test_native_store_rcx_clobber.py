"""N2.66: store RCX-index fold only takes values that never write RCX.

The N2.48 indexed-store fast path keeps a plain-slot array index in RCX
across the value lowering, which is safe only when that lowering leaves RCX
alone. ``_rcx_free_value`` accepted ``Var/Field +/- LiteralIR`` for any
literal, but a value in ``2**31 .. 2**32-1`` has no sign-extended imm32 and no
RIP-relative .data word: it was materialised with ``MOV ECX, imm32``, wiping
the array index and turning ``arr[ak] = ak - 4294967295`` into a store to a
wild address (SIGBUS, caught by the round 4 fuzzer, seed 202612338 case 760).

These tests run real compiled programs against the exact integer value
computed in Python for the fuzzer's minimal repro and for boundary literals
across every shape the predicate accepts, and check the predicate's own
literal-range table (imm32, the gap, RIP literals, pooled homes and language
function bodies where the RIP operand is unavailable).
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

from compiler.ir import StoreIR, lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    RAX, RBX, RCX, _Assembler, _CodeGen, _make_frame, compile_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK = (1 << 64) - 1

# Five live scalars, each read twice, occupy every callee-saved home of the
# entry frame, so the <for> index of the loop below stays in its stack slot and
# a loop literal cannot be pooled into a register home: the N2.48 RCX-index
# fold is the path under test.
PRELUDE = (
    '<let name="a" value="4"/><let name="b" value="5"/><let name="c" value="6"/>'
    '<let name="d" value="7"/><let name="e" value="8"/>'
    '<print value="a + b + c + d + e + a + b + c + d + e"/>'
)


def program(body: str, declarations: str = "") -> str:
    return f"<program>{declarations}<main>{body}</main></program>"


def encoded(action) -> bytes:
    asm = _Assembler(compact_frame=True, compact_immediates=True, relax_branches=True)
    action(asm)
    return bytes(asm.code)


def find_store(statements) -> StoreIR:
    for statement in statements:
        if isinstance(statement, StoreIR):
            return statement
        for attribute in ("body", "alternative"):
            child = getattr(statement, attribute, None)
            if isinstance(child, tuple):
                found = find_store(child)
                if found is not None:
                    return found
    raise AssertionError("no <store> in the program")


class _StubFrame:
    """Only ``constant`` is read by ``_rcx_free_literal``."""

    def __init__(self, homes: dict[int, int] | None = None) -> None:
        self.homes = homes or {}

    def constant(self, value: int) -> int | None:
        return self.homes.get(value)


class RcxFreeLiteralTests(unittest.TestCase):
    def setUp(self) -> None:
        self.gen = _CodeGen(lower(program('<print value="1"/>'), target="linux"))
        self.gen.run()
        self.empty = _StubFrame()

    def test_sign_extended_imm32_values_are_rcx_free(self) -> None:
        # Canonical 64-bit literal values: 0..2**31-1, and the unsigned forms
        # of -2**31..-1, every one an imm32 operand of the ALU instruction.
        for value in (0, 1, 127, 128, 2 ** 31 - 1,
                      2 ** 63, 2 ** 64 - 2 ** 31, 2 ** 64 - 1):
            with self.subTest(value=value):
                self.assertTrue(self.gen._rcx_free_literal(value, self.empty))

    def test_the_imm32_gap_is_not_rcx_free(self) -> None:
        # No imm32 sign-extends to these, and _rip_literal is False: the
        # binary lowering loads them into RCX with MOV ECX, imm32.
        for value in (2 ** 31, 2 ** 31 + 1, 2 ** 31 + 12345,
                      2 ** 32 - 2, 2 ** 32 - 1):
            with self.subTest(value=value):
                self.assertFalse(self.gen._rcx_free_literal(value, self.empty))

    def test_rip_literal_values_are_rcx_free_in_entry_code(self) -> None:
        # Outside a language function, MOVABS-only literals are named through
        # their pooled .data word (N2.63) instead of a register move.
        for value in (2 ** 32, 2 ** 32 + 1, 2 ** 63, 2 ** 64 - 2 ** 31 - 1):
            with self.subTest(value=value):
                self.assertTrue(self.gen._rcx_free_literal(value, self.empty))

    def test_raw_negative_values_follow_the_same_rules(self) -> None:
        for value in (-1, -127, -2 ** 31):
            with self.subTest(value=value):
                self.assertTrue(self.gen._rcx_free_literal(value, self.empty))
        for value in (-2 ** 31 - 1, -2 ** 32):
            with self.subTest(value=value):
                self.assertTrue(self.gen._rcx_free_literal(value, self.empty))

    def test_function_body_rejects_rip_literals_unless_pooled(self) -> None:
        # A language function body keeps MOVABS (no .data fixup allowed in the
        # compute-kernel region), so _allow_rip_literal is False there.
        self.gen._function_region = True
        try:
            for value in (2 ** 31, 2 ** 32 - 1, 2 ** 32, 2 ** 63):
                with self.subTest(value=value):
                    self.assertFalse(self.gen._rcx_free_literal(value, self.empty))
            self.assertTrue(self.gen._rcx_free_literal(7, self.empty))
            pooled = _StubFrame({2 ** 32: RBX, 2 ** 31: RBX})
            self.assertTrue(self.gen._rcx_free_literal(2 ** 32, pooled))
            self.assertTrue(self.gen._rcx_free_literal(2 ** 31, pooled))
            # A pooled RAX home is skipped by _homed_operand, so the literal
            # still goes through the RCX scratch path.
            self.assertFalse(self.gen._rcx_free_literal(2 ** 31, _StubFrame({2 ** 31: RAX})))
        finally:
            self.gen._function_region = False


@unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
class StoreRcxClobberExecutionTests(unittest.TestCase):
    def run_native(self, source: str):
        with tempfile.TemporaryDirectory(prefix="htmlk-rcx-store-") as directory:
            binary = Path(directory) / "native"
            compile_source(source).write(binary)
            done = subprocess.run([str(binary)], capture_output=True, timeout=20)
        return done.returncode, done.stdout, done.stderr

    def test_fuzzer_round4_minimal_repro(self) -> None:
        # Round 4 fuzzer, seed 202612338 case 760, reduced: the store value
        # materialised 4294967295 into RCX and the store crashed with SIGBUS.
        source = program(
            '<let name="a" value="4"/><let name="b" value="5"/><let name="c" value="6"/>'
            '<let name="d" value="7"/><let name="e" value="8"/>'
            '<print value="a + b + c + d + e + a + b + c + d + e"/>'
            '<array name="arr" type="u64" length="2"/>'
            '<for name="ak" from="0" to="1">'
            '<store name="arr" index="ak" value="(ak - 4294967295)"/></for>'
            '<print value="arr[0]"/>')
        self.assertEqual(self.run_native(source),
                         (0, b"60\n18446744069414584321\n", b""))

    def test_slot_index_store_boundary_literals_match_python(self) -> None:
        literals = (
            "0", "1", "127", "128",
            "2147483646", "2147483647", "2147483648", "2147483649",
            "4294967294", "4294967295", "4294967296", "4294967297",
            "9223372036854775807", "9223372036854775808",
            "18446744069414584319", "18446744073709551615",
        )
        for literal in literals:
            value = int(literal)
            for operator, sign in (("+", 1), ("-", -1)):
                with self.subTest(literal=literal, operator=operator):
                    source = program(
                        PRELUDE +
                        '<array name="arr" type="u64" length="2"/>'
                        f'<for name="ak" from="0" to="1">'
                        f'<store name="arr" index="ak" value="(ak {operator} {literal})"/>'
                        '</for>'
                        '<print value="arr[0]"/><print value="arr[1]"/>')
                    first = (sign * value) & MASK
                    second = (1 + sign * value) & MASK
                    self.assertEqual(
                        self.run_native(source),
                        (0, f"60\n{first}\n{second}\n".encode(), b""))

    def test_struct_field_value_runs_without_clobbering_the_index(self) -> None:
        declarations = ('<struct name="Rec"><field name="f" type="u64"/></struct>')
        source = program(
            PRELUDE +
            '<let name="st" type="Rec"/><set name="st.f" value="7"/>'
            '<array name="arr" type="u64" length="2"/>'
            '<for name="ak" from="0" to="1">'
            '<store name="arr" index="ak" value="(st.f - 4294967295)"/></for>'
            '<print value="arr[0]"/><print value="arr[1]"/>',
            declarations)
        expected = (7 - 4294967295) & MASK
        self.assertEqual(self.run_native(source),
                         (0, f"60\n{expected}\n{expected}\n".encode(), b""))

    def test_array_load_value_with_literal_gap_index_runs_without_clobber(self) -> None:
        # The array-load index is a struct-field minus a gap literal: not
        # foldable (its left side is not a variable), so it lowered through
        # the general binary path and used to wipe the store index in RCX.
        declarations = '<struct name="Rec"><field name="f" type="u64"/></struct>'
        source = program(
            PRELUDE +
            '<let name="st" type="Rec"/><set name="st.f" value="4294967295"/>'
            '<array name="src" type="u64" length="4"/><array name="arr" type="u64" length="2"/>'
            '<store name="src" index="0" value="55"/>'
            '<for name="ak" from="0" to="1">'
            '<store name="arr" index="ak" value="src[st.f - 4294967295]"/></for>'
            '<print value="arr[0]"/><print value="arr[1]"/>',
            declarations)
        self.assertEqual(self.run_native(source), (0, b"60\n55\n55\n", b""))

    def test_out_of_range_array_load_index_still_faults_cleanly(self) -> None:
        source = program(
            '<array name="src" type="u64" length="4"/><array name="arr" type="u64" length="2"/>'
            '<store name="src" index="0" value="5"/>'
            '<for name="ak" from="0" to="1">'
            '<store name="arr" index="ak" value="src[ak - 4294967295]"/></for>'
            '<print value="arr[0]"/>')
        self.assertEqual(self.run_native(source),
                         (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))

    def test_pooled_literal_home_keeps_working(self) -> None:
        # With free homes the loop literal is pooled in a callee-saved
        # register; the value fold stays available and reads that home.
        source = program(
            '<print value="0"/>'
            '<array name="arr" type="u64" length="2"/>'
            '<for name="ak" from="0" to="1">'
            '<store name="arr" index="ak" value="(ak - 4294967295)"/></for>'
            '<print value="arr[0]"/><print value="arr[1]"/>')
        gen = _CodeGen(lower(source, target="linux"))
        gen.run()
        frame = _make_frame(gen.program.entry, register_locals=True)
        self.assertIn(4294967295, frame.constants)
        self.assertEqual(
            self.run_native(source),
            (0, b"0\n18446744069414584321\n18446744069414584322\n", b""))

    def test_safe_literal_keeps_the_rcx_index_fold(self) -> None:
        # The fix must not disable the N2.48 fold itself: an imm32 literal
        # still loads the plain-slot index straight into RCX, while a gap
        # literal falls back to the PUSH/POP round trip.
        for literal, folded in (("7", True), ("4294967295", False)):
            with self.subTest(literal=literal):
                source = program(
                    PRELUDE +
                    '<array name="arr" type="u64" length="2"/>'
                    f'<for name="ak" from="0" to="1">'
                    f'<store name="arr" index="ak" value="(ak - {literal})"/></for>'
                    '<print value="arr[0]"/><print value="arr[1]"/>')
                image = compile_source(source)
                gen = _CodeGen(lower(source, target="linux"))
                gen.run()
                frame = _make_frame(gen.program.entry, register_locals=True)
                store = find_store(gen.program.entry)
                slot = frame.slots[store.index.binding.id]
                load_index = encoded(lambda a: a.mov_load(RCX, slot))
                self.assertEqual(load_index in image.text, folded)


if __name__ == "__main__":
    unittest.main()
