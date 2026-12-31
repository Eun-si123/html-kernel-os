"""Mutually exclusive paths must not be added; no unvalidated dead branches."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from compiler.htmlk import compile_html
from compiler.ir import lower
from compiler.language import CompileError, estimate_bounds, parse
from compiler.function_codegen import compile_functions

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = (ROOT/"examples/branch-budget.html").read_text()


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def kernel_form(source):
    """The same <program><main> source under the kernel root, which keeps the
    20,000-step work budget the Linux target lifts."""
    return (source.replace("<program>", '<kernel arch="x86_64">')
                  .replace("</program>", "</kernel>")
                  .replace("<main>", "<onboot>")
                  .replace("</main>", "</onboot>"))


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
        # Kernel keeps the 16384-byte static output cap.
        with self.assertRaisesRegex(CompileError,"estimated output exceeds"):
            compile_html(kernel_form(program(body(256))),target="kernel")
        # Linux lifts the static output cap: the same over-limit source
        # compiles and runs, printing the 256-byte branch's 16448 bytes.
        self.assertEqual(native(program(body(256)).replace('test="1 == 1"','test="1 == 2"')),
                         (b"b"*256+b"\n")*64)

    def test_exclusive_direct_work_and_sequential_work(self):
        branch='<repeat times="64"><repeat times="64">'+'<set name="n" value="n+1"/>'*3+'</repeat></repeat>'
        s=program('<let name="n" value="0"/><if test="n == 0">'+branch+'<else>'+branch+'</else></if><print value="n"/>')
        self.assertEqual(native(s),b"12288\n")
        self.assertEqual(native(s.replace('test="n == 0"','test="n == 1"')),b"12288\n")
        with self.assertRaisesRegex(CompileError,"estimated work exceeds"):
            compile_html(kernel_form(program('<let name="n" value="0"/>'+branch+branch+'<print value="n"/>')),target="kernel")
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
            compile_html(kernel_form(EXAMPLE.replace("choose(0)","choose(0)+choose(1)")),target="kernel")
        with self.assertRaisesRegex(CompileError,"function invocation work limit"):
            compile_html(kernel_form(EXAMPLE.replace("bump(bump(bump(n)))","bump(bump(bump(bump(bump(n)))))")),target="kernel")
        # Linux lifts the 20,000-step work budget: the same sources compile.
        compile_html(EXAMPLE.replace("choose(0)","choose(0)+choose(1)"),target="linux")
        compile_html(EXAMPLE.replace("bump(bump(bump(n)))","bump(bump(bump(bump(bump(n)))))"),target="linux")

    def test_direct_work_includes_nested_calls_and_exclusive_branches(self):
        ir = lower(EXAMPLE, target="linux")
        self.assertEqual({fn.name: fn.estimated_steps for fn in ir.functions},
                         {"bump": 66, "choose": 12803})
        self.assertEqual(ir.budget.max_function_steps, 12803)
        self.assertEqual(ir.budget.estimated_steps, 12805)
        exclusive = EXAMPLE.replace('<print value="choose(0)"/>',
            '<if test="1 == 1"><print value="choose(0)"/><else>'
            '<print value="choose(1)"/></else></if><print>done</print>')
        self.assertEqual(lower(exclusive, target="linux").budget.estimated_steps, 12807)
        for source, message in (
            (EXAMPLE.replace("choose(0)", "choose(0)+choose(1)"), "expanded function work"),
            (EXAMPLE.replace("bump(bump(bump(n)))", "bump(bump(bump(bump(bump(n)))))"),
             "function invocation work limit"),
        ):
            for check in (compile_html, lower):
                with self.subTest(check=check, message=message), self.assertRaisesRegex(
                        CompileError, message):
                    check(kernel_form(source), target="kernel")
            # Linux accepts the same over-budget source (work budget lifted).
            lower(source, target="linux")
            compile_html(source, target="linux")

    def test_record_index_and_value_calls_count_once_per_occurrence(self):
        definitions = (
            '<struct name="Row"><field name="x" type="u64"/></struct>'
            '<function name="zero" params="" returns="u64"><return value="0"/></function>'
            '<function name="read" params="" returns="u64">'
            '<array name="a" type="Row" length="1"/>'
            '<set name="a[zero()].x" value="zero()"/>'
            '<return value="a[zero()].x"/></function>')
        source = program('<print value="read()"/><halt/>', definitions)
        parsed = parse(source)
        _, costs = compile_functions(parsed.functions, parsed.structs)
        self.assertEqual(costs["read"], 6)  # three statements and three calls
        for target in ("linux", "user", "kernel"):
            text = source if target != "kernel" else source.replace(
                "program", "kernel").replace("main", "onboot")
            ir = lower(text, target=target)
            self.assertEqual(ir.function("read").estimated_steps, 6)
            self.assertEqual(ir.budget.estimated_steps, 8)

    def test_field_stores_include_all_calls_even_in_zero_trip_loops(self):
        for store in ('<set name="r.x" value="CALL"/>',
                      '<set name="rows[0].x" value="CALL"/>',
                      '<set name="rows[CALL].x" value="0"/>'):
            def chain(length, last):
                definitions = '<struct name="Row"><field name="x" type="u64"/></struct>'
                for i in range(length):
                    call = f"f{i+1}()" if i+1 < length else last
                    definitions += (
                        f'<function name="f{i}" params="" returns="u64">'
                        '<let name="r" type="Row"/><array name="rows" type="Row" length="1"/>'
                        '<repeat times="0">' + store.replace("CALL", call) +
                        '</repeat><return value="0"/></function>')
                return program('<print value="f0()"/><halt/>', definitions)

            for check in (compile_html, lower):
                with self.subTest(check=check, store=store):
                    check(kernel_form(chain(8, "0")), target="kernel")
                    with self.assertRaisesRegex(CompileError, "function call depth exceeds 8"):
                        check(kernel_form(chain(9, "0")), target="kernel")
                    # Linux lifted the depth-8 chain cap (owner decision 2026-12-31).
                    check(chain(9, "0"), target="linux")
                    # Linux allows bounded recursion (bounded at runtime by max_depth).
                    check(chain(2, "f0()"), target="linux")
                    with self.assertRaisesRegex(CompileError, "recursive function calls"):
                        check(kernel_form(chain(2, "f0()")), target="kernel")

    def test_guard_and_branch_calls_are_added_not_maxed(self):
        fn='<function name="one" params="" returns="u64"><return value="1"/></function>'
        fn+='<function name="f" params="" returns="u64"><let name="n" value="0"/><while test="one() == 1" max="3"><if test="one() == 1"><set name="n" value="one()"/><else><set name="n" value="one()+one()"/></else></if></while><return value="n"/></function>'
        _,costs=compile_functions(parse(program('<print value="f()"/>',fn)).functions)
        # let+while+return = 3; each iteration: guard 1+call 1,
        # if 1+call 1, else assignment 1+2 calls = 7.
        self.assertEqual(costs["f"],24)
        ir = lower(program('<print value="f()"/>',fn), target="linux")
        self.assertEqual(ir.function("f").estimated_steps, 24)
        self.assertEqual(ir.budget.estimated_steps, 25)
        self.assertEqual(native(program('<print value="f()"/>',fn)),b"1\n")

    def test_all_paths_are_checked_even_if_constant_condition(self):
        for bad in ('<set name="missing" value="0"/>',
                    '<repeat times="65"/>',
                    '<set name="n" value="1/0"/>'):
            s=kernel_form(program('<let name="n" value="0"/><if test="1 == 1"><set name="n" value="1"/><else>'+bad+'</else></if><print value="n"/>'))
            with self.subTest(bad=bad),self.assertRaises(CompileError):
                compile_html(s,target="kernel")
        # Linux lifts the 64-iteration cap, so times=65 is accepted there.
        compile_html(program('<let name="n" value="0"/><repeat times="65"><set name="n" value="n + 1"/></repeat><print value="n"/>'), target="linux")
        fn='<function name="f" params="" returns="u64"><if test="1 == 1"><return value="0"/><else><return value="f()"/></else></if><return value="0"/></function>'
        compile_html(program('<print value="f()"/>',fn),target="linux")
        with self.assertRaisesRegex(CompileError,"recursive function calls"):
            compile_html(kernel_form(program('<print value="f()"/>',fn)),target="kernel")

    def test_ring3_reports_stream_but_browser_keeps_eight(self):
        # Owner decision 2026-12-31: timed Ring3 has no report count cap; the
        # untimed browser guest keeps the 8-report branch-aware budget.
        from compiler.numeric_types import check_untimed_user
        body='<if test="1 == 1">'+'<print value="1"/>'*7+'<else>'+'<print value="2"/>'*7+'</else></if><print value="0"/><halt/>'
        over=body.replace('<else>','<else><print value="2"/>')
        compile_html(program(body),target="user")
        compile_html(program(over),target="user")
        check_untimed_user(program(body))
        with self.assertRaisesRegex(CompileError,"8 syscall reports"):
            check_untimed_user(program(over))


if __name__=="__main__":
    unittest.main()
