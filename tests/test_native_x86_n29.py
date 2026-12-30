"""N2.9: register-direct operands, register loop counters, wide-literal pool.

Every claim here is either an exact encoding assertion or an executed result
compared with an independent Python model of the language's own value rules.
Nothing in this file measures time: the measurements live in
``benchmarks/compute/README.md`` and ``docs/PERFORMANCE.md``.
"""
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from compiler.ir import lower
from compiler.language import CompileError
from compiler.native_x86 import (
    CALLER_SAVED_HOMES, RAX, RBP, RCX, RDI, R12, R13,
    CALLEE_SAVED_HOMES, _ALU, _Assembler, _CodeGen, _constant_pool_homes,
    _loop_counter_homes, _make_frame, compile_kernel_source, compile_source,
    compile_user_source,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
HOST = sys.platform == "linux" and platform.machine() == "x86_64"
WIDE = 0xbf58476d1ce4e5b9
MASK64 = (1 << 64) - 1


def program(body: str) -> str:
    return f"<program><main>{body}</main></program>"


def repeat_body(body: str) -> str:
    return f'<program><function name="mix" params="x:u64" returns="u64">{body}</function>' \
           f'<main><print value="mix(1)"/><halt/></main></program>'


def encoding(call, *, compact: bool = False) -> bytes:
    asm = _Assembler(compact_frame=compact)
    call(asm)
    return bytes(asm.code)


def loop_nodes(statements):
    found = []

    def walk(nodes):
        for node in nodes:
            if node.__class__.__name__ == "IfIR":
                walk(node.body)
                walk(node.alternative)
            elif node.__class__.__name__ in ("RepeatIR", "WhileIR"):
                found.append(node)
                walk(node.body)

    walk(statements)
    return found


class LoopCounterSelectionTests(unittest.TestCase):
    """Which loops keep their counter in a register, and which keep the slot."""

    def test_a_bounded_loop_homes_its_counter_and_drops_its_slot(self):
        source = program('<let name="v" type="u64" value="1"/>'
                         '<repeat times="4"><set name="v" value="v ^ 3"/></repeat>'
                         '<print value="v"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        loop, = loop_nodes(entry)
        home = frame.counter(loop)
        self.assertIn(home, CALLEE_SAVED_HOMES)
        self.assertNotIn(home, frame.registers.values())     # never a local's home
        self.assertNotIn(id(loop), frame.temps)              # no slot was reserved
        self.assertIn(home, frame.stored_registers())

    def test_selection_is_deterministic(self):
        source = repeat_body('<let name="v" type="u64" value="x"/>'
                             '<repeat times="3"><set name="v" value="v + 1"/></repeat>'
                             '<return value="v"/>')
        body = lower(source, target="linux").functions[0].body
        self.assertEqual(_loop_counter_homes(body, set()), _loop_counter_homes(body, set()))
        frame = _make_frame(body, (), register_locals=True)
        self.assertEqual(frame.counters, _loop_counter_homes(body, set()))

    def test_nested_loops_take_one_register_each(self):
        source = program('<let name="v" type="u64" value="0"/>'
                         '<repeat times="3"><repeat times="2">'
                         '<set name="v" value="v + 1"/></repeat></repeat>'
                         '<print value="v"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        outer, inner = loop_nodes(entry)
        self.assertEqual(len(frame.counters), 2)
        self.assertNotEqual(frame.counter(outer), frame.counter(inner))
        self.assertEqual(frame.temps, {})

    def test_a_loop_with_no_callee_saved_register_left_keeps_its_slot(self):
        # Five hot elements take every callee-saved register this backend uses,
        # so the loop's counter keeps its frame slot and nothing else moves.
        stores = "".join(f'<store name="a" index="{index}" value="a[{index}] + 1"/>'
                         for index in range(5))
        source = program('<array name="a" type="u64" length="5"/>'
                         f'<repeat times="8">{stores}</repeat><print value="a[0]"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        loop, = loop_nodes(entry)
        self.assertEqual(frame.counters, {})
        self.assertIsNone(frame.counter(loop))
        self.assertIsInstance(frame.temp(loop), int)

    def test_ring3_and_kernel_frames_never_home_a_counter(self):
        source = program('<let name="v" type="u64" value="0"/>'
                         '<repeat times="2"><set name="v" value="v + 1"/></repeat>'
                         '<print value="v"/>')
        entry = lower(source, target="linux").entry
        # The frame builder homes counters and literals only when the caller
        # asks for it, which is what keeps Ring3 and kernel emission identical.
        self.assertIsNone(_make_frame(entry).counters)
        self.assertIsNone(_make_frame(entry).constants)


class LoopCounterEncodingTests(unittest.TestCase):
    """What a register-homed counter emits at the head and the tail."""

    SOURCE = program('<let name="v" type="u64" value="1"/>'
                     '<repeat times="3"><set name="v" value="v + 2"/></repeat>'
                     '<print value="v"/>')

    def test_unindexed_repeat_counts_down_at_the_tail(self):
        text = compile_source(self.SOURCE).text
        entry = lower(self.SOURCE, target="linux").entry
        loop, = loop_nodes(entry)
        home = _make_frame(entry, register_locals=True).counter(loop)
        self.assertNotIn(encoding(lambda asm: asm.cmp_ri32(home, 3)), text)
        self.assertIn(encoding(lambda asm: asm.dec_rr(home)), text)
        # The memory forms the same loop used before N2.9 are gone.
        self.assertNotIn(bytes.fromhex("48 81 7d"), text)       # CMP qword [rbp-x], imm
        self.assertNotIn(bytes.fromhex("48 83 45"), text)       # ADD qword [rbp-x], imm8

    def test_unindexed_repeat_does_not_reload_a_stack_counter(self):
        # ``<repeat>`` has no index binding in the current language, so the
        # only way a counter leaves its register is through a slot-bound
        # local; the counter register itself is never re-materialised.
        source = program('<let name="v" type="u64" value="0"/>'
                         '<repeat times="3"><set name="v" value="v + 1"/></repeat>'
                         '<print value="v"/>')
        image = compile_source(source)
        entry = lower(source, target="linux").entry
        loop, = loop_nodes(entry)
        home = _make_frame(entry, register_locals=True).counter(loop)
        self.assertIn(encoding(lambda asm: asm.dec_rr(home)), image.text)
        self.assertNotIn(encoding(lambda asm: asm.mov_load(RAX, -16)), image.text)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class LoopCounterExecutionTests(unittest.TestCase):
    def execute(self, source: str) -> tuple[int, bytes, bytes]:
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "app"
            compile_source(source).write(binary)
            result = subprocess.run([str(binary)], capture_output=True, timeout=20)
        return result.returncode, result.stdout, result.stderr

    def test_repeat_break_continue_match_python(self):
        body = ('<let name="sum" type="u64" value="0"/>'
                '<let name="i" type="u64" value="0"/>'
                '<repeat times="64">'
                '<set name="i" value="i + 1"/>'
                '<if test="i == 5"><continue/></if>'
                '<if test="i &gt; 10"><break/></if>'
                '<set name="sum" value="sum + i"/></repeat>'
                '<print value="sum"/>')
        expected = sum(index for index in range(1, 11) if index != 5)
        self.assertEqual(self.execute(program(body)), (0, f"{expected}\n".encode(), b""))

    def test_repeat_boundaries_and_indexed_for(self):
        for n in (0, 1, 2, 63, 64):
            body = ('<let name="v" value="0"/>'
                    f'<repeat times="{n}"><set name="v" value="v + 1"/></repeat>'
                    '<print value="v"/>')
            with self.subTest(count=n):
                self.assertEqual(self.execute(program(body)), (0, f"{n}\n".encode(), b""))
        self.assertEqual(self.execute(program(
            '<for name="i" from="61" to="64"><print value="i"/></for>')),
            (0, b"61\n62\n63\n64\n", b""))

    def test_stack_counter_nested_continue_and_break(self):
        stores = "".join(f'<store name="a" index="{i}" value="a[{i}] + 1"/>'
                         for i in range(5))
        body = ('<array name="a" type="u64" length="5"/>'
                '<repeat times="3"><repeat times="4">' + stores +
                '<if test="a[0] == 2"><continue/></if>'
                '<if test="a[0] == 5"><break/></if>'
                '<store name="a" index="1" value="a[1] + 1"/>'
                '</repeat></repeat><print value="a[0]"/><print value="a[1]"/>')
        text = program(body)
        frame = _make_frame(lower(text, target="linux").entry, register_locals=True)
        self.assertFalse(frame.counters)
        n = v = 0
        for _ in range(3):
            for _ in range(4):
                n += 1
                v += 1
                if n == 2:
                    continue
                if n == 5:
                    break
                v += 1
        self.assertEqual(self.execute(text), (0, f"{n}\n{v}\n".encode(), b""))

    def test_a_bounded_while_counter_is_a_register_too(self):
        body = ('<let name="i" type="u64" value="0"/>'
                '<let name="n" type="u64" value="7"/>'
                '<while test="i &lt; n" max="7"><set name="i" value="i + 1"/></while>'
                '<print value="i"/>')
        self.assertEqual(self.execute(program(body)), (0, b"7\n", b""))


class ConstantPoolSelectionTests(unittest.TestCase):
    """Which literals earn a prologue load, and which stay inline."""

    def test_a_wide_literal_inside_a_loop_is_homed(self):
        source = repeat_body('<let name="v" type="u64" value="x"/>'
                             f'<repeat times="4"><set name="v" value="v * {WIDE}"/></repeat>'
                             '<return value="v"/>')
        body = lower(source, target="linux").functions[0].body
        self.assertEqual(list(_constant_pool_homes(body, set()).keys()), [WIDE])

    def test_a_wide_literal_read_once_and_a_narrow_literal_are_not_homed(self):
        once = repeat_body('<let name="v" type="u64" value="x"/>'
                           f'<set name="v" value="v * {WIDE}"/><return value="v"/>')
        narrow = repeat_body('<let name="v" type="u64" value="x"/>'
                             '<repeat times="4"><set name="v" value="v * 9"/></repeat>'
                             '<return value="v"/>')
        for source in (once, narrow):
            with self.subTest(source=source[:48]):
                body = lower(source, target="linux").functions[0].body
                self.assertEqual(_constant_pool_homes(body, set()), {})

    def test_homes_are_ranked_by_use_then_first_appearance(self):
        source = repeat_body('<let name="v" type="u64" value="x"/>'
                             '<repeat times="4">'
                             f'<set name="v" value="v * {WIDE}"/>'
                             f'<set name="v" value="v + {WIDE + 2}"/>'
                             '</repeat><return value="v"/>')
        body = lower(source, target="linux").functions[0].body
        homes = _constant_pool_homes(body, set())
        self.assertEqual(list(homes), [WIDE, WIDE + 2])
        self.assertEqual(len(set(homes.values())), 2)

    def test_no_free_register_leaves_the_literal_inline(self):
        taken = set(CALLEE_SAVED_HOMES)
        body = lower(repeat_body('<let name="v" type="u64" value="x"/>'
                                 f'<repeat times="4"><set name="v" value="v * {WIDE}"/></repeat>'
                                 '<return value="v"/>'), target="linux").functions[0].body
        self.assertEqual(_constant_pool_homes(body, taken), {})


class ConstantPoolEncodingTests(unittest.TestCase):
    def test_the_literal_is_loaded_once_and_named_as_the_operand(self):
        source = repeat_body('<let name="v" type="u64" value="x"/>'
                             f'<repeat times="4"><set name="v" value="(v ^ (v >> 3)) * {WIDE}"/>'
                             '</repeat><return value="v"/>')
        image = compile_source(source)
        body = lower(source, target="linux").functions[0].body
        # The home comes from whatever pool the frame allocates (N2.12 makes it
        # caller-saved for this call-free function), so read it from the frame
        # the emitter built rather than from a fixed register number.
        frame = _make_frame(body, lower(source, target="linux").functions[0].params,
                            register_locals=True, call_free=True)
        home = frame.constant(WIDE)
        self.assertIsNotNone(home)
        self.assertEqual(image.text.count(encoding(lambda asm: asm.mov_ri(home, WIDE))), 1)
        # N2.22: the xorshift ``v = v ^ (v >> 3)`` stays in v's home, so the
        # multiply names that home as its destination instead of RAX.
        v_home = frame.registers[1]
        self.assertIn(encoding(lambda asm: asm.imul_rr(v_home, home)), image.text)
        self.assertNotIn(encoding(lambda asm: asm.imul_rr(RAX, home)), image.text)
        # The ten-byte movabs into RCX that every use used to carry is gone.
        self.assertNotIn(encoding(lambda asm: asm.mov_ri(RCX, WIDE)), image.text)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class ConstantPoolExecutionTests(unittest.TestCase):
    def execute(self, source: str) -> tuple[int, bytes, bytes]:
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "app"
            compile_source(source).write(binary)
            result = subprocess.run([str(binary)], capture_output=True, timeout=20)
        return result.returncode, result.stdout, result.stderr

    def test_wide_literal_arithmetic_matches_python_at_both_signs(self):
        rng = random.Random(2029)
        constants = (WIDE, WIDE + 2, 1 << 32, (1 << 64) - 1)
        for kind, signed in (("u64", False), ("i64", True)):
            width = 64
            mask = (1 << width) - 1

            def wrap(value):
                value &= mask
                if signed and value >= 1 << (width - 1):
                    value -= 1 << width
                return value

            shapes = (("+", lambda a, b: wrap(a + b)),
                      ("*", lambda a, b: wrap(a * b)))
            if not signed:
                shapes += (("^", lambda a, b: wrap(a ^ b)),)
            for constant in constants:
                left = wrap(constant)
                for value in (0, 1, rng.getrandbits(width), mask - 3):
                    a = wrap(value)
                    prints = "".join(f'<print value="a {operator} ({left})"/>'
                                     for operator, _ in shapes)
                    body = (f'<let name="a" type="{kind}" value="{a}"/>'
                            f'<repeat times="3">{prints}'
                            f'<set name="a" value="a + ({left})"/></repeat>')
                    expected = []
                    for _ in range(3):
                        expected += [model(a, left) for _, model in shapes]
                        a = wrap(a + left)
                    with self.subTest(kind=kind, constant=constant, value=value):
                        self.assertEqual(self.execute(program(body)),
                                         (0, ("\n".join(map(str, expected)) + "\n").encode(), b""))


class RegisterOperandTests(unittest.TestCase):
    """The accumulator's second operand: register home or RCX copy."""

    def test_a_homed_local_is_named_as_the_source_operand(self):
        image = compile_source(program('<let name="v" type="u64" value="7"/>'
                                       '<print value="v ^ (v >> 3)"/>'))
        self.assertIn(encoding(lambda asm: asm.alu_rr(_ALU["xor"], RAX, R12)), image.text)
        self.assertNotIn(encoding(lambda asm: asm.mov_rr(RCX, R12)), image.text)

    def test_a_homed_array_element_is_named_as_the_source_operand(self):
        source = program('<array name="a" type="u64" length="2"/>'
                         '<repeat times="4">'
                         '<store name="a" index="0" value="a[0] + a[1]"/>'
                         '<store name="a" index="1" value="a[1] + 1"/></repeat>'
                         '<print value="a[0]"/>')
        image = compile_source(source)
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        array = [statement for statement in entry
                 if statement.__class__.__name__ == "ArrayDeclIR"][0]
        destination = frame.element_home(array.binding.id, 0)
        home = frame.element_home(array.binding.id, 1)
        self.assertIsNotNone(home)
        # N2.12 turns ``a[0] = a[0] + a[1]`` into one LEA from the element's
        # home straight into the destination's home: no RAX copy, no separate
        # ADD. The old form (MOV into RAX, then ADD from the home) must not
        # appear, because the operand is consumed by the address form itself.
        def lea(dst, base, index, scale):
            asm = _Assembler(compact_frame=True)
            if (base & 7) == (RBP & 7):
                asm.lea_scaled_disp(dst, base, index, scale, 0)
            else:
                asm.lea_scaled(dst, base, index, scale)
            return bytes(asm.code)

        self.assertIn(lea(destination, home, destination, 1), image.text)
        # The element's home is read once -- for the <print> -- and N2.19
        # loads it straight into RDI, so the addition's LEA is the only other
        # use of the home and no accumulator copy names it.
        self.assertEqual(image.text.count(encoding(lambda asm: asm.mov_rr(RAX, destination))), 0)
        self.assertEqual(image.text.count(encoding(lambda asm: asm.mov_rr(RDI, destination))), 1)

    def test_a_slot_bound_operand_is_named_by_the_multiply(self):
        source = program('<let name="a" type="u64" value="7"/>'
                         '<let name="b" type="u64" value="9"/>'
                         '<let name="c" type="u64" value="a * b"/>'
                         '<let name="d" type="u64" value="a * c"/>'
                         '<print value="d"/>')
        image = compile_source(source)
        # ``b`` and ``c`` are read once each, so they keep their slots and the
        # multiply names the slot directly instead of loading RCX first (N2.23).
        self.assertIn(encoding(lambda asm: asm.imul_r64_rmem(RAX, -8), compact=True), image.text)
        self.assertNotIn(encoding(lambda asm: asm.imul_rr(RAX, RCX)), image.text)

    def test_shift_and_division_counts_keep_rcx(self):
        source = program('<let name="x" type="u64" value="80"/>'
                         '<let name="n" type="u64" value="3"/>'
                         '<print value="x &gt;&gt; n"/><print value="x / n"/>')
        image = compile_source(source)
        self.assertIn(encoding(lambda asm: asm.shift_cl(RAX, left=False)), image.text)
        self.assertIn(encoding(lambda asm: asm.unary_group3(6, RCX)), image.text)


class MaskedCompareTests(unittest.TestCase):
    """``(x & mask) == 0`` as one TEST, and the cases that keep the AND."""

    def test_a_masked_equality_becomes_one_test_on_the_home(self):
        source = program('<let name="v" type="u64" value="6"/>'
                         '<repeat times="3"><if test="(v &amp; 1) == 0"><print value="v"/></if></repeat>')
        image = compile_source(source)
        # N2.65: a mask in 0..255 is tested on the low byte (TEST r12b, 1).
        self.assertIn(bytes.fromhex("41 f6 c4 01"), image.text)
        self.assertNotIn(encoding(lambda asm: asm.test_imm(R12, 1)), image.text)
        self.assertNotIn(encoding(lambda asm: asm.alu_imm(4, RAX, 1)), image.text)  # AND RAX, 1

    def test_a_mask_outside_imm32_keeps_the_and(self):
        source = program('<let name="v" type="u64" value="6"/>'
                         '<repeat times="3"><if test="(v &amp; 4294967296) == 0"><print value="v"/></if>'
                         '</repeat>')
        with mock.patch.object(_Assembler, "test_imm", autospec=True) as test_imm:
            compile_source(source)
        self.assertEqual(test_imm.call_count, 0)

    def test_ordering_comparisons_are_not_fused(self):
        for operator in ("&lt;", "&gt;", "&lt;=", "&gt;="):
            with self.subTest(operator=operator):
                source = program('<let name="v" type="u64" value="6"/>'
                                 f'<if test="(v &amp; 1) {operator} 1"><print value="v"/></if>')
                with mock.patch.object(_Assembler, "test_imm", autospec=True) as test_imm:
                    compile_source(source)
                self.assertEqual(test_imm.call_count, 0)

    def test_a_non_zero_right_hand_side_is_not_fused(self):
        source = program('<let name="v" type="u64" value="6"/>'
                         '<if test="(v &amp; 1) == 1"><print value="v"/></if>')
        with mock.patch.object(_Assembler, "test_imm", autospec=True) as test_imm:
            compile_source(source)
        self.assertEqual(test_imm.call_count, 0)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class MaskedCompareExecutionTests(unittest.TestCase):
    def execute(self, source: str) -> tuple[int, bytes, bytes]:
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "app"
            compile_source(source).write(binary)
            result = subprocess.run([str(binary)], capture_output=True, timeout=20)
        return result.returncode, result.stdout, result.stderr

    def test_equality_and_inequality_over_masks_match_python(self):
        for mask in (1, 2, 6, 0x7FFF, 0x80000000, (1 << 32) - 1):
            for value in (0, 1, mask, mask ^ 1, MASK64, 0x123456789ABC):
                body = (f'<let name="v" type="u64" value="{value}"/>'
                        f'<if test="(v &amp; {mask}) == 0"><print value="1"/>'
                        f'<else><print value="0"/></else></if>'
                        f'<if test="(v &amp; {mask}) != 0"><print value="1"/>'
                        f'<else><print value="0"/></else></if>')
                expected = (int(value & mask == 0), int(value & mask != 0))
                with self.subTest(mask=mask, value=value):
                    self.assertEqual(self.execute(program(body)),
                                     (0, f"{expected[0]}\n{expected[1]}\n".encode(), b""))

    def test_equality_against_zero_still_materialises_a_boolean(self):
        body = ('<let name="v" type="u64" value="0"/>'
                '<if test="v == 0"><print value="1"/><else><print value="0"/></else></if>'
                '<if test="v != 0"><print value="1"/><else><print value="0"/></else></if>'
                '<set name="v" value="5"/>'
                '<if test="v == 0"><print value="1"/><else><print value="0"/></else></if>')
        self.assertEqual(self.execute(program(body)), (0, b"1\n0\n0\n", b""))


class OffGateTests(unittest.TestCase):
    """Ring3 and kernel emission stays byte-identical to the N2.8 selection."""

    def test_ring3_and_kernel_never_run_the_new_passes(self):
        user_source = (EXAMPLES / "user-programs" / "html-hello.html").read_text(encoding="utf-8")
        kernel_source = (EXAMPLES / "kernel.html").read_text(encoding="utf-8")
        exploding = mock.Mock(side_effect=AssertionError("pass used off the Linux path"))
        with mock.patch("compiler.native_x86._loop_counter_homes", exploding), \
                mock.patch("compiler.native_x86._constant_pool_homes", exploding):
            user = compile_user_source(user_source)
            kernel = compile_kernel_source(kernel_source)
        self.assertEqual(exploding.call_count, 0)
        self.assertEqual(user.image, compile_user_source(user_source).image)
        self.assertEqual(kernel.obj, compile_kernel_source(kernel_source).obj)

    def test_linux_artifacts_stay_deterministic(self):
        source = program('<let name="v" type="u64" value="3"/>'
                         f'<repeat times="4"><set name="v" value="(v ^ (v >> 5)) * {WIDE}"/>'
                         '</repeat><print value="v"/>')
        self.assertEqual(compile_source(source).elf, compile_source(source).elf)

    def test_an_unknown_statement_is_still_refused(self):
        class Broken:
            pass

        program_ir = lower(program('<print value="1"/>'), target="linux")
        object.__setattr__(program_ir, "entry", program_ir.entry + (Broken(),))
        with self.assertRaises(CompileError):
            _CodeGen(program_ir).run()


if __name__ == "__main__":
    unittest.main()
