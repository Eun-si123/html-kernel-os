"""N2.11: a one-assignment <if>/<else> lowers to CMOV instead of a data-dependent jump.

The pattern is narrow on purpose: both arms must be one assignment to the same
scalar, neither arm may fault, call or read a checked array element, and the
condition must be settable in the flags without a jump. Each positive here has a
neighbouring negative that differs by one fact, the fault cases prove the
removed branch still reports exactly what it did, and the last class injects
deliberately wrong variants to show these tests can fail.
"""
from dataclasses import replace as replace_node
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from compiler.htmlk import compile_html
from compiler.ir import CompareIR, IfIR, lower
from compiler.native_x86 import (
    _CodeGen, _select_branchless_test, _select_pure, compile_kernel_source,
    compile_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
DIVIDE_STATUS = 65
DIVIDE_MARKER = b"HTMLK_DIVIDE_BY_ZERO\n"
BOUNDS_STATUS = 66
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def loop_function(body):
    return ('<program><function name="mix" params="x:u64" returns="u64">'
            f'{body}<return value="v"/></function>'
            '<main><print value="mix(20261212)"/><halt/></main></program>')


class Region(bytes):
    """One emitted function's exact bytes, plus the branch sites it recorded.

    ``branches`` holds ``(offset within the region, "jcc" | "jmp")`` for every
    ``JMP``/``Jcc`` the assembler emitted, in final offsets. It exists so a
    test can count branches without decoding bytes, while still checking that
    the bytes at each offset really are that branch.
    """

    branches: tuple[tuple[int, str], ...] = ()


def emitted(source, name="mix"):
    """The exact bytes one emitted function occupies, with its branch sites."""
    ir = lower(source, target="linux")
    generator = _CodeGen(ir)
    generator.run()
    code = bytes(generator.asm.code)
    start = generator.asm._labels[generator._function_labels[name]]
    end = min((generator.asm._labels[item] for item in generator._helper_labels.values()),
              default=len(code))
    region = Region(code[start:end])
    region.branches = tuple((offset - start, kind) for offset, kind in generator.asm.branches
                            if start <= offset < end)
    return region


def jump_counts(code):
    """Conditional branches and unconditional jumps in one region.

    Counted from the branch sites recorded during emission, and each site is
    checked against the bytes at its own offset, so a site cannot claim a
    branch the region does not hold. A conditional branch is the long
    ``0F 8x`` form or, after N2.14's branch relaxation, the two-byte ``7x``
    form; an unconditional jump is ``E9`` or ``EB``. Both encodings are one
    branch, which is what these tests are about.
    """
    conditional = jumps = 0
    for offset, kind in code.branches:
        if kind == "jcc":
            long_form = code[offset] == 0x0F and 0x80 <= code[offset + 1] <= 0x8F
            short_form = 0x70 <= code[offset] <= 0x7F
            if not (long_form or short_form):
                raise AssertionError(f"no Jcc at {offset:#x} of the emitted function")
            conditional += 1
        else:
            if code[offset] not in (0xE9, 0xEB):
                raise AssertionError(f"no JMP at {offset:#x} of the emitted function")
            jumps += 1
    return conditional, jumps


def select_count(source, name="mix"):
    """How many <if>/<else> statements the select lowering actually took."""
    count = 0
    original = _CodeGen._emit_select

    def counting(self, node, frame):
        nonlocal count
        taken = original(self, node, frame)
        count += bool(taken)
        return taken

    ir = lower(source, target="linux")
    with patch.object(_CodeGen, "_emit_select", counting):
        generator = _CodeGen(ir)
        generator.run()
    return count


def loop_condition(source):
    ir = lower(source, target="linux")
    loop = next(node for node in ir.functions[0].body if type(node).__name__ == "RepeatIR")
    return loop.body[0].test


class EligibilityTests(unittest.TestCase):
    def test_pure_scalars_are_eligible(self):
        cases = ('<let name="a" value="3"/>',
                 '<let name="a" type="i32" value="-3"/>',
                 '<let name="a" value="(1 + 2) * 3 &gt;&gt; 1"/>',
                 '<let name="b" value="4"/><let name="a" value="b ^ 9"/>')
        for source in cases:
            ir = lower(program(source + '<print value="a"/>'), target="linux")
            node = ir.entry[0].value
            self.assertTrue(_select_pure(node), source)

    def test_calls_divisions_and_array_reads_are_not_pure(self):
        cases = ('<program><main><let name="a" value="1 / 2"/><print value="a"/></main></program>',
                 '<program><main><let name="a" value="1 % 2"/><print value="a"/></main></program>',
                 '<program><main><array name="q" type="u64" length="2"/>'
                 '<let name="a" value="q[0]"/><print value="a"/></main></program>',
                 '<program><struct name="P"><field name="x" type="u64"/></struct>'
                 '<main><let name="p" type="P"/><let name="a" value="p.x"/>'
                 '<print value="a"/></main></program>')
        for source in cases:
            ir = lower(source, target="linux")
            node = next(item for item in ir.entry if type(item).__name__ == "LetIR"
                        and item.binding.name == "a").value
            self.assertFalse(_select_pure(node), source)

    def test_a_comparison_is_a_branchless_test(self):
        source = loop_function('<let name="v" value="x"/><repeat times="4">'
                               '<if test="(v &amp; 1) == 0"><set name="v" value="v + 1"/>'
                               '<else><set name="v" value="v - 1"/></else></if></repeat>')
        condition = loop_condition(source)
        self.assertIsInstance(condition, CompareIR)
        self.assertTrue(_select_branchless_test(condition))

    def test_a_boolean_operator_is_a_branchless_test_when_every_leaf_is_pure(self):
        # N2.13 widened this: an and/or/not tree over pure comparisons now
        # materialises as 0/1 bytes, so the select covers it. A leaf that can
        # fault or call still disqualifies the whole condition.
        def condition(test):
            source = ('<program><function name="step" params="a:u64" returns="u64">'
                      '<return value="a / 2"/></function>'
                      '<function name="mix" params="x:u64" returns="u64">'
                      '<array name="q" type="u64" length="2"/>'
                      f'<let name="v" value="x"/><repeat times="4"><if test="{test}">'
                      '<set name="v" value="v + 1"/><else><set name="v" value="v - 1"/>'
                      '</else></if></repeat><return value="v"/></function>'
                      '<main><print value="mix(7)"/><halt/></main></program>')
            ir = lower(source, target="linux")
            loop = next(node for node in ir.functions[1].body
                        if type(node).__name__ == "RepeatIR")
            return loop.body[0].test

        for test in ('(v &amp; 1) == 0 and v != 0',
                     'not ((v &amp; 1) == 0 or v == 2)',
                     '((v &amp; 1) == 0 and (v &amp; 6) != 0) or (v &amp; 8) == 0'):
            self.assertTrue(_select_branchless_test(condition(test)), test)
        for test in ('step(v) == 0', '(v &amp; 1) == 0 and step(v) != 0',
                     '(v &amp; 1) == 0 or q[v] != 0'):
            self.assertFalse(_select_branchless_test(condition(test)), test)


class EncodingTests(unittest.TestCase):
    BRANCH = ('<let name="v" value="x"/><repeat times="64">'
              '<if test="(v &amp; 1) == 0"><set name="v" value="(v &gt;&gt; 1) ^ 11400714819323198485"/>'
              '<else><set name="v" value="(v * 3) + 1"/></else></if></repeat>')

    def test_the_loop_has_no_data_dependent_jump(self):
        source = loop_function(self.BRANCH)
        self.assertEqual(select_count(source), 1)
        # Only the count-down back edge is left, and no function-level JMP.
        self.assertEqual(jump_counts(emitted(source)), (1, 0))

    def test_the_same_body_without_the_if_also_has_one_jump(self):
        source = loop_function('<let name="v" value="x"/>'
                               '<repeat times="64"><set name="v" value="v * 3 + 1"/></repeat>')
        self.assertEqual(select_count(source), 0)
        self.assertEqual(jump_counts(emitted(source)), (1, 0))

    def test_both_arms_are_still_computed(self):
        code = emitted(loop_function(self.BRANCH))
        # SHR by 1 (even arm) and the LEA of the odd arm both appear inside the
        # loop. N2.12 fuses ``(v * 3) + 1`` into one LEA with a displacement
        # straight into the register that parks it (R8), and N2.13 emits the
        # shift-and-xor arm in place in the other parked register (RDX), so
        # neither arm needs the copy into RAX; both are still computed, which
        # is what this test is about.
        self.assertIn(bytes([0x48, 0xD1, 0xEA]), code)                # SHR RDX, 1
        self.assertIn(bytes([0x4F, 0x8D, 0x44, 0x49, 0x01]), code)    # LEA 1(r9,r9,2),r8
        self.assertNotIn(bytes([0x48, 0x83, 0xC0, 0x01]), code)       # ADD RAX, 1

    def test_an_if_without_an_else_keeps_its_branch(self):
        # A single conditional <set x = x + k> (k in 1, 2, 4, 8) now lowers
        # branchlessly (test_cond_increment); a different single-statement body
        # still keeps its ordinary branch.
        source = loop_function('<let name="v" value="x"/><repeat times="64">'
                               '<if test="(v &amp; 1) == 0"><set name="v" value="v + 3"/></if>'
                               '</repeat>')
        self.assertEqual(select_count(source), 0)
        self.assertGreaterEqual(jump_counts(emitted(source))[0], 2)

    def test_arms_that_assign_different_bindings_keep_their_branch(self):
        body = ('<let name="v" value="x"/><let name="w" value="1"/>'
                '<repeat times="4"><if test="(v &amp; 1) == 0"><set name="v" value="v + 1"/>'
                '<else><set name="w" value="w + 1"/></else></if></repeat>'
                '<return value="v + w"/>')
        source = ('<program><function name="mix" params="x:u64" returns="u64">' + body +
                  '</function><main><print value="mix(7)"/><halt/></main></program>')
        self.assertEqual(select_count(source), 0)

    def test_a_faulting_arm_keeps_its_branch(self):
        cases = ('<let name="v" value="x"/><let name="z" value="0"/>'
                 '<repeat times="4"><if test="(v &amp; 1) == 0">'
                 '<set name="v" value="v / z"/><else><set name="v" value="v + 1"/>'
                 '</else></if></repeat>',
                 '<array name="q" type="u64" length="3"/><let name="v" value="x"/>'
                 '<repeat times="4"><if test="(v &amp; 1) == 0">'
                 '<set name="v" value="q[v]"/><else><set name="v" value="v + 1"/>'
                 '</else></if></repeat>')
        for body in cases:
            self.assertEqual(select_count(loop_function(body)), 0, body)

    def test_a_call_in_an_arm_keeps_its_branch(self):
        source = ('<program><function name="step" params="a:u64" returns="u64">'
                  '<return value="a * 3 + 1"/></function>'
                  '<function name="mix" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/><repeat times="4">'
                  '<if test="(v &amp; 1) == 0"><set name="v" value="step(v)"/>'
                  '<else><set name="v" value="v + 1"/></else></if></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="mix(7)"/><halt/></main></program>')
        self.assertEqual(select_count(source), 0)

    def test_a_compound_condition_is_a_branchless_select(self):
        # N2.13: the five conditional branches N2.11 left in the compound kernel
        # become three `test`/`setcc` pairs folded with byte AND/OR and one
        # CMOV, so the loop keeps only its own back edge.
        source = loop_function('<let name="v" value="x"/><repeat times="8">'
                               '<if test="((v &amp; 1) == 0 and (v &amp; 6) != 0) or (v &amp; 8) == 0">'
                               '<set name="v" value="v + 1"/><else><set name="v" value="v - 1"/>'
                               '</else></if></repeat>')
        self.assertEqual(select_count(source), 1)
        code = emitted(source)
        self.assertEqual(jump_counts(code), (1, 0))
        self.assertIn(bytes([0x0F, 0x94]), code)    # SETE: (v & 1) == 0
        self.assertIn(bytes([0x0F, 0x95]), code)    # SETNE: (v & 6) != 0
        self.assertIn(bytes([0x0F, 0x44]), code)    # CMOVE RDX, R8

    def test_a_compound_condition_over_an_impure_leaf_keeps_its_branch(self):
        source = loop_function('<let name="v" value="x"/><let name="z" value="0"/>'
                               '<repeat times="4">'
                               '<if test="(v &amp; 1) == 0 or (v / z) == 0">'
                               '<set name="v" value="v + 1"/><else><set name="v" value="v - 1"/>'
                               '</else></if></repeat>')
        self.assertEqual(select_count(source), 0)
        self.assertGreaterEqual(jump_counts(emitted(source))[0], 2)

    def test_the_select_survives_being_the_last_statement_of_a_repeat(self):
        # A final if/else normally gets a duplicated count-down tail; the select
        # must take over instead, leaving a single back edge.
        source = loop_function(self.BRANCH)
        self.assertEqual(jump_counts(emitted(source)), (1, 0))
        self.assertEqual(select_count(source), 1)

    def test_the_kernel_target_is_unchanged(self):
        examples = Path(__file__).resolve().parents[1] / "examples"
        kernel_source = (examples / "kernel.html").read_text(encoding="utf-8")
        with patch("compiler.native_x86._CodeGen._select_plan", return_value=None):
            plain = compile_kernel_source(kernel_source)
        self.assertEqual(plain.obj, compile_kernel_source(kernel_source).obj)


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class ExecutionTests(unittest.TestCase):
    def execute(self, source):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "app"
            compile_source(source).write(target)
            done = subprocess.run([str(target)], capture_output=True, timeout=30)
        return done.returncode, done.stdout, done.stderr

    def reference(self, source):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            c_source = work / "program.c"
            c_source.write_text(compile_html(source, target="linux"), encoding="utf-8")
            binary = work / "c"
            built = subprocess.run(
                ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(c_source), "-o", str(binary)], capture_output=True, timeout=120)
            self.assertEqual(built.returncode, 0, built.stderr)
            done = subprocess.run([str(binary)], capture_output=True, timeout=20)
        return done.returncode, done.stdout, done.stderr

    def branch_source(self, value=20261212, times=64):
        return ('<program><function name="mix" params="x:u64" returns="u64">'
                '<let name="v" value="x"/>'
                f'<repeat times="{times}"><if test="(v &amp; 1) == 0">'
                '<set name="v" value="(v &gt;&gt; 1) ^ 11400714819323198485"/>'
                '<else><set name="v" value="(v * 3) + 1"/></else></if></repeat>'
                f'<return value="v"/></function><main><print value="mix({value})"/>'
                '<halt/></main></program>')

    def test_the_branch_kernel_matches_the_c_backend(self):
        for value in (0, 1, 2, 7, 2 ** 64 - 1):
            source = self.branch_source(value)
            self.assertEqual(self.execute(source), self.reference(source), f"value {value}")

    def test_a_selected_if_inside_a_while_and_a_for_body(self):
        source = program(
            '<let name="v" value="11"/><let name="i" value="0"/>'
            '<while test="i &lt; 6" max="6">'
            '<if test="(v &amp; 1) == 0"><set name="v" value="(v &gt;&gt; 1) ^ 3"/>'
            '<else><set name="v" value="(v * 3) + 1"/></else></if>'
            '<set name="i" value="i + 1"/></while>'
            '<for name="j" from="0" to="3">'
            '<if test="v &gt; 20"><set name="v" value="v - 7"/>'
            '<else><set name="v" value="v + 7"/></else></if></for>'
            '<print value="v"/><print value="i"/><halt/>')
        self.assertEqual(self.execute(source), self.reference(source))
        self.assertEqual(self.execute(source)[:2], (0, b"17\n6\n"))

    def test_signed_and_narrow_arms_keep_their_wrapping(self):
        source = program(
            '<let name="a" type="i32" value="-2147483647"/>'
            '<let name="b" type="u32" value="4294967295"/>'
            '<repeat times="3">'
            '<if test="a &lt; 0"><set name="a" value="a - 1"/><else><set name="a" value="a + 1"/>'
            '</else></if></repeat>'
            '<repeat times="2">'
            '<if test="b &gt; 1"><set name="b" value="b + 2"/><else><set name="b" value="b"/>'
            '</else></if></repeat>'
            '<print value="a"/><print value="b"/><halt/>')
        self.assertEqual(self.execute(source), self.reference(source))

    def test_a_zero_divisor_still_faults_where_the_select_is_refused(self):
        source = program('<let name="v" value="9"/><let name="z" value="0"/>'
                         '<repeat times="2"><if test="(v &amp; 1) == 1">'
                         '<set name="v" value="v / z"/><else><set name="v" value="v + 1"/>'
                         '</else></if></repeat><print value="v"/><halt/>')
        self.assertEqual(self.execute(source), (DIVIDE_STATUS, b"", DIVIDE_MARKER))

    def test_an_out_of_range_element_still_faults_where_the_select_is_refused(self):
        source = program('<array name="q" type="u64" length="2"/>'
                         '<let name="v" value="5"/>'
                         '<repeat times="2"><if test="(v &amp; 1) == 1">'
                         '<set name="v" value="q[v]"/><else><set name="v" value="v + 1"/>'
                         '</else></if></repeat><print value="v"/><halt/>')
        self.assertEqual(self.execute(source), (BOUNDS_STATUS, b"", BOUNDS_MARKER))

    def test_the_select_off_lowering_agrees_on_random_conditions(self):
        rng = random.Random(20261214)
        compared = 0
        for _ in range(24):
            left = rng.choice(['v &amp; 1', 'v &amp; 3', 'v &amp; 7', 'v &gt;&gt; 1',
                               'v % 5', 'v &amp; 15'])
            op = rng.choice(['==', '!=', '&gt;', '&lt;', '&gt;=', '&lt;='])
            right = rng.choice(['0', '1', '2', '3'])
            taken = rng.choice(['v + 1', 'v * 3', 'v ^ 5', '(v &gt;&gt; 1) + 2',
                                'v * 3 + 1', 'v - 1'])
            other = rng.choice(['v - 1', 'v * 5', 'v ^ 9', '(v &gt;&gt; 2) ^ 1',
                                'v + 7', 'v * 2'])
            times = rng.choice([4, 8, 16])
            source = loop_function(
                f'<let name="v" value="x"/><repeat times="{times}">'
                f'<if test="{left} {op} {right}"><set name="v" value="{taken}"/>'
                f'<else><set name="v" value="{other}"/></else></if></repeat>')
            with tempfile.TemporaryDirectory() as directory:
                work = Path(directory)
                fast, slow = work / "fast", work / "slow"
                compile_source(source).write(fast)
                with patch("compiler.native_x86._CodeGen._select_plan", return_value=None):
                    compile_source(source).write(slow)
                got = subprocess.run([str(fast)], capture_output=True, timeout=20)
                want = subprocess.run([str(slow)], capture_output=True, timeout=20)
            self.assertEqual((got.returncode, got.stdout, got.stderr),
                             (want.returncode, want.stdout, want.stderr),
                             f"{left} {op} {right}: {taken} / {other}")
            compared += 1
        self.assertEqual(compared, 24)


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class DefectInjectionTests(unittest.TestCase):
    """A deliberately wrong variant must be caught by the tests above."""

    SOURCE = ('<program><function name="mix" params="x:u64" returns="u64">'
              '<let name="v" value="x"/><repeat times="16">'
              '<if test="(v &amp; 1) == 0"><set name="v" value="(v &gt;&gt; 1) ^ 11400714819323198485"/>'
              '<else><set name="v" value="(v * 3) + 1"/></else></if></repeat>'
              '<return value="v"/></function>'
              '<main><print value="mix(20261212)"/><halt/></main></program>')

    def execute(self, source):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "app"
            compile_source(source).write(target)
            done = subprocess.run([str(target)], capture_output=True, timeout=20)
        return done.returncode, done.stdout, done.stderr

    def reference(self, source):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            c_source = work / "program.c"
            c_source.write_text(compile_html(source, target="linux"), encoding="utf-8")
            binary = work / "c"
            built = subprocess.run(
                ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(c_source), "-o", str(binary)], capture_output=True, timeout=120)
            self.assertEqual(built.returncode, 0, built.stderr)
            done = subprocess.run([str(binary)], capture_output=True, timeout=20)
        return done.returncode, done.stdout, done.stderr

    def test_the_swapped_arms_are_caught(self):
        correct = self.execute(self.SOURCE)
        self.assertEqual(correct, self.reference(self.SOURCE))
        original = _CodeGen._emit_select

        def swapped(self, node, frame):
            flipped = replace_node(node, body=node.alternative, alternative=node.body)
            return original(self, flipped, frame)

        with patch.object(_CodeGen, "_emit_select", swapped):
            injected = self.execute(self.SOURCE)
        self.assertNotEqual(injected, correct)

    def test_a_select_that_skips_the_other_arm_is_caught(self):
        correct = self.execute(self.SOURCE)
        original = _CodeGen._emit_select

        def only_taken(self, node, frame):
            plan = _CodeGen._select_plan(self, node, frame)
            if plan is None:
                return False
            taken, _ = plan
            self._emit_expr(taken.value, frame)
            frame.store(self.asm, taken.binding.id)
            return True

        with patch.object(_CodeGen, "_emit_select", only_taken):
            injected = self.execute(self.SOURCE)
        self.assertNotEqual(injected, correct)

    def test_selecting_a_faulting_arm_loses_the_fault(self):
        # The taken arm divides by a zero divisor but the condition is always
        # false, so the branchy program must not fault at all. Evaluating both
        # arms -- what an unguarded select does -- faults instead.
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/><let name="z" value="0"/>'
                  '<repeat times="4"><if test="v &gt; 1000">'
                  '<set name="v" value="v / z"/><else><set name="v" value="v + 1"/>'
                  '</else></if></repeat><return value="v"/></function>'
                  '<main><print value="mix(9)"/><halt/></main></program>')
        self.assertEqual(self.execute(source), (0, b"13\n", b""))

        def forced(generator, node, frame):
            if len(node.body) != 1 or len(node.alternative) != 1:
                return None
            taken, other = node.body[0], node.alternative[0]
            if taken.binding.id != other.binding.id:
                return None
            return taken, other

        with patch("compiler.native_x86._select_pure", return_value=True), \
                patch.object(_CodeGen, "_select_plan", autospec=True, side_effect=forced):
            injected = self.execute(source)
        self.assertEqual(injected[0], DIVIDE_STATUS)


if __name__ == "__main__":
    unittest.main()
