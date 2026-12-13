"""Local scalar reuse and branch pruning preserve effects and binding identity."""
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from compiler.ir import IfIR, LetIR, RepeatIR, VarIR, lower
from compiler.native_x86 import (
    _prune_constant_branches, _reuse_scalar_expressions, compile_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK = (1 << 64) - 1


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def function(body):
    return f'<function name="f" params="x:u64" returns="u64">{body}</function>'


def ir_body(body):
    return lower(program('<print value="f(1)"/>', function(body)),
                 target="linux").functions[0].body


class SelectionTests(unittest.TestCase):
    def test_reuse_whole_expression_and_nested_subexpression(self):
        body = ir_body('<let name="a" value="x*7+3"/>'
                       '<let name="b" value="x*7+3"/>'
                       '<let name="c" value="(x*7+3)^9"/>'
                       '<return value="a+b+c"/>')
        rewritten = _reuse_scalar_expressions(body)
        self.assertIsInstance(rewritten[1].value, VarIR)
        self.assertEqual(rewritten[1].value.binding, body[0].binding)
        self.assertIsInstance(rewritten[2].value.left, VarIR)
        self.assertEqual(rewritten[2].value.left.binding, body[1].binding)
        self.assertNotIsInstance(body[1].value, VarIR)

    def test_dependency_and_holder_writes_invalidate(self):
        for change in ('<set name="x" value="x+1"/>',
                       '<set name="a" value="0"/>'):
            body = ir_body('<let name="a" value="x*7+3"/>'+change+
                           '<let name="b" value="x*7+3"/><return value="a+b"/>')
            self.assertNotIsInstance(_reuse_scalar_expressions(body)[2].value, VarIR)

    def test_no_reuse_across_control_edges_or_faulting_operations(self):
        body = ir_body('<let name="a" value="x*7+3"/>'
                       '<if test="x == 1"><set name="x" value="2"/></if>'
                       '<let name="b" value="x*7+3"/>'
                       '<let name="c" value="7/x"/><let name="d" value="7/x"/>'
                       '<return value="a+b+c+d"/>')
        changed = _reuse_scalar_expressions(body)
        self.assertNotIsInstance(changed[2].value, VarIR)
        self.assertNotIsInstance(changed[4].value, VarIR)

    def test_branch_selection_respects_short_circuit_order(self):
        for test,removed in (("1 == 1 or 1/x == 2",True),
                             ("1 == 0 and 1/x == 2",True),
                             ("1/x == 2 or 1 == 1",False),
                             ("1/x == 2 and 1 == 0",False),
                             ("not (2 &lt; 1)",True)):
            with self.subTest(test=test):
                body = ir_body(f'<if test="{test}"><return value="1"/>'
                               '<else><return value="2"/></else></if><return value="3"/>')
                result = _prune_constant_branches(body)
                self.assertEqual(not isinstance(result[0], IfIR), removed)

    def test_only_unused_pure_branch_initializers_are_cleaned_up(self):
        for tail,keep in (("",False),
                          ('<set name="k" value="5"/>',True),
                          ('<set name="x" value="x+k"/>',True)):
            entry=ir_body('<let name="k" value="3"/>'
                          '<if test="k == 3"><set name="x" value="x+1"/></if>'
                          +tail+'<return value="x"/>')
            result=_prune_constant_branches(entry)
            self.assertEqual(any(isinstance(n,LetIR) and n.binding.name=="k"
                                 for n in result),keep)
        entry=ir_body('<let name="k" value="1/x"/>'
                      '<if test="1 == 1 or k == 0"><set name="x" value="x+1"/></if>'
                      '<return value="x"/>')
        self.assertIsInstance(_prune_constant_branches(entry)[0],LetIR)

    def test_branch_facts_do_not_cross_join_or_loop(self):
        body=ir_body('<let name="k" value="1"/>'
                     '<if test="x == 1"><set name="k" value="2"/></if>'
                     '<if test="k == 1"><set name="x" value="3"/></if>'
                     '<repeat times="2"><if test="k == 1"><set name="k" value="2"/></if></repeat>'
                     '<return value="x"/>')
        result=_prune_constant_branches(body)
        self.assertIsInstance(result[1],IfIR)
        self.assertIsInstance(result[2],IfIR)
        self.assertIsInstance(result[3],RepeatIR)
        self.assertIsInstance(result[3].body[0],IfIR)


@unittest.skipUnless(HOST,"executes native Linux")
class ExecutionTests(unittest.TestCase):
    def assert_variants(self,source,expected):
        with tempfile.TemporaryDirectory() as tmp:
            for cse,branches in ((True,True),(True,False),(False,True),(False,False)):
                with self.subTest(cse=cse,branches=branches):
                    from contextlib import ExitStack
                    with ExitStack() as stack:
                        if not cse:
                            stack.enter_context(patch("compiler.native_x86._reuse_scalar_expressions",
                                                      side_effect=lambda nodes:nodes))
                        if not branches:
                            stack.enter_context(patch("compiler.native_x86._prune_constant_branches",
                                                      side_effect=lambda nodes:nodes))
                        exe=Path(tmp)/"app"
                        compile_source(source).write(exe)
                    p=subprocess.run([str(exe)],capture_output=True,timeout=10)
                    self.assertEqual((p.returncode,p.stdout,p.stderr),expected)

    def test_seeded_reuse_and_dependency_changes(self):
        rng=random.Random(20261214)
        seeds=[0,1,MASK,1<<63]+[rng.randrange(1<<64) for _ in range(32)]
        fn=function('<let name="v" value="x"/><repeat times="64">'
                    '<let name="a" value="(v ^ (v &gt;&gt; 7))*3"/>'
                    '<let name="b" value="(v ^ (v &gt;&gt; 7))*3"/>'
                    '<set name="v" value="a+b+1"/>'
                    '</repeat><return value="v"/>')
        expected=[]
        for v in seeds:
            for _ in range(64):
                v=(6*(v^(v>>7))+1)&MASK
            expected.append(v)
        self.assert_variants(program("".join(f'<print value="f({v})"/>' for v in seeds),fn),
                             (0,"".join(f"{v}\n" for v in expected).encode(),b""))

    def test_overwritten_holders_sources_and_shadowing(self):
        fn=function('<let name="a" value="x*7+3"/><let name="b" value="x*7+3"/>'
                    '<set name="b" value="8"/><let name="c" value="x*7+3"/>'
                    '<set name="x" value="x+1"/><let name="d" value="x*7+3"/>'
                    '<if test="1 == 1"><let name="a" value="x*9"/>'
                    '<set name="d" value="d+a"/></if><return value="a+b+c+d"/>')
        self.assert_variants(program('<print value="f(2)"/>',fn),(0,b"93\n",b""))

    def test_branch_short_circuit_and_fault_order(self):
        for cond,expected in (
            ("1 == 1 or 1/z == 0",(0,b"7\n1\n",b"")),
            ("1 == 0 and a[i] == 0",(0,b"7\n2\n",b"")),
            ("1/z == 0 or 1 == 1",(65,b"7\n",b"HTMLK_DIVIDE_BY_ZERO\n")),
            ("a[i] == 0 and 1 == 0",(66,b"7\n",b"HTMLK_ARRAY_BOUNDS\n")),
        ):
            body=('<let name="z" value="0"/><let name="i" value="2"/>'
                  '<array name="a" values="1,2"/><print value="7"/>'
                  f'<if test="{cond}"><print value="1"/><else><print value="2"/></else></if>')
            self.assert_variants(program(body),expected)

    def test_nested_control_transfer_and_unknown_join(self):
        fn=function('<let name="v" value="0"/><let name="k" value="1"/>'
                    '<if test="x == 0"><set name="k" value="2"/></if>'
                    '<repeat times="4"><let name="flag" value="3"/>'
                    '<if test="flag == 3"><set name="v" value="v+k"/>'
                    '<else><break/></else></if>'
                    '<if test="v == 2"><continue/></if>'
                    '<if test="v == 6"><return value="v"/></if>'
                    '</repeat><return value="v"/>')
        self.assert_variants(program('<print value="f(0)"/><print value="f(1)"/>',fn),
                             (0,b"6\n4\n",b""))

    def test_narrow_signed_values_and_type_distinctions(self):
        body=('<let name="x" type="i32" value="-2147483648"/>'
              '<let name="a" type="i32" value="x-1"/><let name="b" type="i32" value="x-1"/>'
              '<if test="x &lt; 0"><print value="a"/><print value="b"/>'
              '<else><print value="0"/></else></if>')
        self.assert_variants(program(body),(0,b"2147483647\n2147483647\n",b""))


    def test_unused_condition_initializer_still_faults_if_evaluated(self):
        fn=function('<let name="k" value="1/x"/>'
                    '<if test="1 == 1 or k == 0"><return value="7"/></if>'
                    '<return value="9"/>')
        self.assert_variants(program('<print value="f(0)"/>',fn),
                             (65,b"",b"HTMLK_DIVIDE_BY_ZERO\n"))

    def test_cse_never_reuses_array_reads_after_mutation(self):
        body=('<array name="a" values="2,3"/><let name="i" value="0"/>'
              '<let name="u" value="a[i]*7"/><store name="a" index="i" value="9"/>'
              '<let name="v" value="a[i]*7"/><print value="u"/><print value="v"/>')
        self.assert_variants(program(body),(0,b"14\n63\n",b""))
