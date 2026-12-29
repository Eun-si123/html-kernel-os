"""N2.13: a compound condition selects without a branch, and shift-and-xor updates in place.

Two lowerings are covered here. The first widens N2.11's branchless select from
one comparison to a whole ``and``/``or``/``not`` tree over pure comparisons: each
leaf becomes a 0/1 byte with ``SETcc``, the tree is folded with byte ``AND``/
``OR``, and one ``TEST`` puts the result back in the flags for a single ``CMOV``.
The second emits ``X ^ (Y >> k)`` straight into the register that holds the
result (``MOV``/``SHR``/``XOR``) instead of computing it in RAX and copying.

Each lowering has a positive (the encoding changes), neighbouring negatives that
differ by exactly one fact (they must not change), execution cases that compare
the emitted machine code with the unchanged C backend and with an independent
Python oracle, and a defect-injection class that proves these tests can fail.
"""
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from compiler.htmlk import compile_html
from compiler.ir import BoolOpIR, CompareIR, NotIR, lower
from compiler.native_x86 import (
    CALLEE_SAVED_HOMES, RAX, RCX, RDX, R8, R9, R10, R11, R12, R13, R14, R15,
    RBX, RSI, RDI,
    SELECT_BYTE_SCRATCH, SETCC, _ALU, _Assembler, _CodeGen, _bool_bit_registers,
    _call_free_body, _make_frame, compile_kernel_source, compile_source,
    compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK = (1 << 64) - 1
ROOT = Path(__file__).resolve().parents[1]

# The compound kernel: two masks joined by ``and`` inside an ``or``.
COMPOUND = "((v &amp; 1) == 0 and (v &amp; 6) != 0) or (v &amp; 8) == 0"


from tests.test_native_select import loop_function  # noqa: E402  (shared helper)


def select_source(test, *, arms=('v + 1', 'v - 1'), times=8):
    taken, other = arms
    return loop_function(f'<let name="v" value="x"/><repeat times="{times}">'
                         f'<if test="{test}"><set name="v" value="{taken}"/>'
                         f'<else><set name="v" value="{other}"/></else></if></repeat>')


def function_of(source, name="mix"):
    return next(fn for fn in lower(source, target="linux").functions if fn.name == name)


class Region(bytes):
    """One emitted function's exact bytes, plus the branch sites it recorded."""

    branches: tuple[tuple[int, str], ...] = ()


def emitted(source, name="mix"):
    """The exact bytes one emitted function occupies, with its branch sites."""
    generator = _CodeGen(lower(source, target="linux"))
    generator.run()
    code = bytes(generator.asm.code)
    start = generator.asm._labels[generator._function_labels[name]]
    end = min((generator.asm._labels[item] for item in generator._helper_labels.values()),
              default=len(code))
    region = Region(code[start:end])
    region.branches = tuple((offset - start, kind) for offset, kind in generator.asm.branches
                            if start <= offset < end)
    return region


def condition_of(source, name="mix"):
    """The <if> test node lowered from the first branch of a loop body."""
    loop = next(node for node in function_of(source, name).body
                if type(node).__name__ == "RepeatIR")
    return loop.body[0].test


def select_count(source):
    """How many <if>/<else> statements the select lowering actually took."""
    count = 0
    original = _CodeGen._emit_select

    def counting(self, node, frame):
        nonlocal count
        taken = original(self, node, frame)
        count += bool(taken)
        return taken

    with mock.patch("compiler.native_x86._CodeGen._emit_select", counting):
        compile_source(source)
    return count


def bit_count(source):
    """How many boolean trees were materialised as 0/1 bytes."""
    count = 0
    original = _CodeGen._emit_bool_bit

    def counting(self, expr, dst, rest, frame):
        nonlocal count
        count += 1
        return original(self, expr, dst, rest, frame)

    with mock.patch("compiler.native_x86._CodeGen._emit_bool_bit", counting):
        compile_source(source)
    return count


def shift_xor_count(source):
    """How many shift-and-xor updates were emitted into their destination."""
    count = 0
    original = _CodeGen._emit_shift_xor

    def counting(self, dst, expr, frame):
        nonlocal count
        accepted = original(self, dst, expr, frame)
        count += bool(accepted)
        return accepted

    with mock.patch("compiler.native_x86._CodeGen._emit_shift_xor", counting):
        compile_source(source)
    return count


def contains_byte_alu(code, opcode):
    """True when a byte-register ALU instruction with this opcode is emitted."""
    return any(0x40 <= code[index] <= 0x4F and code[index + 1] == opcode
               and code[index + 2] & 0xC0 == 0xC0 for index in range(len(code) - 2))


def contains_shift(code, count, *, left=False):
    """True when a 64-bit SHR (or SHL) by this literal count is emitted."""
    digit = 4 if left else 5
    return any(0x40 <= code[index] <= 0x4F and code[index + 1] == 0xC1
               and code[index + 2] & 0xF8 == 0xC0 | digit << 3 and code[index + 3] == count
               for index in range(len(code) - 3))


def contains_xor_one(code):
    """True when a 0/1 byte is complemented with XOR r8, 1."""
    return any(0x40 <= code[index] <= 0x4F and code[index + 1] == 0x80
               and code[index + 2] & 0xF8 == 0xF0 and code[index + 3] == 1
               for index in range(len(code) - 3))


def jump_counts(code):
    """Conditional branches and unconditional jumps in one region.

    Counted from the branch sites recorded during emission, each checked
    against the bytes at its own offset: a conditional branch is the long
    ``0F 8x`` form or, after N2.14's relaxation, the two-byte ``7x`` form, and
    an unconditional jump is ``E9`` or ``EB``. Both encodings are one branch.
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


class WidthTests(unittest.TestCase):
    """How many byte registers a tree needs, decided from its shape alone."""

    def test_a_single_comparison_needs_one(self):
        self.assertEqual(_bool_bit_registers(condition_of(select_source("(v &amp; 6) != 0"))), 1)

    def test_a_two_leaf_tree_needs_two(self):
        self.assertEqual(_bool_bit_registers(
            condition_of(select_source("(v &amp; 1) == 0 and (v &amp; 6) != 0"))), 2)

    def test_a_flat_three_leaf_tree_still_needs_two(self):
        # The first operand accumulates straight into the result byte; each
        # later one needs one byte of its own, never one per leaf.
        self.assertEqual(_bool_bit_registers(condition_of(select_source(COMPOUND))), 2)

    def test_a_negation_costs_nothing(self):
        condition = condition_of(select_source("not ((v &amp; 1) == 0 and (v &amp; 6) != 0)"))
        self.assertIsInstance(condition, NotIR)
        self.assertEqual(_bool_bit_registers(condition), 2)

    def test_a_nested_tree_inside_a_tree_needs_one_more(self):
        condition = condition_of(select_source(
            "((v &amp; 1) == 0 and (v &amp; 6) != 0) or ((v &amp; 8) == 0 and (v &amp; 16) != 0)"))
        self.assertIsInstance(condition, BoolOpIR)
        self.assertEqual(_bool_bit_registers(condition), 3)

    def test_an_impure_leaf_has_no_width(self):
        for test in ('(v &amp; 1) == 0 or (w % v) == 0', 'q[v] != 0', 'step(v) == 0'):
            source = ('<program><function name="step" params="a:u64" returns="u64">'
                      '<return value="a / 2"/></function>'
                      '<function name="mix" params="x:u64" returns="u64">'
                      '<array name="q" type="u64" length="2"/><let name="w" value="3"/>'
                      f'<let name="v" value="x"/><repeat times="2"><if test="{test}">'
                      '<set name="v" value="v + 1"/><else><set name="v" value="v - 1"/>'
                      '</else></if></repeat><return value="v"/></function>'
                      '<main><print value="mix(7)"/><halt/></main></program>')
            self.assertIsNone(_bool_bit_registers(condition_of(source)), test)

    def test_a_bare_comparison_is_a_one_leaf_tree(self):
        condition = condition_of(select_source("v != 0"))
        self.assertIsInstance(condition, CompareIR)
        self.assertEqual(_bool_bit_registers(condition), 1)


class EligibilityTests(unittest.TestCase):
    """Which conditions and updates take the new lowerings."""

    def test_a_compound_condition_takes_the_bit_path(self):
        source = select_source(COMPOUND)
        self.assertEqual(select_count(source), 1)
        self.assertGreaterEqual(bit_count(source), 1)

    def test_a_single_comparison_keeps_the_flags_path(self):
        source = select_source("(v &amp; 6) != 0")
        self.assertEqual(select_count(source), 1)
        self.assertEqual(bit_count(source), 0)

    def test_no_spare_register_falls_back_to_the_branchy_lowering(self):
        source = select_source(COMPOUND)
        self.assertEqual(select_count(source), 1)
        with mock.patch("compiler.native_x86.SELECT_BYTE_SCRATCH", new=()):
            self.assertEqual(select_count(source), 0)

    def test_a_condition_over_a_checked_array_element_keeps_its_branch(self):
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  '<array name="q" type="u64" length="4"/>'
                  '<let name="v" value="x"/><repeat times="8">'
                  '<if test="(v &amp; 1) == 0 or q[v &amp; 3] != 0">'
                  '<set name="v" value="v + 1"/><else><set name="v" value="v - 1"/>'
                  '</else></if></repeat><return value="v"/></function>'
                  '<main><print value="mix(7)"/><halt/></main></program>')
        self.assertEqual(select_count(source), 0)
        self.assertEqual(bit_count(source), 0)

    def test_an_impure_arm_keeps_its_branch_even_with_a_pure_test(self):
        source = loop_function('<let name="v" value="x"/><let name="z" value="0"/>'
                               '<repeat times="4">'
                               f'<if test="{COMPOUND}"><set name="v" value="v / z"/>'
                               '<else><set name="v" value="v - 1"/></else></if></repeat>')
        self.assertEqual(select_count(source), 0)

    def test_a_shift_and_xor_store_takes_the_destination_form(self):
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/><let name="w" value="9"/>'
                  '<repeat times="8"><set name="v" value="w ^ (v &gt;&gt; 3)"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="mix(7)"/><halt/></main></program>')
        self.assertGreaterEqual(shift_xor_count(source), 1)

    def test_a_zero_or_overshift_count_keeps_the_general_path(self):
        for shift in ("0", "64", "65"):
            source = ('<program><function name="mix" params="x:u64" returns="u64">'
                      '<let name="v" value="x"/><let name="w" value="9"/>'
                      f'<repeat times="4"><set name="v" value="w ^ (v &gt;&gt; {shift})"/></repeat>'
                      '<return value="v"/></function>'
                      '<main><print value="mix(7)"/><halt/></main></program>')
            self.assertEqual(shift_xor_count(source), 0, shift)

    def test_a_self_referencing_update_keeps_the_general_path(self):
        # ``v = v ^ (v >> 3)`` reads the destination as the xor's left side, so
        # shifting the destination first would destroy it: refused.
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/>'
                  '<repeat times="4"><set name="v" value="v ^ (v &gt;&gt; 3)"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="mix(7)"/><halt/></main></program>')
        self.assertEqual(shift_xor_count(source), 0)

    def test_the_byte_scratch_pool_never_names_the_reserved_registers(self):
        for register in (RAX, RCX, RDX, R8):
            self.assertNotIn(register, SELECT_BYTE_SCRATCH)
        self.assertEqual(SELECT_BYTE_SCRATCH, (R9, R10, R11, RSI, RDI))

    def test_the_byte_scratch_pool_is_caller_saved_only(self):
        # The frame saves only the callee-saved homes it keeps, so a
        # callee-saved byte scratch would overwrite the caller's register.
        for register in SELECT_BYTE_SCRATCH:
            self.assertNotIn(register, CALLEE_SAVED_HOMES)

    def test_a_frame_home_is_never_chosen_as_scratch(self):
        # Six scalar locals fill the whole caller-saved pool, so no byte
        # scratch is left and the select has to fall back to a branch.
        names = ["v"] + [f"v{index}" for index in range(5)]
        body = '<let name="v" value="x"/>' + "".join(
            f'<let name="{name}" value="{index + 2}"/>' for index, name in enumerate(names[1:]))
        body += (f'<repeat times="8"><if test="{COMPOUND}">'
                 + "".join(f'<set name="{name}" value="{name} + 1"/>' for name in names)
                 + '</if></repeat>')
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  f'{body}<return value="v + v4"/></function>'
                  '<main><print value="mix(7)"/><halt/></main></program>')
        function = function_of(source)
        frame = _make_frame(function.body, function.params, register_locals=True,
                            call_free=_call_free_body(function.body))
        generator = _CodeGen(lower(source, target="linux"))
        generator.run()
        self.assertIsNone(generator._select_scratch(frame, 2))


class EncodingTests(unittest.TestCase):
    """The instructions a compound select and a shift-and-xor update emit."""

    def test_the_compound_select_has_no_branch_of_its_own(self):
        self.assertEqual(jump_counts(emitted(select_source(COMPOUND))), (1, 0))

    def test_each_leaf_becomes_a_setcc_on_its_own_mask(self):
        code = emitted(select_source(COMPOUND))
        self.assertEqual(code.count(bytes([0x0F, 0x94]))      # SETE  (v & 1) == 0
                         + code.count(bytes([0x0F, 0x95])),   # SETNE (v & 6) != 0
                         3)

    def test_the_tree_is_folded_with_byte_alu_and_one_test(self):
        code = emitted(select_source(COMPOUND))
        self.assertTrue(contains_byte_alu(code, 0x21))      # AND r8, r8
        self.assertTrue(contains_byte_alu(code, 0x09))      # OR  r8, r8
        self.assertIn(bytes([0x0F, 0x44]), code)            # CMOVE RDX, R8

    def test_a_negated_tree_complements_its_byte(self):
        plain = emitted(select_source("((v &amp; 1) == 0 and (v &amp; 6) != 0)"))
        negated = emitted(select_source("not ((v &amp; 1) == 0 and (v &amp; 6) != 0)"))
        self.assertTrue(contains_xor_one(negated))                 # XOR r8, 1
        self.assertFalse(contains_xor_one(plain))
        self.assertEqual(jump_counts(negated), (1, 0))

    def test_the_shift_and_xor_arm_is_written_into_the_parked_register(self):
        code = emitted(select_source("(v &amp; 1) == 0",
                                     arms=("(v &gt;&gt; 1) ^ 7", "v * 3 + 1")))
        self.assertIn(bytes([0x48, 0xD1, 0xEA]), code)            # SHR RDX, 1
        self.assertNotIn(bytes([0x48, 0xD1, 0xE8]), code)         # no SHR RAX, 1

    def test_an_element_update_shifts_in_place(self):
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  '<array name="a" type="u64" length="4"/>'
                  '<store name="a" index="0" value="x"/>'
                  '<store name="a" index="1" value="x ^ 3"/>'
                  '<repeat times="8">'
                  '<store name="a" index="2" value="a[0] + a[1]"/>'
                  '<store name="a" index="3" value="a[2] ^ (a[1] &gt;&gt; 7)"/>'
                  '<store name="a" index="0" value="a[3] * 3"/>'
                  '<store name="a" index="1" value="a[2] ^ (a[0] &gt;&gt; 11)"/>'
                  '</repeat><return value="a[0] ^ a[1]"/></function>'
                  '<main><print value="mix(7)"/><halt/></main></program>')
        code = emitted(source)
        self.assertTrue(contains_shift(code, 7))                 # SHR home(a1), 7
        self.assertTrue(contains_shift(code, 11))                # SHR home(a0), 11
        # The old shape copied each shifted value out of the home into RAX,
        # shifted, and copied back: two extra moves per element update.
        self.assertFalse(contains_shift(code, 7, left=True))

    def test_a_fixed_count_repeat_keeps_exactly_one_back_edge(self):
        for test in (COMPOUND, "(v &amp; 1) == 0", "not ((v &amp; 1) == 0)"):
            self.assertEqual(jump_counts(emitted(select_source(test))), (1, 0), test)

    def test_the_ring3_and_kernel_targets_never_reach_the_new_lowerings(self):
        def refuse(*arguments, **keywords):
            raise AssertionError("N2.13 lowering ran on a non-Linux target")

        examples = ROOT / "examples"
        user = (examples / "user-programs" / sorted(
            (examples / "user-programs").glob("*.html"))[0].name).read_text(encoding="utf-8")
        kernel = (examples / "kernel.html").read_text(encoding="utf-8")
        expected_user = compile_user_source(user).image
        expected_kernel = compile_kernel_source(kernel).obj
        with mock.patch("compiler.native_x86._CodeGen._emit_bool_bit", refuse), \
                mock.patch("compiler.native_x86._CodeGen._emit_shift_xor", refuse):
            self.assertEqual(compile_user_source(user).image, expected_user)
            self.assertEqual(compile_kernel_source(kernel).obj, expected_kernel)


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

    def test_a_callee_saved_select_scratch_never_clobbers_the_caller(self):
        # With the caller-saved spares full, the byte scratch pool used to
        # fall through to callee-saved registers the frame never saves,
        # overwriting the caller's callee-saved homes across the call.
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  '<let name="a" value="x"/><let name="b" value="3"/>'
                  '<let name="c" value="4"/><let name="d" value="5"/>'
                  '<let name="e" value="0"/><repeat times="8">'
                  '<if test="(a &gt; b and c &lt; d)"><set name="e" value="a"/>'
                  '<else><set name="e" value="c"/></else></if>'
                  '<set name="a" value="a + b"/><set name="b" value="b + c"/>'
                  '<set name="c" value="c + d"/><set name="d" value="d + e"/>'
                  '</repeat><return value="a + b + c + d + e"/></function>'
                  '<main><let name="p" value="11"/><let name="q" value="22"/>'
                  '<let name="r" value="33"/><let name="s" value="44"/>'
                  '<let name="t" value="55"/><let name="u" value="66"/>'
                  '<let name="v" value="77"/><print value="mix(2)"/>'
                  '<set name="p" value="p + q"/><set name="q" value="q + r"/>'
                  '<set name="r" value="r + s"/><set name="s" value="s + t"/>'
                  '<set name="t" value="t + u"/><set name="u" value="u + v"/>'
                  '<set name="v" value="v + p"/>'
                  '<print value="p + q + r + s + t + u + v"/>'
                  '</main></program>')
        self.assertEqual(self.both(source).stdout, b"5164\n638\n")

    def test_every_branch_combination_of_the_compound_kernel(self):
        # 0..16 walk the masks; 8 is the only small value with (v & 1) == 0 and
        # (v & 6) == 0, 10 and 12 reach the shift arm through the middle mask.
        for value in (0, 1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12, 14, 15, 16,
                      2 ** 63, 2 ** 64 - 1):
            source = select_source(COMPOUND, times=16,
                                   arms=("(v &gt;&gt; 1) ^ 11400714819323198485",
                                         "(v * 3) + 1")).replace(
                '<print value="mix(20261212)"/>', f'<print value="mix({value})"/>')
            self.assertEqual(self.both(source).returncode, 0, value)

    def test_a_nested_tree_over_signed_and_unsigned_values(self):
        cases = (
            ("u64", "((v &amp; 1) == 0 and (v * 3) &lt; 100) or (v &amp; 8) == 0", "0"),
            ("i64", "not ((v &lt; 0 or v == 5) and (u64(v) &amp; 4) != 0)", "-9"),
            ("u32", "((v &amp; 3) == 0 or (v % 7) == 1) and (v &amp; 16) == 0", "4294967295"),
            ("i32", "(v &gt;= 0 and (u32(v) &amp; 2) == 0) or (v &lt; -7)", "-2147483648"),
        )
        for type_, test, value in cases:
            source = (f'<program><function name="mix" params="x:{type_}" returns="{type_}">'
                      f'<let name="v" value="x"/><repeat times="12">'
                      f'<if test="{test}"><set name="v" value="{type_}(v * 5 + 3)"/>'
                      f'<else><set name="v" value="{type_}(v - 2)"/></else></if></repeat>'
                      '<return value="v"/></function>'
                      f'<main><print value="mix({value})"/><halt/></main></program>')
            self.assertEqual(self.both(source).returncode, 0, test)

    def test_a_random_corpus_of_compound_conditions_matches_the_c_backend(self):
        rng = random.Random(20261213)
        masks = (1, 2, 4, 6, 8, 12, 16, 31)

        def leaf():
            mask = rng.choice(masks)
            joiner = rng.choice(("==", "!=", "&lt;", "&gt;", "&lt;=", "&gt;="))
            return f"(v &amp; {mask}) {joiner} {rng.choice((0, 1, 2, 4, 6, 8))}"

        def tree(depth=0):
            if depth >= 2 or rng.random() < 0.5:
                return leaf()
            if rng.random() < 0.2:
                return f"not ({tree(depth + 1)})"
            joiner = "and" if rng.random() < 0.5 else "or"
            return f"({tree(depth + 1)} {joiner} {tree(depth + 1)})"

        for _ in range(8):
            test = tree()
            taken = rng.choice(("v + 1", "v * 3", "(v &gt;&gt; 2) ^ 5", "v - 3"))
            other = rng.choice(("v ^ 9", "v * 5 + 1", "v - 1"))
            source = loop_function(f'<let name="v" value="x"/><repeat times="10">'
                                   f'<if test="{test}"><set name="v" value="{taken}"/>'
                                   f'<else><set name="v" value="{other}"/></else></if></repeat>')
            self.assertEqual(self.both(source).returncode, 0, test)

    def test_shift_and_xor_element_updates_match_an_independent_oracle(self):
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  '<array name="a" type="u64" length="4"/>'
                  '<store name="a" index="0" value="x"/>'
                  '<store name="a" index="1" value="x ^ 3"/>'
                  '<repeat times="8">'
                  '<store name="a" index="2" value="a[0] + a[1]"/>'
                  '<store name="a" index="3" value="a[2] ^ (a[1] &gt;&gt; 7)"/>'
                  '<store name="a" index="0" value="a[3] * 3"/>'
                  '<store name="a" index="1" value="a[2] ^ (a[0] &gt;&gt; 11)"/>'
                  '</repeat><return value="a[0] ^ a[1]"/></function>'
                  '<main><print value="mix(7)"/><halt/></main></program>')
        a = [7, 7 ^ 3, 0, 0]
        for _ in range(8):
            a[2] = (a[0] + a[1]) & MASK
            a[3] = (a[2] ^ (a[1] >> 7)) & MASK
            a[0] = (a[3] * 3) & MASK
            a[1] = (a[2] ^ (a[0] >> 11)) & MASK
        self.assertEqual(self.both(source).stdout, f"{(a[0] ^ a[1]) & MASK}\n".encode())

    def test_a_self_referencing_element_update_matches_the_c_backend(self):
        # ``a[1] = a[2] ^ (a[1] >> 7)`` reads the destination element's own
        # value: the form is exact only because the shift's copy is that read.
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  '<array name="a" type="u64" length="3"/>'
                  '<store name="a" index="0" value="x"/>'
                  '<store name="a" index="1" value="7"/>'
                  '<repeat times="8">'
                  '<store name="a" index="1" value="a[2] ^ (a[1] &gt;&gt; 7)"/>'
                  '<store name="a" index="2" value="a[0] ^ (a[2] &gt;&gt; 3)"/>'
                  '<store name="a" index="0" value="a[1] ^ (a[0] &gt;&gt; 11)"/>'
                  '</repeat><return value="a[0] + a[1] + a[2]"/></function>'
                  '<main><print value="mix(99)"/><halt/></main></program>')
        a = [99, 7, 0]
        for _ in range(8):
            a[1] = (a[2] ^ (a[1] >> 7)) & MASK
            a[2] = (a[0] ^ (a[2] >> 3)) & MASK
            a[0] = (a[1] ^ (a[0] >> 11)) & MASK
        self.assertEqual(self.both(source).stdout, f"{sum(a) & MASK}\n".encode())

    def test_the_first_and_last_accepted_shift_counts(self):
        for count in (1, 63):
            source = ('<program><function name="mix" params="x:u64" returns="u64">'
                      '<let name="v" value="x"/><let name="w" value="3"/>'
                      f'<repeat times="4"><set name="v" value="w ^ (v &gt;&gt; {count})"/>'
                      '<set name="v" value="v ^ (x &gt;&gt; 1)"/></repeat>'
                      '<return value="v"/></function>'
                      '<main><print value="mix(18446744073709551615)"/><halt/></main></program>')
            self.assertGreaterEqual(shift_xor_count(source), 1, count)
            self.assertEqual(self.both(source).returncode, 0, count)

    def test_the_rejected_shapes_still_produce_the_right_value(self):
        for expression in ("v ^ (v &gt;&gt; 3)", "v ^ (v &gt;&gt; 0)", "v ^ (v &gt;&gt; 64)",
                           "v ^ ((v * 3) &gt;&gt; 5)", "w ^ (v &gt;&gt; 3)"):
            source = ('<program><function name="mix" params="x:u64" returns="u64">'
                      '<let name="v" value="x"/><let name="w" value="9"/>'
                      f'<repeat times="6"><set name="v" value="{expression}"/></repeat>'
                      '<return value="v"/></function>'
                      '<main><print value="mix(20261212)"/><halt/></main></program>')
            self.assertEqual(self.both(source).returncode, 0, expression)

    def test_a_condition_with_no_spare_register_still_runs_correctly(self):
        source = select_source(COMPOUND, times=16,
                               arms=("(v &gt;&gt; 1) ^ 11400714819323198485", "(v * 3) + 1"))
        expected = self.both(source).stdout
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "app"
            with mock.patch("compiler.native_x86.SELECT_BYTE_SCRATCH", new=()):
                compile_source(source).write(target)
            done = subprocess.run([str(target)], capture_output=True, timeout=20)
        self.assertEqual((done.returncode, done.stdout), (0, expected))


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class DefectInjectionTests(unittest.TestCase):
    """A deliberately wrong variant must be caught by the tests above."""

    SOURCE = select_source(COMPOUND, times=16,
                           arms=("(v &gt;&gt; 1) ^ 11400714819323198485", "(v * 3) + 1"))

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

    def test_a_wrong_setcc_condition_changes_the_answer(self):
        correct = self.execute(self.SOURCE)
        self.assertEqual(correct[0], 0)
        wrong = dict(SETCC)
        wrong["e"] = SETCC["ne"]
        injected = self.execute(self.SOURCE, **{"compiler.native_x86.SETCC": wrong})
        self.assertNotEqual(injected, correct)

    def test_folding_an_or_as_an_and_changes_the_answer(self):
        correct = self.execute(self.SOURCE)
        wrong = dict(_ALU)
        wrong["or"] = wrong["and"]
        injected = self.execute(self.SOURCE, **{"compiler.native_x86._ALU": wrong})
        self.assertNotEqual(injected, correct)

    def test_charging_the_bit_path_with_rax_changes_the_answer(self):
        # RAX is the emitter's own scratch: the next leaf's operands are
        # lowered through it, so a condition byte kept there is destroyed.
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/><let name="w" value="3"/>'
                  '<repeat times="12">'
                  '<if test="(v &amp; 1) == 0 and (w * v) &gt; 4">'
                  '<set name="v" value="(v &gt;&gt; 1) ^ 11400714819323198485"/>'
                  '<else><set name="v" value="(v * 3) + 1"/></else></if></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="mix(20261212)"/><halt/></main></program>')
        correct = self.execute(source)
        self.assertEqual(correct[0], 0)
        injected = self.execute(
            source, **{"compiler.native_x86._CodeGen._select_scratch":
                       lambda self, frame, count: (RAX, RCX)})
        self.assertNotEqual(injected, correct)

    def test_a_condition_sharing_a_parked_arm_register_changes_the_answer(self):
        correct = self.execute(self.SOURCE)
        self.assertEqual(correct[0], 0)
        injected = self.execute(
            self.SOURCE, **{"compiler.native_x86._CodeGen._select_scratch":
                            lambda self, frame, count: (RDX, R8)})
        self.assertNotEqual(injected, correct)

    def test_a_shift_in_the_wrong_direction_changes_the_answer(self):
        source = ('<program><function name="mix" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/><let name="w" value="9"/>'
                  '<repeat times="8"><set name="v" value="w ^ (v &gt;&gt; 3)"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="mix(20261212)"/><halt/></main></program>')
        correct = self.execute(source)
        self.assertEqual(correct[0], 0)
        original = _Assembler.shift_imm

        def mirrored(self, reg, left, count):
            return original(self, reg, left=not left, count=count)

        injected = self.execute(
            source, **{"compiler.native_x86._Assembler.shift_imm": mirrored})
        self.assertNotEqual(injected, correct)


if __name__ == "__main__":
    unittest.main()
