"""Typed IR struct-temporary correctness (Bugs A, B and C).

What this proves
----------------
* **Bug A** — a struct-returning call used as a struct parameter argument or a
  struct ``==`` operand is bound to a hidden local at the point the source
  reaches it, never hoisted to the top of the statement:
  ``<while test=...>`` recomputes its guard every iteration, ``and``/``or`` keep
  short-circuit evaluation, and operands earlier in the same expression keep
  their left-to-right evaluation order (including a store index before its
  value).
* **Bug B** — the hidden local's name never collides with a user variable: a
  user ``htmlk_value_0`` in the same scope (declared before or after the use) or
  in an outer scope is never reported as a duplicate and never shadowed inside
  a loop or branch.
* **Bug C** — a struct array element or whole nested member compared with ``==``
  or ``!=`` evaluates its index expression exactly once, in operand order,
  instead of once per struct slot. The same single-evaluation rule holds inside
  ``and``/``or``, ``not`` and a ``<while>`` guard.
* A type-only classification probe (``<kind>``) never leaves a hidden temporary
  behind: ``pts[take(make(1, c))].x`` runs ``make`` once, not once per probe.
* The restructured loop still compiles for the user (browser) target and exports
  as bounded IR.

What this does NOT prove
------------------------
* No QEMU boot, Ring3 execution, browser v86 run or physical hardware. The
  differential oracle is generated C (GCC, ``-O2 -Wall -Wextra -Werror``) versus
  the direct x86-64 Linux ELF on the host.
"""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler import native_x86
from compiler.htmlk import compile_html
from compiler.ir import lower

ROOT = Path(__file__).resolve().parents[1]
GCC = shutil.which("gcc")
HOST_EXECUTES_X86_64_LINUX = (sys.platform.startswith("linux")
                              and platform.machine() == "x86_64")

POINT = ('<struct name="P"><field name="x" type="u64"/></struct>')


def program(body: str, structs: str = POINT, functions: str = "") -> str:
    return ('<program>' + structs + functions +
            '<main>' + body + '<print>done</print><halt/></main></program>')


MAKE = ('<function name="make" params="v:u64" returns="P">'
        '<let name="p" type="P"/><set name="p.x" value="v"/>'
        '<return value="p"/></function>')
TAKE = ('<function name="take" params="p:P" returns="u64">'
        '<return value="p.x"/></function>')


def run_generated_c(source: str, work: Path):
    c_source = work / "case.c"
    c_source.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "case_c"
    build = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_source), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if build.returncode:  # pragma: no cover - only reachable without a working gcc
        raise AssertionError("gcc rejected the generated C:\n" + build.stderr)
    return subprocess.run([str(binary)], capture_output=True, timeout=20, check=False)


def run_native(source: str, work: Path):
    binary = work / "case_native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], capture_output=True, timeout=20, check=False)


class StructTempDifferentialTests(unittest.TestCase):
    """Generated C and the direct native ELF run one source and agree."""

    def assert_parity(self, source: str, expected: bytes | None = None):
        if GCC is None or not HOST_EXECUTES_X86_64_LINUX:
            self.skipTest("needs gcc on an x86-64 Linux host")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            c = run_generated_c(source, work)
            native = run_native(source, work)
        self.assertEqual((c.returncode, c.stdout, c.stderr),
                         (native.returncode, native.stdout, native.stderr))
        if expected is not None:
            self.assertEqual(native.stdout, expected)
        return native.stdout

    # -- Bug A: while guard re-evaluated every iteration ------------------
    def test_while_struct_test_is_re_evaluated_each_iteration(self):
        """A1: ``make(n) == make(0)`` is the guard, not a value hoisted once."""
        source = (
            '<program>' + POINT +
            '<function name="make" params="v:u64" returns="P">'
            '<let name="p" type="P"/><set name="p.x" value="v"/>'
            '<return value="p"/></function>'
            '<main>'
            '<let name="n" type="u64" value="0"/>'
            '<while test="make(n) == make(0)" max="5">'
            '<print value="n"/>'
            '<set name="n" value="n + 1"/>'
            '</while>'
            '<print value="n"/><print>done</print><halt/></main></program>')
        self.assertEqual(lower(source, target="linux").entry is not None, True)
        self.assert_parity(source, b"0\n1\ndone\n")

    # -- Bug A: and/or short-circuit --------------------------------------
    MUTATING_MAKE = (
        '<function name="make" params="v:u64,c:u64[]" returns="P">'
        '<let name="p" type="P"/><set name="p.x" value="v"/>'
        '<store name="c" index="0" value="c[0] + 1"/>'
        '<return value="p"/></function>')

    def and_or_program(self, test: str) -> str:
        return program(
            '<array name="c" type="u64" length="2"/><store name="c" index="0" value="0"/>'
            '<let name="a" type="P"/><set name="a.x" value="1"/>'
            '<let name="b" type="P"/><set name="b.x" value="2"/>'
            f'<if test="{test}"><print value="1"/><else><print value="0"/></else></if>'
            '<print value="c[0]"/>',
            functions=self.MUTATING_MAKE)

    def test_and_short_circuits_struct_call_operand(self):
        """A2: the right ``make`` does not run when the left comparison is false."""
        source = self.and_or_program("make(9, c) == a and make(2, c) == b")
        self.assertEqual(lower(source, target="linux").entry is not None, True)
        self.assert_parity(source, b"0\n1\ndone\n")

    def test_or_short_circuits_struct_call_operand(self):
        """A2: the right ``make`` does not run when the left comparison is true."""
        source = self.and_or_program("make(1, c) == a or make(2, c) == b")
        self.assert_parity(source, b"1\n1\ndone\n")

    def test_or_runs_right_operand_when_left_is_false(self):
        source = self.and_or_program("make(9, c) == a or make(2, c) == b")
        self.assert_parity(source, b"1\n2\ndone\n")

    def test_three_operand_chain_keeps_short_circuit_and_order(self):
        source = self.and_or_program(
            "make(1, c) == a and (make(9, c) == b or make(2, c) == b) and make(5, c) == a")
        # make(1)->true (c=1); make(9)->false (c=2); make(2)->true (c=3);
        # make(5)->false (c=4).  The final false leaves the chain false.
        self.assert_parity(source, b"0\n4\ndone\n")

    # -- Bug A: left-to-right evaluation order ----------------------------
    def test_left_to_right_order_before_struct_temp(self):
        """A3: ``readc(c) + take(make(c))`` reads c before ``make`` mutates it."""
        structs = POINT
        functions = (
            '<function name="make" params="c:u64[]" returns="P">'
            '<let name="p" type="P"/><set name="p.x" value="c[0]"/>'
            '<store name="c" index="0" value="c[0] + 100"/>'
            '<return value="p"/></function>'
            '<function name="take" params="p:P" returns="u64">'
            '<return value="p.x"/></function>'
            '<function name="readc" params="c:u64[]" returns="u64">'
            '<return value="c[0]"/></function>')
        source = program(
            '<array name="c" type="u64" length="2"/><store name="c" index="0" value="5"/>'
            '<let name="x" type="u64" value="readc(c) + take(make(c))"/>'
            '<print value="x"/><print value="c[0]"/>',
            structs=structs, functions=functions)
        self.assert_parity(source, b"10\n105\ndone\n")

    def test_two_struct_calls_keep_argument_order(self):
        functions = (
            '<function name="make" params="v:u64,c:u64[]" returns="P">'
            '<let name="p" type="P"/><set name="p.x" value="v"/>'
            '<store name="c" index="0" value="c[0] + 1"/>'
            '<return value="p"/></function>' + TAKE)
        source = program(
            '<array name="c" type="u64" length="2"/><store name="c" index="0" value="0"/>'
            '<let name="r" type="u64" value="take(make(3, c)) + take(make(4, c))"/>'
            '<print value="r"/><print value="c[0]"/>',
            functions=functions)
        self.assert_parity(source, b"7\n2\ndone\n")

    def test_store_index_is_evaluated_before_a_struct_temporary_value(self):
        functions = (
            '<function name="readc" params="c:u64[]" returns="u64">'
            '<return value="c[0]"/></function>'
            '<function name="make" params="v:u64,c:u64[]" returns="P">'
            '<let name="p" type="P"/><set name="p.x" value="v"/>'
            '<store name="c" index="0" value="c[0] + 1"/>'
            '<return value="p"/></function>' + TAKE)
        source = program(
            '<array name="c" type="u64" length="2"/><store name="c" index="0" value="0"/>'
            '<array name="a" type="u64" length="2"/>'
            '<store name="a" index="readc(c)" value="take(make(5, c))"/>'
            '<print value="a[0]"/><print value="a[1]"/><print value="c[0]"/>',
            functions=functions)
        # index readc(c)=0 runs before make increments c to 1; a[0] receives 5.
        self.assert_parity(source, b"5\n0\n1\ndone\n")

    def test_set_field_index_is_evaluated_before_a_struct_temporary_value(self):
        structs = ('<struct name="P"><field name="x" type="u64"/></struct>')
        functions = (
            '<function name="readc" params="c:u64[]" returns="u64">'
            '<return value="c[0]"/></function>'
            '<function name="make" params="v:u64,c:u64[]" returns="P">'
            '<let name="p" type="P"/><set name="p.x" value="v"/>'
            '<store name="c" index="0" value="c[0] + 1"/>'
            '<return value="p"/></function>' + TAKE)
        source = program(
            '<array name="c" type="u64" length="2"/><store name="c" index="0" value="0"/>'
            '<array name="pts" type="P" length="2"/>'
            '<set name="pts[readc(c)].x" value="take(make(7, c))"/>'
            '<print value="pts[0].x"/><print value="pts[1].x"/><print value="c[0]"/>',
            structs=structs, functions=functions)
        self.assert_parity(source, b"7\n0\n1\ndone\n")

    # -- Bug B: hidden names never collide with user variables ------------
    def test_hidden_temp_name_avoids_same_scope_user_variable(self):
        """B1: a user ``htmlk_value_0`` is not a duplicate of the hidden temp."""
        source = (
            '<program>' + POINT + MAKE +
            '<main>'
            '<let name="htmlk_value_0" type="u64" value="7"/>'
            '<let name="a" type="P" value="make(1)"/>'
            '<if test="a == make(1)"><print value="htmlk_value_0"/></if>'
            '<print>done</print><halt/></main></program>')
        self.assertEqual(lower(source, target="linux").entry is not None, True)
        self.assert_parity(source, b"7\ndone\n")

    def test_hidden_temp_name_avoids_user_variable_declared_later(self):
        """Bug B: the hidden temp is not a duplicate of a later declaration."""
        source = (
            '<program>' + POINT + MAKE +
            '<main>'
            '<let name="a" type="P" value="make(1)"/>'
            '<if test="a == make(1)"><print value="1"/><else><print value="0"/></else></if>'
            '<let name="htmlk_value_0" type="u64" value="9"/>'
            '<print value="htmlk_value_0"/>'
            '<print>done</print><halt/></main></program>')
        self.assert_parity(source, b"1\n9\ndone\n")

    def test_hidden_temp_name_avoids_outer_scope_shadow(self):
        """B2: inside <repeat>, the user htmlk_value_0 still reads its own value."""
        source = (
            '<program>' + POINT + MAKE +
            '<main>'
            '<let name="htmlk_value_0" type="u64" value="7"/>'
            '<let name="a" type="P" value="make(1)"/>'
            '<repeat times="2">'
            '<if test="a == make(1)"><print value="htmlk_value_0"/></if>'
            '</repeat>'
            '<print value="htmlk_value_0"/>'
            '<print>done</print><halt/></main></program>')
        self.assertEqual(lower(source, target="linux").entry is not None, True)
        self.assert_parity(source, b"7\n7\n7\ndone\n")

    def test_hidden_temp_name_skips_every_spelled_user_name(self):
        """Bug B: when 0 and 1 are user variables, the hidden temp uses 2."""
        source = (
            '<program>' + POINT + MAKE + TAKE +
            '<main>'
            '<let name="htmlk_value_0" type="u64" value="10"/>'
            '<let name="htmlk_value_1" type="u64" value="20"/>'
            '<let name="a" type="P" value="make(3)"/>'
            '<repeat times="2">'
            '<let name="r" type="u64" value="take(make(4))"/>'
            '<print value="r"/>'
            '<print value="htmlk_value_0"/>'
            '<print value="htmlk_value_1"/>'
            '</repeat>'
            '<print>done</print><halt/></main></program>')
        self.assert_parity(source, b"4\n10\n20\n4\n10\n20\ndone\n")

    # -- Bug C: struct array / member index evaluated once ----------------
    C_TWO_FIELD = ('<struct name="P"><field name="x" type="u64"/>'
                   '<field name="y" type="u64"/></struct>')
    BUMP = ('<function name="bump" params="c:u64[]" returns="u64">'
            '<let name="old" type="u64" value="c[0]"/>'
            '<store name="c" index="0" value="old + 1"/>'
            '<return value="old"/></function>')

    def index_program(self, extra: str) -> str:
        return program(
            '<array name="c" type="u64" length="10"/><store name="c" index="0" value="0"/>'
            '<array name="pts" type="P" length="4"/>'
            '<set name="pts[0].x" value="5"/><set name="pts[0].y" value="6"/>'
            '<set name="pts[1].x" value="7"/><set name="pts[1].y" value="8"/>'
            '<set name="pts[2].x" value="9"/><set name="pts[2].y" value="10"/>'
            '<set name="pts[3].x" value="11"/><set name="pts[3].y" value="12"/>'
            '<let name="q" type="P"/><set name="q.x" value="5"/><set name="q.y" value="6"/>'
            + extra,
            structs=self.C_TWO_FIELD, functions=self.BUMP)

    def test_struct_array_equality_evaluates_index_once_eq(self):
        """C: ``pts[bump(c)] == q`` calls bump once, not once per field."""
        source = self.index_program(
            '<if test="pts[bump(c)] == q"><print value="1"/><else><print value="0"/></else></if>'
            '<print value="c[0]"/>')
        self.assertEqual(lower(source, target="linux").entry is not None, True)
        self.assert_parity(source, b"1\n1\ndone\n")

    def test_struct_array_equality_evaluates_index_once_neq(self):
        source = self.index_program(
            '<if test="pts[bump(c)] != q"><print value="1"/><else><print value="0"/></else></if>'
            '<print value="c[0]"/>')
        self.assert_parity(source, b"0\n1\ndone\n")

    def test_equality_with_two_indexed_operands_evaluates_each_once(self):
        """Both operands evaluate their index once, left then right: 0 then 1."""
        source = self.index_program(
            '<if test="pts[bump(c)] == pts[bump(c)]"><print value="1"/>'
            '<else><print value="0"/></else></if>'
            '<print value="c[0]"/>')
        # C compares pts[0]=(5,6) with pts[1]=(7,8): false, two bump calls.
        self.assert_parity(source, b"0\n2\ndone\n")

    def test_two_indexed_operands_with_equal_first_field_evaluate_once_each(self):
        """The second slot cannot trigger a third and fourth bump."""
        structs = self.C_TWO_FIELD
        functions = self.BUMP
        source = program(
            '<array name="c" type="u64" length="10"/><store name="c" index="0" value="0"/>'
            '<array name="pts" type="P" length="4"/>'
            '<set name="pts[0].x" value="5"/><set name="pts[0].y" value="6"/>'
            '<set name="pts[1].x" value="5"/><set name="pts[1].y" value="8"/>'
            '<set name="pts[2].x" value="5"/><set name="pts[2].y" value="8"/>'
            '<set name="pts[3].x" value="5"/><set name="pts[3].y" value="8"/>'
            '<if test="pts[bump(c)] == pts[bump(c)]"><print value="1"/>'
            '<else><print value="0"/></else></if>'
            '<print value="c[0]"/>',
            structs=structs, functions=functions)
        self.assert_parity(source, b"0\n2\ndone\n")

    def test_nested_member_equality_evaluates_index_once(self):
        """C: ``pts[bump(c)].inner == q`` reads the index once for both slots."""
        structs = ('<struct name="Inner"><field name="x" type="u64"/>'
                   '<field name="y" type="u64"/></struct>'
                   '<struct name="P"><field name="inner" type="Inner"/></struct>')
        source = program(
            '<array name="c" type="u64" length="10"/><store name="c" index="0" value="0"/>'
            '<array name="pts" type="P" length="4"/>'
            '<set name="pts[0].inner.x" value="5"/><set name="pts[0].inner.y" value="6"/>'
            '<set name="pts[1].inner.x" value="5"/><set name="pts[1].inner.y" value="8"/>'
            '<set name="pts[2].inner.x" value="5"/><set name="pts[2].inner.y" value="8"/>'
            '<set name="pts[3].inner.x" value="5"/><set name="pts[3].inner.y" value="8"/>'
            '<let name="q" type="Inner"/><set name="q.x" value="5"/><set name="q.y" value="6"/>'
            '<if test="pts[bump(c)].inner == q"><print value="1"/>'
            '<else><print value="0"/></else></if>'
            '<print value="c[0]"/>',
            structs=structs, functions=self.BUMP)
        self.assert_parity(source, b"1\n1\ndone\n")

    def test_index_temp_respects_and_short_circuit(self):
        source = self.index_program(
            '<if test="c[0] > 100 and pts[bump(c)] == q"><print value="1"/>'
            '<else><print value="0"/></else></if>'
            '<print value="c[0]"/>')
        self.assert_parity(source, b"0\n0\ndone\n")

    def test_index_temp_respects_or_short_circuit(self):
        source = self.index_program(
            '<if test="pts[0] == q or pts[bump(c)] == q"><print value="1"/>'
            '<else><print value="0"/></else></if>'
            '<print value="c[0]"/>')
        self.assert_parity(source, b"1\n0\ndone\n")

    def test_index_temp_in_not_evaluates_once(self):
        source = self.index_program(
            '<if test="not (pts[bump(c)] == q)"><print value="1"/>'
            '<else><print value="0"/></else></if>'
            '<print value="c[0]"/>')
        self.assert_parity(source, b"0\n1\ndone\n")

    def test_index_temp_in_while_guard_re_evaluates_each_iteration(self):
        source = self.index_program(
            '<let name="k" type="u64" value="0"/>'
            '<while test="pts[bump(c)] == q and k < 5" max="5">'
            '<set name="k" value="k + 1"/></while>'
            '<print value="c[0]"/><print value="k"/>')
        # Iteration 1: bump->0, pts[0]==q true, k<5 true -> k=1.
        # Iteration 2: bump->1, pts[1]!=q false -> leave loop.  c=2, k=1.
        self.assert_parity(source, b"2\n1\ndone\n")

    def test_index_temp_in_bool_local_keeps_short_circuit(self):
        source = self.index_program(
            '<let name="b" type="bool" value="pts[bump(c)] == q or pts[bump(c)] == q"/>'
            '<if test="b"><print value="1"/><else><print value="0"/></else></if>'
            '<print value="c[0]"/>')
        # Left is true with index 0, so the right operand never evaluates.
        self.assert_parity(source, b"1\n1\ndone\n")

    # -- Probe purity: classification never leaves a temp behind ----------
    def test_classification_probe_does_not_duplicate_struct_temp(self):
        """``pts[take(make(1, c))].x`` runs make once, not once per probe."""
        functions = (
            '<function name="make" params="v:u64,c:u64[]" returns="P">'
            '<let name="p" type="P"/><set name="p.x" value="v"/>'
            '<store name="c" index="0" value="c[0] + 1"/>'
            '<return value="p"/></function>' + TAKE)
        source = program(
            '<array name="c" type="u64" length="4"/><store name="c" index="0" value="0"/>'
            '<array name="pts" type="P" length="4"/>'
            '<set name="pts[1].x" value="7"/>'
            '<let name="r" type="u64" value="pts[take(make(1, c))].x"/>'
            '<print value="r"/><print value="c[0]"/>',
            functions=functions)
        self.assert_parity(source, b"7\n1\ndone\n")

    def test_struct_equality_index_probe_does_not_duplicate_temp(self):
        """``pts[bump(c)].inner == q`` runs bump once, not once per classification."""
        structs = ('<struct name="Inner"><field name="x" type="u64"/>'
                   '<field name="y" type="u64"/></struct>'
                   '<struct name="P"><field name="inner" type="Inner"/></struct>')
        source = program(
            '<array name="c" type="u64" length="10"/><store name="c" index="0" value="0"/>'
            '<array name="pts" type="P" length="4"/>'
            '<set name="pts[0].inner.x" value="5"/><set name="pts[0].inner.y" value="6"/>'
            '<let name="q" type="Inner"/><set name="q.x" value="5"/><set name="q.y" value="6"/>'
            '<if test="pts[bump(c)].inner == q"><print value="1"/>'
            '<else><print value="0"/></else></if>'
            '<print value="c[0]"/>',
            structs=structs, functions=self.BUMP)
        self.assert_parity(source, b"1\n1\ndone\n")

    def test_store_index_and_value_with_struct_temps_run_in_index_first_order(self):
        source = program(
            '<array name="c" type="u64" length="3"/><store name="c" index="0" value="0"/>'
            '<array name="a" type="u64" length="5"/>'
            '<store name="a" index="take(make(1, c))" value="take(make(2, c))"/>'
            '<print value="a[1]"/><print value="c[0]"/>',
            functions=self.MUTATING_MAKE + TAKE)
        # index make(1,c) -> c=1, index 1; value make(2,c) -> c=2, value 2.
        self.assert_parity(source, b"2\n2\ndone\n")

    # -- Restructured <while>: continue, break and the iteration cap -------
    def while_program(self, test: str, body: str, maximum: str = "10") -> str:
        return program(
            '<array name="c" type="u64" length="3"/><store name="c" index="0" value="0"/>'
            '<let name="pt" type="P"/><set name="pt.x" value="0"/>'
            '<let name="k" type="u64" value="0"/><let name="sum" type="u64" value="0"/>'
            f'<while test="{test}" max="{maximum}">{body}</while>'
            '<print value="k"/><print value="sum"/><print value="c[0]"/>',
            functions=self.MUTATING_MAKE)

    def test_restructured_while_continue_rechecks_the_guard(self):
        source = self.while_program(
            "make(k, c) == pt or k < 3",
            '<set name="k" value="k + 1"/>'
            '<if test="k == 1"><continue/></if>'
            '<set name="sum" value="sum + 1"/>')
        # k=0: make(0)==pt true -> k=1, continue; k=1: make false, k<3 true
        # -> sum=1; k=2: k<3 true -> sum=2; k=3: false, k<3 false -> exit.
        self.assert_parity(source, b"3\n2\n4\ndone\n")

    def test_restructured_while_break_exits_before_re_evaluating(self):
        source = self.while_program(
            "make(0, c) == pt",
            '<if test="k == 1"><break/></if><set name="k" value="k + 1"/>')
        # test1: make c=1 true, k=1; test2: make c=2 true, break.
        self.assert_parity(source, b"1\n0\n2\ndone\n")

    def test_restructured_while_keeps_the_iteration_cap(self):
        source = self.while_program(
            "make(0, c) == pt",
            '<set name="k" value="k + 1"/>', maximum="2")
        # The guard stays true; max=2 runs the body twice and stops without a
        # third guard evaluation (c counts the two guard evaluations).
        self.assert_parity(source, b"2\n0\n2\ndone\n")

    # -- Boolean parameter keeps short-circuit ----------------------------
    def test_bool_local_then_argument_keeps_short_circuit(self):
        functions = (
            self.MUTATING_MAKE +
            '<function name="pick" params="flag:bool" returns="u64">'
            '<if test="flag"><return value="11"/></if><return value="22"/></function>')
        source = program(
            '<array name="c" type="u64" length="2"/><store name="c" index="0" value="0"/>'
            '<let name="a" type="P"/><set name="a.x" value="1"/>'
            '<let name="b" type="P"/><set name="b.x" value="2"/>'
            '<let name="t" type="bool" value="make(1, c) == a or make(2, c) == b"/>'
            '<let name="f" type="bool" value="make(9, c) == a and make(2, c) == b"/>'
            '<print value="pick(t)"/><print value="pick(f)"/><print value="c[0]"/>',
            functions=functions)
        # t: left true, right skipped (c=1); f: left false, right skipped (c=2).
        self.assert_parity(source, b"11\n22\n2\ndone\n")

    # -- Other targets and browser export --------------------------------
    def test_restructured_while_compiles_for_kernel_and_user_targets(self):
        structs = POINT
        make = MAKE
        source_body = (
            '<let name="n" type="u64" value="0"/>'
            '<while test="make(n) == make(0)" max="5">'
            '<print value="n"/>'
            '<set name="n" value="n + 1"/>'
            '</while>'
            '<print value="n"/>')
        kernel = ('<kernel>' + structs + make + '<onboot>' + source_body +
                  '</onboot></kernel>')
        lower(kernel, target="kernel")
        native_x86.compile_kernel_source(kernel)
        user = ('<program>' + structs + make + '<main>' + source_body +
                '<print>done</print><halt/></main></program>')
        lower(user, target="user")
        native_x86.compile_user_source(user)
        from scripts.ir_export import export_source
        document = export_source(user)
        self.assertEqual(document["target"], "user")

    def test_restructured_while_with_bool_chain_exports_for_browser(self):
        source = program(
            '<let name="a" type="P"/><set name="a.x" value="1"/>'
            '<let name="n" type="u64" value="0"/>'
            '<while test="make(1) == a and n < 2" max="4">'
            '<set name="n" value="n + 1"/></while>'
            '<print value="n"/>',
            functions=MAKE)
        lower(source, target="user")
        from scripts.ir_export import export_source
        document = export_source(source)
        self.assertEqual(document["target"], "user")


if __name__ == "__main__":
    unittest.main()
