"""Hoist only invariant, nonfaulting prefix declarations of fixed repeats."""
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from compiler.ir import LetIR, RepeatIR, WhileIR, lower
from compiler.native_x86 import _hoist_invariant_prefix, compile_source

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK = (1 << 64) - 1


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def fixture():
    return ('<function name="mix" params="x:u64" returns="u64">'
            '<let name="v" value="x"/><repeat times="64">'
            '<let name="key" value="x ^ (x &gt;&gt; 17)"/>'
            '<let name="bias" value="key * 5 + 7"/>'
            '<set name="v" value="(v ^ (v &gt;&gt; 7)) + bias"/>'
            '</repeat><return value="v"/></function>')


class SelectionTests(unittest.TestCase):
    def test_dependent_prefix_moves_in_order_without_mutating_source_ir(self):
        ir = lower(program('<print value="mix(1)"/>', fixture()), target="linux")
        original = ir.functions[0].body
        result = _hoist_invariant_prefix(original)
        self.assertEqual([n.binding.name for n in result[:3]], ["v", "key", "bias"])
        self.assertIsInstance(result[3], RepeatIR)
        self.assertEqual(len(result[3].body), 1)
        self.assertEqual(result[1].binding, original[1].body[0].binding)
        self.assertEqual(result[2].binding, original[1].body[1].binding)
        self.assertEqual(result[1].weight, original[1].weight)
        self.assertEqual(len(original[1].body), 3)

    def test_modified_inputs_and_reassigned_locals_do_not_move(self):
        for tail in ('<set name="x" value="x+1"/>',
                     '<if test="x == 2"><set name="x" value="3"/></if>',
                     '<set name="k" value="k+1"/>'):
            source = program('<let name="x" value="2"/><repeat times="3">'
                             '<let name="k" value="x*5+7"/>'+tail+
                             '<print value="k"/></repeat>')
            entry = lower(source, target="linux").entry
            result = _hoist_invariant_prefix(entry)
            self.assertIsInstance(result[1], RepeatIR)
            self.assertIsInstance(result[1].body[0], LetIR)

    def test_index_and_effectful_prefixes_remain_in_loop(self):
        for expr in ("i*3", "1/x", "a[x]", "f(x)"):
            source = program('<let name="x" value="1"/><array name="a" values="1,2"/>'
                             '<for name="i" from="0" to="2">'
                             f'<let name="k" value="{expr}"/><print value="k"/></for>',
                             '<function name="f" params="x:u64" returns="u64">'
                             '<return value="x+1"/></function>')
            result = _hoist_invariant_prefix(lower(source,target="linux").entry)
            loop = next(n for n in result if isinstance(n, RepeatIR))
            self.assertIsInstance(loop.body[0], LetIR)

    def test_zero_one_and_while_are_not_hoisted(self):
        for start,end,kind in (
            ('<repeat times="0">','</repeat>',RepeatIR),
            ('<repeat times="1">','</repeat>',RepeatIR),
            ('<while test="x == 0" max="3">','</while>',WhileIR),
        ):
            entry = lower(program('<let name="x" value="2"/>'+start+
                          '<let name="k" value="x*5+7"/><print value="k"/>'+end+
                          '<print value="x"/>'),target="linux").entry
            result = _hoist_invariant_prefix(entry)
            self.assertIsInstance(result[1],kind)
            self.assertIsInstance(result[1].body[0],LetIR)


@unittest.skipUnless(HOST, "executes native Linux")
class ExecutionTests(unittest.TestCase):
    def assert_both(self, source, expected):
        with tempfile.TemporaryDirectory() as tmp:
            for enabled in (True,False):
                path=Path(tmp)/("on" if enabled else "off")
                if enabled:
                    compile_source(source).write(path)
                else:
                    with patch("compiler.native_x86._hoist_invariant_prefix",side_effect=lambda nodes:nodes):
                        compile_source(source).write(path)
                result=subprocess.run([str(path)],capture_output=True,timeout=10)
                self.assertEqual((result.returncode,result.stdout,result.stderr),expected)

    def test_independent_recurrence(self):
        rng=random.Random(20261214)
        seeds=[0,1,MASK,1<<63]+[rng.randrange(1<<64) for _ in range(32)]
        expected=[]
        for x in seeds:
            bias=((x^(x>>17))*5+7)&MASK
            v=x
            for _ in range(64):
                v=((v^(v>>7))+bias)&MASK
            expected.append(v)
        self.assert_both(program("".join(f'<print value="mix({x})"/>' for x in seeds),fixture()),
                         (0,"".join(f"{v}\n" for v in expected).encode(),b""))

    def test_nested_loop_recomputes_on_each_outer_iteration(self):
        fn=('<function name="f" params="x:u64" returns="u64">'
            '<let name="v" value="0"/><repeat times="3">'
            '<set name="x" value="x+1"/><repeat times="4">'
            '<let name="k" value="x*5+7"/><set name="v" value="v+k"/>'
            '</repeat></repeat><return value="v"/></function>')
        self.assert_both(program('<print value="f(2)"/><print value="f(5)"/>',fn),
                         (0,b"324\n504\n",b""))

    def test_indexed_repeat_and_shadowed_binding(self):
        fn=('<function name="f" params="x:u64" returns="u64">'
            '<let name="k" value="x+1"/><let name="v" value="0"/>'
            '<for name="i" from="1" to="4"><let name="k" value="x*3+1"/>'
            '<set name="v" value="v+k+i"/></for><return value="v+k"/></function>')
        self.assert_both(program('<print value="f(2)"/>',fn),(0,b"41\n",b""))

    def test_continue_break_and_branch_guard(self):
        fn=('<function name="f" params="x:u64" returns="u64">'
            '<let name="v" value="0"/><let name="i" value="0"/>'
            '<if test="x != 0"><repeat times="5">'
            '<let name="k" value="x*3+1"/><set name="i" value="i+1"/>'
            '<if test="i == 2"><continue/></if><if test="i == 4"><break/></if>'
            '<set name="v" value="v+k"/></repeat></if><return value="v"/></function>')
        self.assert_both(program('<print value="f(0)"/><print value="f(3)"/>',fn),
                         (0,b"0\n20\n",b""))

    def test_fault_order_and_zero_iterations(self):
        for count in (0,3):
            body=('<let name="z" value="0"/><let name="i" value="2"/>'
                  '<array name="a" values="1,2"/><print value="7"/>'
                  f'<repeat times="{count}"><let name="k" value="1/z"/>'
                  '<print value="a[i]+k"/></repeat>')
            self.assert_both(program(body),
                             (65,b"7\n",b"HTMLK_DIVIDE_BY_ZERO\n") if count else (0,b"7\n",b""))

    def test_signed_narrow_wrapping(self):
        fn=('<function name="f" params="x:i32" returns="i32">'
            '<let name="v" type="i32" value="0"/><repeat times="3">'
            '<let name="k" type="i32" value="x*5+7"/>'
            '<set name="v" value="v+k"/></repeat><return value="v"/></function>')
        x=2147483647
        want=(3*(x*5+7)) & 0xffffffff
        if want>=1<<31:
            want-=1<<32
        self.assert_both(program('<print value="f(i32(2147483647))"/>',fn),
                         (0,f"{want}\n".encode(),b""))
