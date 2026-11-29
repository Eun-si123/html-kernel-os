"""Mutually exclusive paths must not be added; no unvalidated dead branches."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from compiler.htmlk import compile_html
from compiler.language import CompileError, estimate_bounds, parse
from compiler.function_codegen import compile_functions

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = (ROOT/"examples/branch-budget.html").read_text()


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def native(source):
    with tempfile.TemporaryDirectory() as directory:
        p=Path(directory)
        (p/"a.c").write_text(compile_html(source,target="linux"))
        for opt in ("-O0","-O2"):
            subprocess.run(["gcc","-std=c11",opt,"-Wall","-Wextra","-Werror",
                            "-fsanitize=undefined","-fno-sanitize-recover=all",
                            p/"a.c","-o",p/"a"],check=True,capture_output=True,timeout=15)
            r=subprocess.run([p/"a"],capture_output=True,timeout=5)
            if r.returncode or r.stderr:
                raise AssertionError((r.returncode,r.stderr))
            if opt=="-O0":
                first=r.stdout
            else:
                if r.stdout!=first:
                    raise AssertionError("optimizer changed output")
        return first


class BranchBoundsTests(unittest.TestCase):
    def test_exact_independent_maximums_and_loop_scaling(self):
        # Then branch prints 3 bytes; else does more work, prints 2 bytes.
        body='<let name="n" value="0"/><repeat times="3"><if test="n == 0"><print>ab</print><else><set name="n" value="1"/><print>x</print></else></if></repeat><print>z</print>'
        self.assertEqual(estimate_bounds(parse(program(body)).statements),(11,12))

    def test_exact_output_limit_both_branches_and_overflow(self):
        def body(size):
            return '<repeat times="64"><if test="1 == 1"><print>'+"a"*255+'</print><else><print>'+"b"*size+'</print></else></if></repeat>'
        s=program(body(255))
        self.assertEqual(estimate_bounds(parse(s).statements)[0],16384)
        self.assertEqual(native(s),(b"a"*255+b"\n")*64)
        with self.assertRaisesRegex(CompileError,"estimated output exceeds"):
            compile_html(program(body(256)),target="linux")

    def test_exclusive_direct_work_and_sequential_work(self):
        branch='<repeat times="64"><repeat times="64">'+'<set name="n" value="n+1"/>'*3+'</repeat></repeat>'
        s=program('<let name="n" value="0"/><if test="n == 0">'+branch+'<else>'+branch+'</else></if><print value="n"/>')
        self.assertEqual(native(s),b"12288\n")
        self.assertEqual(native(s.replace('test="n == 0"','test="n == 1"')),b"12288\n")
        with self.assertRaisesRegex(CompileError,"estimated work exceeds"):
            compile_html(program('<let name="n" value="0"/>'+branch+branch+'<print value="n"/>'),target="linux")

    def test_expanded_function_branch_calls_and_main_calls(self):
        funcs=parse(EXAMPLE).functions
        _,costs=compile_functions(funcs)
        self.assertEqual(costs,{"bump":66,"choose":12803})
        self.assertEqual(native(EXAMPLE),b"12288\n")
        self.assertEqual(native(EXAMPLE.replace("choose(0)","choose(1)")),b"12352\n")
        source=EXAMPLE.replace('<print value="choose(0)"/>',
                               '<if test="1 == 1"><print value="choose(0)"/><else><print value="choose(1)"/></else></if><print>done</print>')
        self.assertEqual(native(source),b"12288\ndone\n")
        with self.assertRaisesRegex(CompileError,"expanded function work budget"):
            compile_html(EXAMPLE.replace("choose(0)","choose(0)+choose(1)"),target="linux")
        with self.assertRaisesRegex(CompileError,"function invocation work limit"):
            compile_html(EXAMPLE.replace("bump(bump(bump(n)))","bump(bump(bump(bump(bump(n)))))"),target="linux")

    def test_guard_and_branch_calls_are_added_not_maxed(self):
        fn='<function name="one" params="" returns="u64"><return value="1"/></function>'
        fn+='<function name="f" params="" returns="u64"><let name="n" value="0"/><while test="one() == 1" max="3"><if test="one() == 1"><set name="n" value="one()"/><else><set name="n" value="one()+one()"/></else></if></while><return value="n"/></function>'
        _,costs=compile_functions(parse(program('<print value="f()"/>',fn)).functions)
        # let+while+return = 3; each iteration: guard 1+call 1,
        # if 1+call 1, else assignment 1+2 calls = 7.
        self.assertEqual(costs["f"],24)
        self.assertEqual(native(program('<print value="f()"/>',fn)),b"1\n")

    def test_all_paths_are_checked_even_if_constant_condition(self):
        for bad in ('<set name="missing" value="0"/>',
                    '<repeat times="65"/>',
                    '<set name="n" value="1/0"/>'):
            s=program('<let name="n" value="0"/><if test="1 == 1"><set name="n" value="1"/><else>'+bad+'</else></if><print value="n"/>')
            with self.subTest(bad=bad),self.assertRaises(CompileError):
                compile_html(s,target="linux")
        fn='<function name="f" params="" returns="u64"><if test="1 == 1"><return value="0"/><else><return value="f()"/></else></if><return value="0"/></function>'
        with self.assertRaisesRegex(CompileError,"recursive function"):
            compile_html(program('<print value="f()"/>',fn),target="linux")

    def test_ring3_report_limit_not_changed(self):
        body='<if test="1 == 1">'+'<print value="1"/>'*7+'<else>'+'<print value="2"/>'*7+'</else></if><print value="0"/><halt/>'
        compile_html(program(body),target="user")
        with self.assertRaisesRegex(CompileError,"8 syscall reports"):
            compile_html(program(body.replace('<else>','<else><print value="2"/>')),target="user")


if __name__=="__main__":
    unittest.main()
