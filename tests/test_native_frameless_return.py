"""N2.11: a leaf function with no frame, and a parameter taken from its ABI register.

Every case here has a positive (the frame or the parameter slot disappears) and a
neighbouring negative that differs by exactly one fact, so a wrong analysis shows
up as one of them failing. The execution cases run the emitted machine code and
compare it with the unchanged C backend, and the last class injects deliberately
wrong variants to prove these tests can fail.
"""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from compiler.htmlk import compile_html
from compiler.ir import LiteralIR, SetIR, VarIR, lower
from compiler.native_x86 import (
    _CodeGen, _Frame, _call_free_body, _coalesced_parameter, _make_frame,
    _variable_reads, compile_source, RDI, RSI,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def function(body, params="x:u64", name="f", returns="u64"):
    return (f'<program><function name="{name}" params="{params}" returns="{returns}">'
            f"{body}</function><main><print value=\"{name}(7)\"/></main></program>")


def region(source, name="f", entry=False):
    """The exact bytes one emitted function (or the entry) occupies."""
    ir = lower(source, target="linux")
    generator = _CodeGen(ir)
    generator.run()
    code = bytes(generator.asm.code)
    if entry:
        return code[:generator.entry_size]
    label = generator.asm._labels[generator._function_labels[name]]
    end = min((generator.asm._labels[item] for item in generator._helper_labels.values()),
              default=len(code))
    return code[label:end]


def frame_of(source, name="f"):
    ir = lower(source, target="linux")
    generator = _CodeGen(ir)
    generator.run()
    function = next((item for item in generator.program.functions if item.name == name), None)
    if function is None:
        return _make_frame(generator.program.entry, register_locals=True)
    # The emitter gives a call-free function the caller-saved pool (N2.12), so a
    # frame rebuilt here has to be asked for the same allocation.
    return _make_frame(function.body, function.params, register_locals=True,
                       call_free=_call_free_body(function.body))


class FrameTests(unittest.TestCase):
    KERNEL = ('<let name="v" value="x"/>'
              '<repeat times="8"><set name="v" value="v + 3"/></repeat>'
              '<return value="v"/>')

    def test_a_register_only_function_has_no_frame(self):
        source = function(self.KERNEL)
        frame = frame_of(source)
        self.assertEqual(frame.size, 0)
        self.assertEqual(frame.slots, {})
        self.assertEqual(frame.temps, {})
        emitted = region(source)
        self.assertNotIn(b"\x55", emitted)               # no PUSH RBP
        self.assertNotIn(b"\x48\x89\xe5", emitted)       # no MOV RBP, RSP
        self.assertNotEqual(emitted[-2:], b"\xc9\xc3")   # no LEAVE; RET
        self.assertTrue(emitted.endswith(b"\xc3"))
        self.assertEqual(emitted[-1], 0xC3)
        # N2.12: nothing is saved either, because the homes are caller-saved.
        self.assertEqual(frame.stored_registers(), ())
        self.assertEqual(emitted[0], 0x49)                # MOV home, RDI (REX.WB)

    def test_a_function_with_a_stack_value_keeps_its_frame(self):
        # The first two parameters stay in RDI/RSI (N2.50); the third
        # parameter's RDX is not a caller-saved home, so it owns a slot and
        # RBP is still needed.
        source = ('<program><function name="g" params="a:u64, b:u64, c:u64" returns="u64">'
                  '<return value="a + b + c"/></function>'
                  '<function name="h" params="x:u64" returns="u64">'
                  '<return value="x"/></function>'
                  '<main><print value="g(2, h(3), 4)"/></main></program>')
        frame = frame_of(source, "g")
        self.assertEqual(frame.size, 16)
        emitted = region(source, "g")
        self.assertEqual(emitted[:8],
                         b"\x55\x48\x89\xe5\x48\x83\xc4\xf0")  # PUSH RBP; MOV RBP,RSP; ADD RSP,-16
        self.assertTrue(emitted.endswith(b"\xc9\xc3"))       # LEAVE; RET

    def test_a_single_read_parameter_stays_in_its_argument_register(self):
        # N2.50: a call-free function keeps a scalar parameter in the ABI
        # register it arrives in, so the prologue moves nothing and the
        # function has no frame.
        source = ('<program><function name="f" params="x:u64" returns="u64">'
                  '<return value="x"/></function>'
                  '<function name="h" params="x:u64" returns="u64">'
                  '<return value="x"/></function>'
                  '<main><print value="f(h(7))"/></main></program>')
        frame = frame_of(source, "f")
        self.assertEqual(frame.size, 0)
        self.assertEqual(frame.slots, {})
        emitted = region(source, "f")
        self.assertEqual(emitted[:3], b"\x48\x89\xf8")     # MOV RAX, RDI
        self.assertTrue(emitted.endswith(b"\xc3"))
        self.assertNotIn(b"\x55", emitted)                 # no PUSH RBP

    def test_a_three_parameter_function_homes_only_the_first_two(self):
        source = ('<program><function name="f" params="a:u64, b:u64, c:u64" returns="u64">'
                  '<return value="a + b + c"/></function>'
                  '<main><print value="f(1, 2, 3)"/></main></program>')
        frame = frame_of(source, "f")
        self.assertEqual(sorted(frame.registers.values()), sorted([RDI, RSI]))
        self.assertEqual(frame.size, 16)

    def test_the_epilogue_jump_and_the_dead_zero_are_gone(self):
        # The body ends in <return>, so its own JMP would target the next byte.
        emitted = region(function(self.KERNEL))
        self.assertEqual(emitted.count(b"\xc3"), 1)
        self.assertNotIn(b"\xb8\x00\x00\x00\x00", emitted)   # MOV EAX, 0
        # One function-level jump remains at most (none for this straight body).
        self.assertLessEqual(emitted.count(b"\xe9"), 0)

    def test_ring3_and_kernel_artifacts_keep_the_original_frame(self):
        from compiler.native_x86 import compile_kernel_source, compile_user_source

        examples = Path(__file__).resolve().parents[1] / "examples"
        user_source = (examples / "user-programs" / "html-hello.html").read_text(encoding="utf-8")
        kernel_source = (examples / "kernel.html").read_text(encoding="utf-8")
        with patch("compiler.native_x86._coalesced_parameter", return_value=None), \
                patch("compiler.native_x86._make_frame",
                      side_effect=lambda nodes, params=(), **kwargs: _framed_copy(
                          _make_frame(nodes, params, **kwargs))):
            plain_user = compile_user_source(user_source)
            plain_kernel = compile_kernel_source(kernel_source)
        # The gate is `_optimize_operands`, which is False for both targets, so
        # this slice cannot change their bytes at all.
        self.assertEqual(plain_user.image, compile_user_source(user_source).image)
        self.assertEqual(plain_kernel.obj, compile_kernel_source(kernel_source).obj)


def _framed_copy(frame: _Frame) -> _Frame:
    return frame


class CoalescingTests(unittest.TestCase):
    def test_a_single_use_parameter_is_read_once(self):
        body = lower(function('<let name="v" value="x"/><return value="v"/>'),
                     target="linux").functions[0].body
        self.assertEqual(_variable_reads(body)[0], 1)

    def test_the_leading_let_takes_the_argument_register(self):
        source = function('<let name="v" value="x"/>'
                          '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
                          '<return value="v"/>')
        frame = frame_of(source)
        self.assertIsNotNone(frame.coalesced)
        argument, binding_id = frame.coalesced
        self.assertEqual(argument, 0)
        self.assertNotIn(0, frame.slots)                  # the parameter owns no slot
        home = frame.registers[binding_id]
        emitted = region(source)
        # MOV home, RDI (three bytes) and no store into a frame slot.
        self.assertIn(bytes([0x49 if home >= 8 else 0x48, 0x89,
                             0xC0 | ((7 & 7) << 3) | (home & 7)]), emitted)
        self.assertNotIn(b"\x7d\xf8", emitted)            # [rbp-0x8]

    def test_a_second_read_keeps_the_parameter_storage(self):
        source = function('<let name="v" value="x"/>'
                          '<repeat times="8"><set name="v" value="v + x"/></repeat>'
                          '<return value="v"/>')
        frame = frame_of(source)
        # Two reads are no longer one; the parameter keeps storage of its own
        # (a slot, or its own home) instead of the leading <let>'s home.
        self.assertIsNone(frame.coalesced)
        self.assertTrue(0 in frame.slots or 0 in (frame.registers or {}))

    def test_a_want_read_counts_as_a_second_read(self):
        source = function(
            '<let name="v" value="x"/>'
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="buf" count="n" mode="bytes" want="x"/>'
            '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
            '<return value="v + n"/>')
        body = lower(source, target="linux").functions[0].body
        self.assertEqual(_variable_reads(body)[0], 2)
        frame = frame_of(source)
        self.assertIsNone(frame.coalesced)
        self.assertTrue(0 in frame.slots or 0 in (frame.registers or {}))

    def test_a_want_read_of_another_binding_still_allows_coalescing(self):
        source = function(
            '<let name="v" value="x"/>'
            '<let name="lim" type="u64" value="4"/>'
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="bytes" want="lim" eof="eof"/>'
            '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
            '<return value="v + n"/>')
        frame = frame_of(source)
        self.assertIsNotNone(frame.coalesced)

    def test_a_later_let_keeps_the_parameter_storage(self):
        source = function('<let name="w" value="1"/>'
                          '<let name="v" value="x"/>'
                          '<repeat times="8"><set name="v" value="v + w"/></repeat>'
                          '<return value="v"/>')
        frame = frame_of(source)
        self.assertIsNone(frame.coalesced)
        # The parameter keeps storage of its own: a slot, or its own home in
        # the ABI register it arrives in (N2.50).
        self.assertTrue(0 in frame.slots or 0 in (frame.registers or {}))

    def test_a_computed_initializer_keeps_the_parameter_slot(self):
        source = function('<let name="v" value="x + 1"/>'
                          '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
                          '<return value="v"/>')
        self.assertIsNone(frame_of(source).coalesced)

    def test_a_let_without_a_register_home_keeps_the_parameter_slot(self):
        # One read of v: the let stays in a slot, so it has nothing to move into.
        source = function('<let name="v" value="x"/><return value="v"/>')
        self.assertIsNone(frame_of(source).coalesced)

    def test_a_struct_parameter_is_never_coalesced(self):
        source = ('<program>'
                  '<struct name="Point"><field name="x" type="u64"/>'
                  '<field name="y" type="u64"/></struct>'
                  '<function name="f" params="p:Point" returns="u64">'
                  '<let name="v" type="u64" value="p.x"/>'
                  '<repeat times="4"><set name="v" value="v + 1"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><let name="q" type="Point"/><print value="f(q)"/>'
                  '<halt/></main></program>')
        ir = lower(source, target="linux")
        function = ir.functions[0]
        frame = _make_frame(function.body, function.params, register_locals=True)
        self.assertIsNone(frame.coalesced)
        self.assertIn(function.params[0].id, frame.slots)

    def test_coalescing_needs_the_optimising_gate(self):
        ir = lower(function('<let name="v" value="x"/><return value="v"/>'), target="linux")
        function_ = ir.functions[0]
        registers = {function_.body[0].binding.id: 12}
        self.assertIsNotNone(_coalesced_parameter(function_.body, function_.params, registers))
        self.assertIsNone(_coalesced_parameter(function_.body, function_.params, None))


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

    def test_frameless_leaf_matches_the_c_backend(self):
        for value in (0, 1, 7, 2 ** 64 - 1):
            source = ('<program><function name="f" params="x:u64" returns="u64">'
                      '<let name="v" value="x"/>'
                      '<repeat times="16"><set name="v" value="(v ^ (v &gt;&gt; 3)) * 5 + 1"/>'
                      '</repeat><return value="v"/></function>'
                      f'<main><print value="f({value})"/><halt/></main></program>')
            result = self.both(source)
            self.assertEqual(result.returncode, 0)

    def test_coalesced_parameter_survives_an_earlier_helper_call(self):
        # The entry block prints first (which uses RDI), then calls the function.
        source = ('<program><function name="f" params="x:u64, y:u64" returns="u64">'
                  '<let name="v" value="x"/>'
                  '<repeat times="4"><set name="v" value="v + y"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="1"/><print value="f(5, 3)"/><halt/></main></program>')
        self.assertEqual(self.both(source).stdout, b"1\n17\n")

    def test_many_functions_in_one_program(self):
        source = ('<program>'
                  '<function name="a" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/><repeat times="3">'
                  '<set name="v" value="v * 3 + 1"/></repeat><return value="v"/></function>'
                  '<function name="b" params="x:u64, k:u64" returns="u64">'
                  '<let name="v" value="a(x)"/><repeat times="2">'
                  '<set name="v" value="v + k"/></repeat><return value="v"/></function>'
                  '<main><print value="a(4)"/><print value="b(4, 2)"/><halt/></main></program>')
        self.assertEqual(self.both(source).stdout, b"121\n125\n")


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class DefectInjectionTests(unittest.TestCase):
    """A deliberately wrong variant must be caught by the tests above."""

    def execute(self, source, **patches):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "app"
            stack = [patch(name, new=value) for name, value in patches.items()]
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

    def test_a_later_let_must_not_be_coalesced(self):
        # <let w> prints nothing, but `x` is still live; a wrong analysis that
        # coalesces the second <let> reads whatever the earlier statement left
        # in RDI and produces a different answer.
        source = ('<program><function name="f" params="x:u64, y:u64" returns="u64">'
                  '<let name="w" value="y * 2"/>'
                  '<let name="v" value="x"/>'
                  '<repeat times="4"><set name="v" value="v + w"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="f(5, 3)"/><halt/></main></program>')
        correct = self.execute(source)
        self.assertEqual(correct, (0, b"29\n"))

        def wrong(statements, params, registers):
            if registers is None or not params:
                return None
            source_id = params[0].id
            for node in statements:
                from compiler.ir import LetIR
                if isinstance(node, LetIR) and isinstance(node.value, VarIR) \
                        and node.value.binding.id == source_id \
                        and node.binding.id in registers:
                    return (0, node.binding.id)
            return None

        injected = self.execute(source, **{"compiler.native_x86._coalesced_parameter": wrong})
        self.assertNotEqual(injected, correct)

    def test_a_saving_function_must_restore_the_register_it_uses(self):
        # f() calls g(), so N2.12 keeps its homes callee-saved and must save
        # them: main keeps `a` in a callee-saved home across the call, so a
        # function that forgets to save the register it uses changes the answer.
        source = ('<program>'
                  '<function name="g" params="y:u64" returns="u64">'
                  '<return value="y * 2"/></function>'
                  '<function name="f" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/>'
                  '<repeat times="8"><set name="v" value="v + g(1)"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><let name="a" value="100"/>'
                  '<repeat times="2"><set name="a" value="a + 1"/></repeat>'
                  '<print value="a"/><print value="f(7)"/><print value="a"/>'
                  '<halt/></main></program>')
        correct = self.execute(source)
        self.assertEqual(correct, (0, b"102\n23\n102\n"))

        injected = self.execute(
            source,
            **{"compiler.native_x86._Frame.stored_registers": lambda frame: ()})
        self.assertNotEqual(injected, correct)

    def test_a_calling_function_must_not_be_treated_as_call_free(self):
        # The same program, with N2.12's call-free test forced true: f's values
        # would live in R8/R9, which the call to g destroys, so f's answer
        # changes even though every register is still saved.
        source = ('<program>'
                  '<function name="g" params="y:u64" returns="u64">'
                  '<return value="y * 2"/></function>'
                  '<function name="f" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/>'
                  '<repeat times="8"><set name="v" value="v + g(1)"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><let name="a" value="100"/>'
                  '<repeat times="2"><set name="a" value="a + 1"/></repeat>'
                  '<print value="a"/><print value="f(7)"/><print value="a"/>'
                  '<halt/></main></program>')
        correct = self.execute(source)
        self.assertEqual(correct, (0, b"102\n23\n102\n"))

        injected = self.execute(
            source, **{"compiler.native_x86._call_free_body": lambda statements: True})
        self.assertNotEqual(injected, correct)

    def test_a_coalesced_binding_of_the_wrong_parameter_changes_the_answer(self):
        # f(x, y): the leading <let> names x, so coalescing it with y -- the
        # second argument register -- must produce a different answer.
        source = ('<program><function name="f" params="x:u64, y:u64" returns="u64">'
                  '<let name="v" value="x"/>'
                  '<repeat times="2"><set name="v" value="v + 1"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="f(5, 3)"/><halt/></main></program>')
        correct = self.execute(source)
        self.assertEqual(correct, (0, b"7\n"))

        def wrong(statements, params, registers):
            if registers is None or len(params) < 2:
                return None
            return (1, statements[0].binding.id)

        injected = self.execute(source, **{"compiler.native_x86._coalesced_parameter": wrong})
        self.assertNotEqual(injected, correct)


if __name__ == "__main__":
    unittest.main()
