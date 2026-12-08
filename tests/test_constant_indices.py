"""Check constant-index analysis against actual native integer semantics."""
from pathlib import Path
import random
import subprocess
import tempfile
import unittest

from compiler.htmlk import compile_html, CompileError


def source(body, funcs=""):
    return f"<program>{funcs}<main>{body}</main></program>"


def execute(src, opt="-O2"):
    with tempfile.TemporaryDirectory() as directory:
        p = Path(directory)
        (p / "a.c").write_text(compile_html(src, target="linux"))
        subprocess.run(["gcc", "-std=c11", opt, "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-fno-sanitize-recover=all",
                        p / "a.c", "-o", p / "a"], check=True, capture_output=True, timeout=20)
        return subprocess.run([p / "a"], capture_output=True, timeout=5)


class ConstantIndexTests(unittest.TestCase):
    def test_arithmetic_indices_rejected_early(self):
        for expr in ("1+1", "2-3", "1<<63", "u32(4294967295)*2",
                     "u64(i32(-7)/3)", "u32(i32(-7)%3)", "1|2"):
            for stmt in (f'<print value="a[{expr}]"/>',
                         f'<store name="a" index="{expr}" value="5"/><print value="0"/>'):
                with self.subTest(expr=expr, stmt=stmt), self.assertRaisesRegex(CompileError, "out of bounds"):
                    compile_html(source('<array name="a" values="10,20"/>'+stmt), target="linux")

    def test_native_success_and_runtime_guards(self):
        body = '<array name="a" values="10,20"/>'
        expressions = ("3-2", "u32(4294967295)+1", "1<<64", "u64(i32(-7)/-7)",
                       "u32(i32(-2147483648)/-1)+2147483649", "u32(~u32(4294967295))")
        for expr in expressions:
            body += f'<print value="a[{expr}]"/>'
        body += '<store name="a" index="(2*3)%5" value="99"/><print value="a[1]"/>'
        src = source(body)
        self.assertIn("htmlk_checked_index", compile_html(src, target="linux"))
        for opt in ("-O0", "-O2"):
            r = execute(src, opt)
            self.assertEqual((r.returncode, r.stdout, r.stderr),
                             (0, b"20\n10\n10\n20\n20\n10\n99\n", b""))

    def test_runtime_faults_not_folded_away(self):
        for expr, prelude, code, marker in [
            ("n+1", '<let name="n" value="1"/>', 66, b"HTMLK_ARRAY_BOUNDS"),
            ("1/(2-2)", "", 65, b"HTMLK_DIVIDE_BY_ZERO"),
            ("u64(1 % (3-3))", "", 65, b"HTMLK_DIVIDE_BY_ZERO"),
        ]:
            r = execute(source('<array name="a" values="10,20"/>'+prelude+f'<print value="a[{expr}]"/>'))
            self.assertEqual(r.returncode, code)
            self.assertIn(marker, r.stderr)

    def test_all_types_against_native_output(self):
        # Fixed-seed varied operands and boundary constants, with no reference
        # implementation copied from the new analyzer: the old native C
        # arithmetic path supplies the observed value for each expression.
        rng = random.Random(615)
        exprs = []
        for typ in ("u32", "u64", "i32", "i64"):
            bits = int(typ[1:])
            maximum = (1 << bits)-1
            values = [0, 1, 2, 3, 31, 32, 63, 64, maximum, maximum-1,
                      1 << (bits-1), (1 << (bits-1))-1]
            for op in ("+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>"):
                if typ.startswith("i") and op in ("&", "|", "^", "<<", ">>"):
                    continue
                for _ in range(6):
                    a, b = rng.choice(values), rng.choice(values[1:])
                    exprs.append(f"u64({typ}({a}) {op} {typ}({b}))")
            exprs.extend([f"u64({typ}({maximum}))", f"u64(+{typ}(1))"])
            if typ.startswith("i"):
                exprs.append(f"u64(-{typ}({1 << (bits-1)}))")
            else:
                exprs.append(f"u64(~{typ}({maximum}))")
        exprs += ["u32(4294967295)+1", "u64(i32(4294967295)+2)",
                  "u64(i32(-7)/3)", "u64(i32(-7)%3)", "u64(i64(-9223372036854775808)/-1)",
                  "u64(i64(-9223372036854775808)%-1)", "u64(u32(1)<<32)",
                  "u64(u32(4294967295)+1)", "u32(1+4294967295)"]
        result = execute(source("".join(f'<print value="{e}"/>' for e in exprs)))
        self.assertEqual(result.returncode, 0, result.stderr)
        numbers = list(map(int, result.stdout.splitlines()))
        self.assertEqual(len(numbers), len(exprs))
        good = bad = 0
        for expr, value in zip(exprs, numbers):
            src = source('<array name="a" type="u64" length="64"/>'+f'<print value="a[{expr}]"/>')
            with self.subTest(expr=expr, native=value):
                if value < 64:
                    compile_html(src, target="linux")
                    good += 1
                else:
                    with self.assertRaisesRegex(CompileError, "out of bounds"):
                        compile_html(src, target="linux")
                    bad += 1
        self.assertGreater(good, 20)
        self.assertGreater(bad, 20)

    def test_inside_function_and_unexecuted_branch(self):
        fn = '<function name="f" params="" returns="u64"><array name="a" values="10,20"/><return value="a[1+1]"/></function>'
        with self.assertRaisesRegex(CompileError, "out of bounds"):
            compile_html(source('<print>ok</print>', fn), target="linux")
        with self.assertRaisesRegex(CompileError, "out of bounds"):
            compile_html(source('<array name="a" values="10,20"/><if test="1==0"><print value="a[1+1]"/></if><print>ok</print>'), target="linux")


if __name__ == "__main__":
    unittest.main()
