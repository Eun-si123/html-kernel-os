"""Loop-entry constant facts may not cross a disagreeing join or a write."""
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from compiler.ir import BinaryIR, LiteralIR, RepeatIR, SetIR, VarIR, lower
from compiler.native_x86 import _propagate_loop_constants, compile_source

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK = (1 << 64) - 1


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def fixture():
    return ('<function name="mix" params="x:u64" returns="u64">'
            '<let name="base" value="1"/><let name="scale" value="base+2"/>'
            '<let name="bias" value="scale-2"/><let name="v" value="x"/>'
            '<repeat times="64"><set name="v" value="(v ^ (v &gt;&gt; 7))*scale+bias"/>'
            '</repeat><return value="v"/></function>')


class FactsTests(unittest.TestCase):
    def test_loop_entry_constants_from_straight_line_values(self):
        ir = lower(program('<print value="mix(1)"/>', fixture()), target="linux")
        body = ir.functions[0].body
        loop = next(n for n in _propagate_loop_constants(body) if isinstance(n, RepeatIR))
        expr = loop.body[0].value
        self.assertIsInstance(expr, BinaryIR)
        self.assertEqual(expr.right.value, 1)
        self.assertEqual(expr.left.right.value, 3)
        self.assertIsInstance(expr.left.left.left, VarIR)
        original = next(n for n in body if isinstance(n, RepeatIR))
        self.assertIsInstance(original.body[0].value.right, VarIR)
        self.assertEqual(ir.budget, lower(program('<print value="mix(1)"/>', fixture()), target="linux").budget)

    def test_equal_and_disagreeing_branch_facts(self):
        for alternate in (7, 9):
            fn = ('<function name="f" params="x:u64" returns="u64">'
                  '<let name="k" value="0"/>'
                  '<if test="x == 0"><set name="k" value="7"/>'
                  f'<else><set name="k" value="{alternate}"/></else></if>'
                  '<repeat times="2"><set name="x" value="x+k"/></repeat>'
                  '<return value="x"/></function>')
            body = lower(program('<print value="f(0)"/>', fn), target="linux").functions[0].body
            loop = next(n for n in _propagate_loop_constants(body) if isinstance(n, RepeatIR))
            rhs = loop.body[0].value.right
            if alternate == 7:
                self.assertIsInstance(rhs, LiteralIR)
                self.assertEqual(rhs.value, 7)
            else:
                self.assertIsInstance(rhs, VarIR)

    def test_nested_write_invalidates_entire_loop(self):
        ir = lower(program('<let name="k" value="3"/><let name="v" value="1"/>'
                           '<repeat times="3"><set name="v" value="v*k"/>'
                           '<if test="v == 3"><repeat times="1"><set name="k" value="4"/>'
                           '</repeat></if></repeat><print value="v"/>'), target="linux")
        loop = next(n for n in _propagate_loop_constants(ir.entry) if isinstance(n, RepeatIR))
        self.assertIsInstance(loop.body[0].value.right, VarIR)


@unittest.skipUnless(HOST, "executes native Linux")
class ExecutionTests(unittest.TestCase):
    def assert_both(self, source, expected):
        with tempfile.TemporaryDirectory() as tmp:
            for enabled in (True, False):
                path = Path(tmp) / ("on" if enabled else "off")
                if enabled:
                    compile_source(source).write(path)
                else:
                    with patch("compiler.native_x86._propagate_loop_constants", side_effect=lambda nodes: nodes):
                        compile_source(source).write(path)
                result = subprocess.run([str(path)], capture_output=True, timeout=10)
                self.assertEqual((result.returncode, result.stdout, result.stderr), expected)

    def test_independent_seeded_recurrence(self):
        rng = random.Random(20261214)
        seeds = [0, 1, MASK, 1<<63] + [rng.randrange(1<<64) for _ in range(32)]
        result = []
        for v in seeds:
            for _ in range(64):
                v = ((v ^ (v >> 7))*3 + 1) & MASK
            result.append(v)
        source = program("".join(f'<print value="mix({v})"/>' for v in seeds), fixture())
        self.assert_both(source, (0, "".join(f"{v}\n" for v in result).encode(), b""))

    def test_mutable_loop_facts_zero_count_and_while(self):
        body = ('<let name="k" value="3"/><let name="v" value="1"/>'
                '<repeat times="0"><set name="k" value="9"/></repeat>'
                '<repeat times="3"><set name="v" value="v*k"/>'
                '<if test="v == 3"><set name="k" value="4"/></if></repeat>'
                '<while test="v &lt; 60" max="4"><set name="v" value="v+k"/></while>'
                '<print value="v"/><print value="k"/>')
        self.assert_both(program(body), (0, b"60\n4\n", b""))

    def test_branch_join_for_multiple_inputs(self):
        for alternate in (7, 9):
            fn = ('<function name="f" params="x:u64" returns="u64">'
                  '<let name="k" value="0"/><if test="x == 0"><set name="k" value="7"/>'
                  f'<else><set name="k" value="{alternate}"/></else></if>'
                  '<repeat times="2"><set name="x" value="x+k"/></repeat>'
                  '<return value="x"/></function>')
            self.assert_both(program('<print value="f(0)"/><print value="f(1)"/>', fn),
                             (0, f"14\n{1+2*alternate}\n".encode(), b""))

    def test_faults_and_zero_iteration(self):
        for value, code, error in (("1/z", 65, b"HTMLK_DIVIDE_BY_ZERO\n"),
                                   ("a[i]+k", 66, b"HTMLK_ARRAY_BOUNDS\n")):
            for count in (0, 1):
                body = ('<let name="z" value="0"/><let name="i" value="2"/>'
                        '<let name="k" value="3"/><array name="a" values="1,2"/>'
                        '<print value="7"/>'
                        f'<repeat times="{count}"><let name="v" value="{value}"/>'
                        '<print value="v"/></repeat>')
                self.assert_both(program(body),
                                 (code, b"7\n", error) if count else (0, b"7\n", b""))

    def test_narrow_wrapping_and_signed_constants(self):
        body = ('<let name="k" type="i32" value="-3"/>'
                '<let name="v" type="i32" value="2147483647"/>'
                '<repeat times="3"><set name="v" value="v*k"/></repeat>'
                '<print value="v"/>')
        v = 2147483647
        for _ in range(3):
            v = (v * -3) & 0xffffffff
        v = v - (1<<32) if v >= 1<<31 else v
        self.assert_both(program(body), (0, f"{v}\n".encode(), b""))
