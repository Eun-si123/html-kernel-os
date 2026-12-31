"""Dead pure scalar writes must keep a select condition's reads live.

``_dead_scalar_stores`` treats an ``<if>`` whose two arms both overwrite the
same scalar (the N2.51 select shape, ``_select_overwritten_binding``) as
killing that binding's earlier value unless an arm value reads it.  The
condition is evaluated before either arm writes, so a test that reads the very
binding the arms overwrite needs the earlier value too.  The pass dropped
``reads(node.test)`` from that liveness set (introduced with N2.53, #422): in
``a = a + 1; if a == 2 then a = 10 else a = 20`` the pure prior store looked
dead, was never emitted, and the direct x86-64 backend tested a stale value --
input ``1`` printed ``20`` and input ``2`` printed ``10`` while the generated C
oracle printed ``10`` and ``20``.

These tests pin the liveness contract on the checked IR (the select shape really
is taken and the prior store stays out of the dead set) and the observable
C <-> ``--native`` parity for the minimal repro, its ``<let>``, loop, function,
nested-``<if>``, ``<elseif>``, compound-test and ``u32`` forms.  The positive
control proves the fix did not disable the pass: a select whose test reads a
different binding still deletes the preceding pure store and keeps its value.
"""
from __future__ import annotations

from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import IfIR, LetIR, RepeatIR, SetIR, lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    _dead_scalar_stores, _select_overwritten_binding, compile_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


# The audit's minimal repro: the test reads the binding the arms overwrite.
MINIMAL = program(
    '<input name="a" type="u64"/>'
    '<set name="a" value="a + 1"/>'
    '<if test="a == 2"><set name="a" value="10"/>'
    '<else><set name="a" value="20"/></else></if>'
    '<print value="a"/>')

# The prior store is a <let> instead of a <set>.
LET_BEFORE = program(
    '<input name="a" type="u64"/>'
    '<let name="v" value="a + 1"/>'
    '<if test="v == 2"><set name="v" value="10"/>'
    '<else><set name="v" value="20"/></else></if>'
    '<print value="v"/>')

# A copy <let> plus an update <set>: both prior writes were dropped.
LET_ASSIGN = program(
    '<input name="a" type="u64"/>'
    '<let name="v" value="a"/>'
    '<set name="v" value="v + 1"/>'
    '<if test="v == 2"><set name="v" value="10"/>'
    '<else><set name="v" value="20"/></else></if>'
    '<print value="v"/>')

# The fuzz seed 20270104 minimal loop form: the update reads the old value.
MIN_LOOP = program(
    '<let name="v" type="u64" value="0"/>'
    '<repeat times="1">'
    '<set name="v" value="(v &gt;&gt; 1) + 2"/>'
    '<if test="v == 2"><set name="v" value="1020"/>'
    '<else><set name="v" value="0"/></else></if>'
    '</repeat>'
    '<print value="v"/>')

# Several iterations carry the selected value back into the next update.
LOOP3 = program(
    '<let name="v" type="u64" value="0"/>'
    '<repeat times="3">'
    '<set name="v" value="(v &gt;&gt; 1) + 2"/>'
    '<if test="v == 2"><set name="v" value="1020"/>'
    '<else><set name="v" value="0"/></else></if>'
    '<print value="v"/>'
    '</repeat>'
    '<print value="v"/>')

WHILE_VARIANT = program(
    '<input name="n" type="u64"/>'
    '<let name="i" type="u64" value="0"/>'
    '<let name="v" type="u64" value="0"/>'
    '<let name="total" type="u64" value="0"/>'
    '<while test="i &lt; n">'
    '<set name="v" value="i + 1"/>'
    '<if test="v == 3"><set name="v" value="100"/>'
    '<else><set name="v" value="1"/></else></if>'
    '<set name="total" value="total + v"/>'
    '<set name="i" value="i + 1"/>'
    '</while>'
    '<print value="total"/>')

# A function body (register-home frame) goes through the same pass.
FUNCTION = (
    '<program><function name="f" params="x:u64" returns="u64">'
    '<let name="v" value="x"/>'
    '<set name="v" value="v + 1"/>'
    '<if test="v == 2"><set name="v" value="10"/>'
    '<else><set name="v" value="20"/></else></if>'
    '<return value="v"/>'
    '</function><main>'
    '<print value="f(1)"/><print value="f(2)"/>'
    '</main></program>')

# The select sits inside an outer <if> body right after the store it needs.
NESTED_IF = program(
    '<input name="a" type="u64"/>'
    '<let name="v" type="u64" value="0"/>'
    '<if test="a &lt; 3">'
    '<set name="v" value="a + 1"/>'
    '<if test="v == 2"><set name="v" value="10"/>'
    '<else><set name="v" value="20"/></else></if>'
    '</if>'
    '<else><set name="v" value="99"/></else>'
    '<print value="v"/>')

# <elseif> lowers to a nested <if> in the alternative.
ELSEIF = program(
    '<input name="a" type="u64"/>'
    '<set name="a" value="a + 1"/>'
    '<if test="a == 2"><set name="a" value="10"/></if>'
    '<elseif test="a == 3"><set name="a" value="30"/></elseif>'
    '<else><set name="a" value="40"/></else>'
    '<print value="a"/>')

# The <elseif> body holds the store followed by the select that reads it.
ELSEIF_NESTED = program(
    '<input name="a" type="u64"/>'
    '<let name="v" type="u64" value="0"/>'
    '<if test="a == 0"><set name="v" value="100"/></if>'
    '<elseif test="a &lt; 5">'
    '<set name="v" value="a + 1"/>'
    '<if test="v == 3"><set name="v" value="300"/>'
    '<else><set name="v" value="500"/></else></if>'
    '</elseif>'
    '<else><set name="v" value="900"/></else>'
    '<print value="v"/>')

# The test reads the binding through a compound expression, not a bare VarIR.
COMPOUND_TEST = program(
    '<input name="a" type="u64"/>'
    '<set name="a" value="a + 1"/>'
    '<if test="(a &amp; 3) == 2"><set name="a" value="10"/>'
    '<else><set name="a" value="20"/></else></if>'
    '<print value="a"/>')

U32_VARIANT = program(
    '<input name="a" type="u32"/>'
    '<set name="a" value="a + 1"/>'
    '<if test="a == 2"><set name="a" value="10"/>'
    '<else><set name="a" value="20"/></else></if>'
    '<print value="a"/>')

# Positive control: the test reads b, not the overwritten a, so the prior pure
# store to a stays dead and must still be removed.
POSITIVE_CONTROL = program(
    '<input name="a" type="u64"/>'
    '<input name="b" type="u64"/>'
    '<set name="a" value="a + 1"/>'
    '<if test="b == 2"><set name="a" value="10"/>'
    '<else><set name="a" value="20"/></else></if>'
    '<print value="a"/>')

# N2.51 control: an arm value reads the overwritten binding.
ARM_READS = program(
    '<input name="a" type="u64"/>'
    '<set name="a" value="a + 1"/>'
    '<if test="a == 2"><set name="a" value="a * 2"/>'
    '<else><set name="a" value="a + 3"/></else></if>'
    '<print value="a"/>')

# (source, ((stdin, expected stdout), ...)) pairs that must match the C oracle.
PARITY_CASES = (
    ("minimal", MINIMAL, ((b"0\n", b"20\n"), (b"1\n", b"10\n"),
                          (b"2\n", b"20\n"), (b"3\n", b"20\n"))),
    ("let_before", LET_BEFORE, ((b"1\n", b"10\n"), (b"2\n", b"20\n"),
                                (b"3\n", b"20\n"))),
    ("let_assign", LET_ASSIGN, ((b"1\n", b"10\n"), (b"2\n", b"20\n"),
                                (b"3\n", b"20\n"))),
    ("min_loop", MIN_LOOP, ((b"", b"1020\n"),)),
    ("loop3", LOOP3, ((b"", b"1020\n0\n1020\n1020\n"),)),
    ("while_variant", WHILE_VARIANT, ((b"0\n", b"0\n"), (b"5\n", b"104\n"),
                                      (b"2\n", b"2\n"), (b"3\n", b"102\n"))),
    ("function", FUNCTION, ((b"", b"10\n20\n"),)),
    ("nested_if", NESTED_IF, ((b"0\n", b"20\n"), (b"1\n", b"10\n"),
                              (b"2\n", b"20\n"), (b"3\n", b"99\n"))),
    ("elseif", ELSEIF, ((b"1\n", b"10\n"), (b"2\n", b"30\n"),
                        (b"0\n", b"40\n"), (b"5\n", b"40\n"))),
    ("elseif_nested", ELSEIF_NESTED, ((b"0\n", b"100\n"), (b"1\n", b"500\n"),
                                      (b"2\n", b"300\n"), (b"3\n", b"500\n"),
                                      (b"5\n", b"900\n"))),
    ("compound_test", COMPOUND_TEST, ((b"1\n", b"10\n"), (b"2\n", b"20\n"),
                                      (b"5\n", b"10\n"), (b"0\n", b"20\n"))),
    ("u32_variant", U32_VARIANT, ((b"1\n", b"10\n"), (b"2\n", b"20\n"))),
    ("positive_control", POSITIVE_CONTROL, ((b"7\n2\n", b"10\n"),
                                            (b"7\n1\n", b"20\n"))),
    ("arm_reads", ARM_READS, ((b"1\n", b"4\n"), (b"2\n", b"6\n"))),
)


def dead_store_ids(source: str) -> set[int]:
    """Every statement the pass marks dead, in <main> and in each function."""
    ir = lower(source, target="linux")
    dead = set(_dead_scalar_stores(ir.entry))
    for function in ir.functions:
        dead |= _dead_scalar_stores(function.body)
    return dead


def select_before_statement(source: str, statement_type):
    """The top-level select <if> and the statement right before it."""
    entry = lower(source, target="linux").entry
    node = next(item for item in entry if isinstance(item, IfIR))
    preceding = entry[entry.index(node) - 1]
    if not isinstance(preceding, statement_type):
        raise AssertionError(f"expected {statement_type.__name__}, got {type(preceding).__name__}")
    return node, preceding


class LivenessTests(unittest.TestCase):
    """The IR contract: a select's condition reads keep the prior value live."""

    def test_minimal_repro_is_a_select_and_keeps_its_prior_store(self):
        node, preceding = select_before_statement(MINIMAL, SetIR)
        # The test must really go through the select shortcut being fixed.
        self.assertIsNotNone(_select_overwritten_binding(node))
        self.assertEqual(_select_overwritten_binding(node)[0], preceding.binding.id)
        self.assertEqual(dead_store_ids(MINIMAL), set())
        # With the fix the pass removes nothing here: the bytes equal a build
        # with dead-store elimination disabled.
        with patch("compiler.native_x86._dead_scalar_stores", return_value=set()):
            plain = compile_source(MINIMAL).text
        self.assertEqual(compile_source(MINIMAL).text, plain)

    def test_every_condition_reading_shape_keeps_its_prior_write(self):
        for name, source in (("let_before", LET_BEFORE), ("let_assign", LET_ASSIGN),
                             ("min_loop", MIN_LOOP), ("loop3", LOOP3),
                             ("while_variant", WHILE_VARIANT),
                             ("nested_if", NESTED_IF), ("elseif_nested", ELSEIF_NESTED),
                             ("compound_test", COMPOUND_TEST),
                             ("u32_variant", U32_VARIANT)):
            with self.subTest(shape=name):
                self.assertEqual(dead_store_ids(source), set())

    def test_let_and_set_before_the_select_are_both_live(self):
        node, preceding = select_before_statement(LET_BEFORE, LetIR)
        self.assertIsNotNone(_select_overwritten_binding(node))
        self.assertEqual(_select_overwritten_binding(node)[0], preceding.binding.id)

    def test_loop_select_lives_inside_the_repeat_body(self):
        entry = lower(MIN_LOOP, target="linux").entry
        loop = next(item for item in entry if isinstance(item, RepeatIR))
        inner = [item for item in loop.body if isinstance(item, IfIR)]
        self.assertEqual(len(inner), 1)
        self.assertIsNotNone(_select_overwritten_binding(inner[0]))
        self.assertEqual(dead_store_ids(MIN_LOOP), set())

    def test_function_body_select_keeps_its_prior_writes(self):
        ir = lower(FUNCTION, target="linux")
        body = ir.functions[0].body
        node = next(item for item in body if isinstance(item, IfIR))
        self.assertIsNotNone(_select_overwritten_binding(node))
        self.assertEqual(dead_store_ids(FUNCTION), set())

    def test_elseif_chain_is_conservative(self):
        self.assertEqual(dead_store_ids(ELSEIF), set())

    def test_positive_control_still_removes_the_dead_store(self):
        entry = lower(POSITIVE_CONTROL, target="linux").entry
        node = next(item for item in entry if isinstance(item, IfIR))
        preceding = entry[entry.index(node) - 1]
        self.assertIsInstance(preceding, SetIR)
        self.assertIsNotNone(_select_overwritten_binding(node))
        # The select's test reads b, not a, so the pure store to a is dead.
        self.assertEqual(_dead_scalar_stores(entry), {id(preceding)})
        optimized = compile_source(POSITIVE_CONTROL)
        with patch("compiler.native_x86._dead_scalar_stores", return_value=set()):
            plain = compile_source(POSITIVE_CONTROL)
        self.assertLess(len(optimized.text), len(plain.text))

    def test_arm_value_read_control_still_keeps_the_prior_store(self):
        node, _ = select_before_statement(ARM_READS, SetIR)
        self.assertIsNotNone(_select_overwritten_binding(node))
        self.assertEqual(dead_store_ids(ARM_READS), set())


@unittest.skipUnless(HOST, "executes native Linux x86-64 machine code")
class ParityTests(unittest.TestCase):
    def run_native(self, source: str, stdin: bytes, optimize: bool = True):
        with tempfile.TemporaryDirectory(prefix="htmlk-dead-if-") as directory:
            exe = Path(directory) / "native"
            if optimize:
                compile_source(source).write(exe)
            else:
                with patch("compiler.native_x86._dead_scalar_stores", return_value=set()):
                    compile_source(source).write(exe)
            return subprocess.run([str(exe)], input=stdin, capture_output=True, timeout=30)

    def run_oracle(self, source: str, stdin: bytes):
        with tempfile.TemporaryDirectory(prefix="htmlk-dead-if-c-") as directory:
            work = Path(directory)
            c_path = work / "oracle.c"
            c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
            oracle = work / "oracle"
            built = subprocess.run(
                ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(c_path), "-o", str(oracle)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(built.returncode, 0, built.stderr)
            return subprocess.run([str(oracle)], input=stdin, capture_output=True, timeout=30)

    def assert_parity(self, source: str, stdin: bytes, expected: bytes):
        got = self.run_native(source, stdin)
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (0, expected, b""), source)
        plain = self.run_native(source, stdin, optimize=False)
        self.assertEqual((plain.returncode, plain.stdout, plain.stderr),
                         (got.returncode, got.stdout, got.stderr), source)
        if GCC:
            want = self.run_oracle(source, stdin)
            self.assertEqual((got.returncode, got.stdout, got.stderr),
                             (want.returncode, want.stdout, want.stderr), source)

    def test_minimal_repro_matches_c_oracle_for_inputs_1_and_2(self):
        for stdin, expected in ((b"1\n", b"10\n"), (b"2\n", b"20\n")):
            with self.subTest(stdin=stdin):
                self.assert_parity(MINIMAL, stdin, expected)

    def test_all_shapes_match_c_oracle(self):
        for name, source, inputs in PARITY_CASES:
            for stdin, expected in inputs:
                with self.subTest(shape=name, stdin=stdin):
                    self.assert_parity(source, stdin, expected)

    def test_optimized_and_pass_disabled_agree_on_every_shape(self):
        for name, source, inputs in PARITY_CASES:
            for stdin, expected in inputs:
                with self.subTest(shape=name, stdin=stdin):
                    got = self.run_native(source, stdin)
                    plain = self.run_native(source, stdin, optimize=False)
                    self.assertEqual((got.returncode, got.stdout, got.stderr),
                                     (plain.returncode, plain.stdout, plain.stderr), source)


if __name__ == "__main__":
    unittest.main()
