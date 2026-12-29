"""N2.12: caller-saved homes for a call-free function, and destination-directed LEA.

Each lowering has a positive (the encoding changes), a neighbouring negative
that differs by exactly one fact (it must not change), and execution cases that
compare the emitted machine code with the unchanged C backend. The last class
injects deliberately wrong variants to prove these tests can fail.
"""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from compiler.htmlk import compile_html
from compiler.ir import SetIR, lower
from compiler.native_x86 import (
    ARGUMENT_REGISTERS, CALLEE_SAVED_HOMES, CALLER_SAVED_HOMES, R8, RAX, RBX,
    RCX, RDI, RSI, R12, R13, _CodeGen, _call_free_avoid, _call_free_body,
    _call_free_homes, _lea_shape, _make_frame, compile_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK = (1 << 64) - 1


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def function(body, params="x:u64", name="f", returns="u64", call="7"):
    return (f'<program><function name="{name}" params="{params}" returns="{returns}">'
            f"{body}</function><main><print value=\"{name}({call})\"/><halt/></main></program>")


def body_of(source, name="f"):
    return next(fn for fn in lower(source, target="linux").functions if fn.name == name)


class Region(bytes):
    """One emitted function's exact bytes, plus the branch sites it recorded."""

    branches: tuple[tuple[int, str], ...] = ()


def region(source, name="f"):
    """The exact bytes one emitted function occupies, with its branch sites."""
    ir = lower(source, target="linux")
    generator = _CodeGen(ir)
    generator.run()
    code = bytes(generator.asm.code)
    label = generator.asm._labels[generator._function_labels[name]]
    end = min((generator.asm._labels[item] for item in generator._helper_labels.values()),
              default=len(code))
    region_ = Region(code[label:end])
    region_.branches = tuple((offset - label, kind) for offset, kind in generator.asm.branches
                             if label <= offset < end)
    return region_


def frame_of(source, name="f"):
    function_ = body_of(source, name)
    return _make_frame(function_.body, function_.params, register_locals=True,
                       call_free=_call_free_body(function_.body))


def lea_count(source):
    """How many times the N2.12 address-form pass fired while emitting this."""
    count = 0
    original = _CodeGen._emit_lea

    def counting(self, dst, expr, frame):
        nonlocal count
        accepted = original(self, dst, expr, frame)
        count += bool(accepted)
        return accepted

    _CodeGen._emit_lea = counting
    try:
        compile_source(source)
    finally:
        _CodeGen._emit_lea = original
    return count


class CallFreeTests(unittest.TestCase):
    """Which bodies may keep values in caller-saved registers."""

    def test_a_plain_function_is_call_free(self):
        self.assertTrue(_call_free_body(
            body_of(function('<let name="v" value="x"/>'
                             '<repeat times="4"><set name="v" value="v * 3 + 1"/></repeat>'
                             '<return value="v"/>')).body))

    def test_a_language_call_is_not_call_free(self):
        source = ('<program><function name="g" params="y:u64" returns="u64">'
                  '<return value="y"/></function>'
                  '<function name="f" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/>'
                  '<repeat times="4"><set name="v" value="v + g(1)"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="f(2)"/><halt/></main></program>')
        self.assertFalse(_call_free_body(body_of(source).body))

    def test_a_nested_call_inside_a_branch_is_not_call_free(self):
        source = ('<program><function name="g" params="y:u64" returns="u64">'
                  '<return value="y"/></function>'
                  '<function name="f" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/>'
                  '<if test="v == 1"><set name="v" value="g(v)"/></if>'
                  '<return value="v"/></function>'
                  '<main><print value="f(1)"/><halt/></main></program>')
        self.assertFalse(_call_free_body(body_of(source).body))

    def test_the_fault_helpers_do_not_make_a_body_impure(self):
        # A zero-divisor fault calls a helper, but it ends the process, so
        # nothing that helper clobbers can be observed.
        source = function('<let name="v" value="x"/><let name="d" value="3"/>'
                          '<repeat times="2"><set name="v" value="v / d"/></repeat>'
                          '<return value="v"/>')
        self.assertTrue(_call_free_body(body_of(source).body))

    def test_the_entry_is_never_allocated_from_the_caller_saved_pool(self):
        source = program('<let name="v" value="1"/>'
                         '<repeat times="4"><set name="v" value="v + 1"/></repeat>'
                         '<print value="v"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        self.assertEqual(set(frame.homes()) & set(CALLER_SAVED_HOMES), set())


class AvoidTests(unittest.TestCase):
    """Registers a call-free body may not keep a value in, and why."""

    def test_the_parameter_argument_registers_are_excluded(self):
        source = ('<program><function name="f" params="a:u64, b:u64" returns="u64">'
                  '<let name="v" value="a"/>'
                  '<repeat times="2"><set name="v" value="v + b"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="f(1, 2)"/><halt/></main></program>')
        function_ = body_of(source)
        avoid = _call_free_avoid(function_.body, function_.params)
        self.assertEqual(avoid, frozenset(ARGUMENT_REGISTERS[:2]))
        self.assertEqual(_call_free_homes(function_.body, function_.params),
                         tuple(reg for reg in CALLER_SAVED_HOMES if reg not in avoid))

    def test_a_select_body_excludes_r8(self):
        source = function('<let name="v" value="x"/><repeat times="4">'
                          '<if test="(v &amp; 1) == 0"><set name="v" value="v + 1"/>'
                          '<else><set name="v" value="v - 1"/></else></if></repeat>'
                          '<return value="v"/>')
        function_ = body_of(source)
        self.assertIn(R8, _call_free_avoid(function_.body, function_.params))

    def test_a_body_without_that_shape_may_use_r8(self):
        source = function('<let name="v" value="x"/><repeat times="4">'
                          '<if test="(v &amp; 1) == 0"><set name="v" value="v + 1"/>'
                          '<set name="v" value="v * 3"/></if></repeat>'
                          '<return value="v"/>')
        function_ = body_of(source)
        self.assertNotIn(R8, _call_free_avoid(function_.body, function_.params))

    def test_a_declaration_excludes_rdi_because_rep_stosq_reads_it(self):
        source = function('<array name="a" type="u64" length="2"/>'
                          '<store name="a" index="0" value="x"/>'
                          '<store name="a" index="0" value="a[0] + x"/>'
                          '<return value="a[0]"/>')
        function_ = body_of(source)
        self.assertIn(RDI, _call_free_avoid(function_.body, function_.params))

    def test_a_body_without_a_declaration_may_use_rdi(self):
        source = function('<let name="v" value="1"/>'
                          '<repeat times="2"><set name="v" value="v + 1"/></repeat>'
                          '<return value="v"/>', params="", call="")
        function_ = body_of(source)
        self.assertNotIn(RDI, _call_free_avoid(function_.body, function_.params))


class AllocationTests(unittest.TestCase):
    """The frame a call-free function gets, and the one a calling function keeps."""

    KERNEL = ('<let name="v" value="x"/>'
              '<repeat times="64"><set name="v" value="(v ^ (v &gt;&gt; 30)) * 3 + 1"/></repeat>'
              '<return value="v"/>')

    def test_a_call_free_function_allocates_only_caller_saved_homes(self):
        frame = frame_of(function(self.KERNEL))
        self.assertEqual(frame.size, 0)
        self.assertEqual(frame.slots, {})
        self.assertTrue(frame.homes())
        self.assertEqual(set(frame.homes()) & set(CALLEE_SAVED_HOMES), set())
        self.assertEqual(frame.stored_registers(), ())

    def test_the_same_body_keeps_callee_saved_homes_without_the_pass(self):
        function_ = body_of(function(self.KERNEL))
        frame = _make_frame(function_.body, function_.params, register_locals=True,
                            call_free=False)
        self.assertEqual(set(frame.homes()) & set(CALLER_SAVED_HOMES), set())
        self.assertTrue(frame.stored_registers())

    def test_an_array_body_needs_no_frame_at_all(self):
        # Five values -- four elements and the loop counter -- fill the whole
        # caller-saved pool, so this body addresses no slot at all: the block
        # of a fully register-resident array is not reserved either.
        source = ('<program><function name="f" params="" returns="u64">'
                  '<array name="a" type="u64" length="4"/>'
                  '<store name="a" index="0" value="7"/>'
                  '<store name="a" index="1" value="11"/>'
                  '<repeat times="4">'
                  '<store name="a" index="2" value="a[0] + a[1]"/>'
                  '<store name="a" index="3" value="a[2] ^ (a[1] &gt;&gt; 7)"/>'
                  '<store name="a" index="0" value="a[3] * 3"/>'
                  '<store name="a" index="1" value="a[2] ^ (a[0] &gt;&gt; 11)"/>'
                  '</repeat><return value="a[0] ^ a[1]"/></function>'
                  '<main><print value="f()"/><halt/></main></program>')
        frame = frame_of(source)
        self.assertEqual(frame.size, 0)
        self.assertEqual(frame.slots, {})
        self.assertEqual(frame.stored_registers(), ())
        self.assertEqual(set(frame.homes()) & set(CALLEE_SAVED_HOMES), set())
        emitted = region(source)
        self.assertNotIn(b"\x55", emitted)                 # no PUSH RBP
        self.assertNotIn(b"\x48\x89\xe5", emitted)         # no MOV RBP, RSP
        self.assertEqual(emitted[-1], 0xC3)
        self.assertEqual(lea_count(source), 2)              # the two address forms

    def test_a_parameter_that_must_be_spilled_still_frames(self):
        # The parameter is live across the whole body, so once the four hot
        # elements and the counter own the pool it keeps a slot -- and the
        # frame comes back with it, while the homes stay caller-saved.
        source = ('<program><function name="f" params="x:u64" returns="u64">'
                  '<array name="a" type="u64" length="4"/>'
                  '<store name="a" index="0" value="x"/>'
                  '<store name="a" index="1" value="x ^ 3"/>'
                  '<repeat times="4">'
                  '<store name="a" index="2" value="a[0] + a[1]"/>'
                  '<store name="a" index="3" value="a[2] ^ (a[1] &gt;&gt; 7)"/>'
                  '<store name="a" index="0" value="a[3] * 3"/>'
                  '<store name="a" index="1" value="a[2] ^ (a[0] &gt;&gt; 11)"/>'
                  '</repeat><return value="a[0] ^ a[1]"/></function>'
                  '<main><print value="f(7)"/><halt/></main></program>')
        frame = frame_of(source)
        self.assertEqual(frame.stored_registers(), ())
        self.assertEqual(set(frame.homes()) & set(CALLEE_SAVED_HOMES), set())
        emitted = region(source)
        self.assertIn(b"\x55", emitted)                    # PUSH RBP: one slot
        self.assertEqual(lea_count(source), 2)

    def test_a_call_free_function_that_needs_a_slot_still_frames(self):
        body = "".join(f'<let name="v{index}" value="{index + 4}"/>' for index in range(6))
        uses = "".join(f'<set name="v{index}" value="v{index} + 1"/>' for index in range(6))
        source = function(body + uses + '<return value="v0 + v5"/>', params="", call="")
        frame = frame_of(source)
        self.assertGreater(frame.size, 0)
        self.assertEqual(set(frame.homes()) & set(CALLEE_SAVED_HOMES), set())


class LeaShapeTests(unittest.TestCase):
    """Which IR shapes become an address form, decided from the shape alone."""

    def shape(self, expression):
        source = function(f'<let name="v" value="x"/>'
                          f'<let name="w" value="{expression}"/>'
                          '<set name="w" value="w + 1"/>'
                          '<return value="w"/>')
        statements = body_of(source).body
        return _lea_shape(statements[1].value)

    def test_a_multiply_by_two_three_five_or_nine_is_a_self_scaled_address(self):
        for multiplier, scale in ((2, 1), (3, 2), (5, 4), (9, 8)):
            with self.subTest(multiplier=multiplier):
                shape = self.shape(f"v * {multiplier}")
                self.assertIsNotNone(shape)
                index, scale_seen, base, displacement = shape
                self.assertEqual((scale_seen, displacement), (scale, 0))
                self.assertIs(index, base)

    def test_a_power_of_two_product_next_to_a_term_is_the_index_scale(self):
        for multiplier, scale in ((2, 2), (4, 4), (8, 8)):
            with self.subTest(multiplier=multiplier):
                shape = self.shape(f"v * {multiplier} + x")
                self.assertIsNotNone(shape)
                self.assertEqual(shape[1], scale)

    def test_a_product_plus_a_literal_becomes_a_displacement(self):
        shape = self.shape("v * 3 + 1")
        self.assertIsNotNone(shape)
        self.assertEqual(shape[3], 1)
        # One node is both operands of the address form.
        self.assertIs(shape[0], shape[2])

    def test_two_terms_with_scale_one_are_a_plain_sum(self):
        shape = self.shape("v + x")
        self.assertIsNotNone(shape)
        self.assertEqual(shape[1], 1)

    def test_shapes_that_are_not_address_forms_fall_back(self):
        for expression in ("v + 1", "v * 4 + 1", "v * 6", "v - 1", "v ^ 3",
                           "v / 2", "v >> 1", "(v + x) + 1"):
            with self.subTest(expression=expression):
                self.assertIsNone(self.shape(expression))


class LeaEmitTests(unittest.TestCase):
    """What the pass emits, and when it must emit nothing at all."""

    def call(self, expression, *, type_="u64"):
        """Run only the LEA pass on one statement and report what it did."""
        source = ('<program><function name="f" params="x:{type_}" returns="{type_}">'
                  '<let name="v" type="{type_}" value="x"/>'
                  '<let name="w" type="{type_}" value="0"/>'
                  '<set name="w" value="{expression}"/>'
                  '<set name="v" value="v + 1"/>'
                  '<set name="w" value="w + 1"/>'
                  '<return value="w + v"/></function>'
                  '<main><print value="f(7)"/><halt/></main></program>').format(
                      type_=type_, expression=expression)
        ir = lower(source, target="linux")
        generator = _CodeGen(ir)
        generator.run()
        function_ = next(fn for fn in generator.program.functions if fn.name == "f")
        frame = _make_frame(function_.body, function_.params, register_locals=True,
                            call_free=_call_free_body(function_.body))
        statement = function_.body[2]
        self.assertIsInstance(statement, SetIR)
        home = (frame.registers or {}).get(statement.binding.id)
        before = len(generator.asm.code)
        accepted = generator._emit_lea(home, statement.value, frame) if home is not None else None
        emitted = bytes(generator.asm.code[before:])
        return home, accepted, emitted

    def test_a_product_plus_a_literal_is_one_lea_into_the_destination(self):
        home, accepted, emitted = self.call("(v ^ (v >> 7)) * 3 + 1")
        self.assertTrue(accepted)
        # The operand is computed into RAX, then one LEA with a displacement of
        # 1 writes the answer straight into the destination home: no ADD, no
        # IMUL, and no copy of the result out of RAX.
        self.assertEqual(emitted[-4], 0x8D)                 # LEA
        self.assertEqual(emitted[-1], 0x01)                 # displacement 1
        self.assertNotIn(b"\x83\xC0\x01", emitted)         # no ADD RAX, 1
        self.assertNotIn(b"\x0F\xAF", emitted)             # no IMUL r64, r/m64

    def test_a_sum_of_two_homes_is_one_lea(self):
        home, accepted, emitted = self.call("v + x")
        self.assertTrue(accepted)
        self.assertEqual(len(emitted), 4)                   # one LEA, no operand copy
        self.assertEqual(emitted[1], 0x8D)

    def test_a_product_next_to_a_home_is_the_index_scale(self):
        home, accepted, emitted = self.call("(v ^ (v >> 7)) * 2 + x")
        self.assertTrue(accepted)
        self.assertEqual(emitted[-3], 0x8D)                 # LEA
        self.assertEqual((emitted[-1] >> 6) & 3, 1)         # SIB: scale 2

    def test_a_32_bit_expression_emits_nothing(self):
        # LEA would skip the width normalisation a 32-bit result needs.
        home, accepted, emitted = self.call("(v ^ (v >> 7)) * 3 + 1", type_="u32")
        self.assertFalse(accepted)
        self.assertEqual(emitted, b"")

    def test_a_displacement_outside_imm32_emits_nothing(self):
        home, accepted, emitted = self.call("v * 3 + 4294967296")
        self.assertFalse(accepted)
        self.assertEqual(emitted, b"")

    def test_a_plain_addition_of_a_literal_emits_nothing(self):
        # x + c is a plain ADD; LEA would not be shorter.
        home, accepted, emitted = self.call("v + 3")
        self.assertFalse(accepted)
        self.assertEqual(emitted, b"")

    def test_a_faulting_operand_emits_nothing(self):
        # A checked array read is not a leaf, so the guard stays exactly where
        # the general lowering puts it.
        source = ('<program><function name="f" params="i:u64, x:u64" returns="u64">'
                  '<array name="a" type="u64" length="2"/>'
                  '<store name="a" index="0" value="x"/>'
                  '<store name="a" index="1" value="x + 1"/>'
                  '<return value="a[i] * 3 + 1"/></function>'
                  '<main><print value="f(0, 5)"/><halt/></main></program>')
        emitted = region(source)
        # The bounds check is one conditional branch to the fault path, in
        # whichever encoding the assembler chose for that branch: a JB over
        # the inline fault sequence (gate off) or a JAE straight to the fault
        # helper (Linux gate, N2.47).
        guards = [offset for offset, kind in emitted.branches
                  if kind == "jcc" and (emitted[offset] in (0x72, 0x73)
                                        or emitted[offset:offset + 2]
                                        in (b"\x0f\x82", b"\x0f\x83"))]
        self.assertTrue(guards, "the checked array read lost its bounds guard")
        # On the Linux gate the guard branches straight to the fault helper,
        # so the inline CALL/UD2 pair is gone from the function body.
        self.assertNotIn(b"\x0f\x0b", emitted)
        self.assertTrue([offset for offset, kind in emitted.branches
                         if kind == "jcc" and (emitted[offset] == 0x73
                                               or emitted[offset:offset + 2]
                                               == b"\x0f\x83")],
                        "the gate bounds guard did not jump to the fault helper")


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class DifferentialTests(unittest.TestCase):
    """The emitted program must agree with the unchanged C backend."""

    def both(self, source):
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
        return got

    def test_the_address_forms_match_the_c_backend_at_the_wrapping_edges(self):
        for value in (0, 1, 2 ** 63, 2 ** 64 - 1):
            source = ('<program><function name="f" params="x:u64" returns="u64">'
                      '<let name="v" value="x"/>'
                      '<repeat times="8">'
                      '<set name="v" value="v * 3 + 1"/>'
                      '<set name="v" value="(v ^ (v &gt;&gt; 3)) * 9 + 7"/>'
                      '<set name="v" value="v * 2 + x"/>'
                      '<set name="v" value="v + x"/>'
                      '</repeat><return value="v"/></function>'
                      f'<main><print value="f({value})"/><halt/></main></program>')
            self.assertEqual(self.both(source).returncode, 0)

    def test_signed_values_take_the_same_address_forms(self):
        for value in ("0", "1", "9223372036854775807", "-1", "-9223372036854775807"):
            source = ('<program><function name="f" params="x:i64" returns="i64">'
                      '<let name="v" value="x"/>'
                      '<repeat times="4"><set name="v" value="v * 3 + 1"/></repeat>'
                      '<return value="v"/></function>'
                      f'<main><print value="f({value})"/><halt/></main></program>')
            self.assertEqual(self.both(source).returncode, 0)

    def test_an_array_body_with_no_frame_matches_an_independent_oracle(self):
        source = ('<program><function name="f" params="x:u64" returns="u64">'
                  '<array name="a" type="u64" length="4"/>'
                  '<store name="a" index="0" value="x"/>'
                  '<store name="a" index="1" value="x ^ 3"/>'
                  '<repeat times="8">'
                  '<store name="a" index="2" value="a[0] + a[1]"/>'
                  '<store name="a" index="3" value="a[2] ^ (a[1] &gt;&gt; 7)"/>'
                  '<store name="a" index="0" value="a[3] * 3"/>'
                  '<store name="a" index="1" value="a[2] ^ (a[0] &gt;&gt; 11)"/>'
                  '</repeat><return value="a[0] ^ a[1]"/></function>'
                  '<main><print value="f(7)"/><halt/></main></program>')
        a = [7, 7 ^ 3, 0, 0]
        for _ in range(8):
            a[2] = (a[0] + a[1]) & MASK
            a[3] = (a[2] ^ (a[1] >> 7)) & MASK
            a[0] = (a[3] * 3) & MASK
            a[1] = (a[2] ^ (a[0] >> 11)) & MASK
        expected = (a[0] ^ a[1]) & MASK
        self.assertEqual(self.both(source).stdout, f"{expected}\n".encode())

    def test_a_call_free_function_still_preserves_its_callers_values(self):
        source = ('<program><function name="f" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/>'
                  '<repeat times="4"><set name="v" value="v * 3 + 1"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><let name="a" value="100"/>'
                  '<repeat times="2"><set name="a" value="a + 1"/></repeat>'
                  '<print value="a"/><print value="f(2)"/><print value="a"/>'
                  '<halt/></main></program>')
        self.assertEqual(self.both(source).stdout, b"102\n202\n102\n")


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class DefectInjectionTests(unittest.TestCase):
    """A deliberately wrong variant must be caught by the tests above."""

    def execute(self, source, **patches):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "app"
            stack = [mock.patch(name, new=value) for name, value in patches.items()]
            for item in stack:
                item.start()
            try:
                compile_source(source).write(target)
            except AssertionError as failure:      # a wrong analysis crashed the emitter
                return ("emitter rejected it", str(failure))
            finally:
                for item in reversed(stack):
                    item.stop()
            done = subprocess.run([str(target)], capture_output=True, timeout=20)
        return done.returncode, done.stdout

    SELECT = ('<program><function name="f" params="x:u64" returns="u64">'
              '<let name="v" value="x"/><repeat times="6">'
              '<if test="(v &amp; 1) == 0"><set name="v" value="(v &gt;&gt; 1) ^ 3"/>'
              '<else><set name="v" value="v * 3 + 1"/></else></if></repeat>'
              '<return value="v"/></function>'
              '<main><print value="f(7)"/><halt/></main></program>')

    def test_a_select_body_must_not_home_a_value_in_r8(self):
        correct = self.execute(self.SELECT)
        self.assertEqual(correct[0], 0)

        def without_the_select_rule(statements, params):
            return frozenset(ARGUMENT_REGISTERS[:len(params)])

        injected = self.execute(
            self.SELECT,
            **{"compiler.native_x86._call_free_avoid": without_the_select_rule})
        self.assertNotEqual(injected, correct)

    def test_a_slot_zeroing_body_must_not_home_a_value_in_rdi(self):
        source = ('<program><function name="f" params="" returns="u64">'
                  + "".join(f'<let name="v{index}" value="{index + 4}"/>' for index in range(6))
                  + "".join(f'<set name="v{index}" value="v{index} * 3"/>' for index in range(5))
                  + '<array name="a" type="u64" length="2"/>'
                  + "".join(f'<set name="v{index}" value="v{index} + 1"/>' for index in range(5))
                  + '<store name="a" index="0" value="v0 + v5"/>'
                  + '<return value="a[0] + v5"/></function>'
                  '<main><print value="f()"/><halt/></main></program>')
        correct = self.execute(source)
        self.assertEqual(correct[0], 0)
        injected = self.execute(
            source, **{"compiler.native_x86._declares_slots": lambda statements: False})
        self.assertNotEqual(injected, correct)

    def test_a_wrong_self_scale_changes_the_answer(self):
        # The address form is stored into a second home, so it still goes
        # through the LEA pass (N2.22 folds a self update like this one).
        source = ('<program><function name="f" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/><let name="w" value="1"/>'
                  '<repeat times="4"><set name="w" value="(v ^ (v &gt;&gt; 7)) * 3 + 1"/>'
                  '<set name="v" value="w"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="f(7)"/><halt/></main></program>')
        correct = self.execute(source)
        injected = self.execute(
            source, **{"compiler.native_x86._LEA_SELF_SCALES": {2: 1, 3: 4, 5: 4, 9: 8}})
        self.assertNotEqual(injected, correct)

    def test_a_wrong_index_scale_changes_the_answer(self):
        source = ('<program><function name="f" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/><let name="w" value="1"/>'
                  '<repeat times="4"><set name="w" value="(v ^ (v &gt;&gt; 7)) * 2 + x"/>'
                  '<set name="v" value="w"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="f(7)"/><halt/></main></program>')
        correct = self.execute(source)
        injected = self.execute(
            source, **{"compiler.native_x86._LEA_INDEX_SCALES": {2: 4, 4: 4, 8: 8}})
        self.assertNotEqual(injected, correct)


if __name__ == "__main__":
    unittest.main()
