"""Dead pure scalar writes may vanish; runtime faults and control flow may not."""
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from compiler.ir import LetIR, SetIR, BinaryIR, ArrayLoadIR, CallIR, lower
from compiler.native_x86 import _dead_scalar_stores, compile_source

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK = (1 << 64) - 1


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


class SelectionTests(unittest.TestCase):
    def test_overwritten_and_unused_values_are_removed(self):
        source = program(
            '<let name="x" value="1"/><set name="x" value="2"/>'
            '<let name="unused" value="x * 7"/><set name="x" value="3"/>'
            '<print value="x"/><set name="x" value="4"/>')
        entry = lower(source, target="linux").entry
        dead = _dead_scalar_stores(entry)
        self.assertEqual(dead, {id(entry[i]) for i in (0, 1, 2, 5)})
        optimized = compile_source(source)
        with patch("compiler.native_x86._dead_scalar_stores", return_value=set()):
            plain = compile_source(source)
        self.assertLess(len(optimized.text), len(plain.text))

    def test_control_flow_is_a_conservative_barrier(self):
        source = program(
            '<let name="x" value="1"/><let name="y" value="2"/>'
            '<if test="y == 2"><set name="x" value="3"/></if>'
            '<repeat times="3"><set name="y" value="x + y"/>'
            '<set name="y" value="y + 1"/></repeat><print value="y"/>')
        entry = lower(source, target="linux").entry
        self.assertEqual(_dead_scalar_stores(entry), set())

    def test_division_and_array_reads_and_calls_are_never_removed(self):
        source = program(
            '<array name="a" values="1,2"/><let name="i" value="0"/>'
            '<let name="x" value="1 / i"/><set name="x" value="a[i]"/>'
            '<set name="x" value="f(i)"/><set name="x" value="0"/><print value="x"/>',
            '<function name="f" params="x:u64" returns="u64"><return value="x+1"/></function>')
        entry = lower(source, target="linux").entry
        effectful = [n for n in entry if isinstance(n, (LetIR, SetIR))
                     and isinstance(n.value, (BinaryIR, ArrayLoadIR, CallIR))]
        self.assertEqual(len(effectful), 3)
        self.assertTrue(all(id(n) not in _dead_scalar_stores(entry) for n in effectful))


@unittest.skipUnless(HOST, "executes native Linux")
class ExecutionTests(unittest.TestCase):
    def run_source(self, source, optimize=True):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "app"
            if optimize:
                compile_source(source).write(exe)
            else:
                with patch("compiler.native_x86._dead_scalar_stores", return_value=set()):
                    compile_source(source).write(exe)
            r = subprocess.run([str(exe)], capture_output=True, timeout=10)
            return r.returncode, r.stdout, r.stderr

    def assert_both(self, source, expected):
        self.assertEqual(self.run_source(source), expected)
        self.assertEqual(self.run_source(source, False), expected)

    def test_overwritten_faults_and_order(self):
        fn = '<function name="f" params="x:u64" returns="u64"><return value="1/x"/></function>'
        base = '<array name="a" values="1,2"/><let name="i" value="2"/><let name="z" value="0"/>'
        for expression, code, error in (
            ("1/z", 65, b"HTMLK_DIVIDE_BY_ZERO\n"),
            ("a[i]", 66, b"HTMLK_ARRAY_BOUNDS\n"),
            ("f(z)", 65, b"HTMLK_DIVIDE_BY_ZERO\n"),
            ("a[i] + 1/z", 66, b"HTMLK_ARRAY_BOUNDS\n"),
            ("1/z + a[i]", 65, b"HTMLK_DIVIDE_BY_ZERO\n"),
        ):
            with self.subTest(expression=expression):
                source = program(base + '<print value="7"/>'
                    + f'<let name="x" value="{expression}"/><set name="x" value="9"/>', fn)
                self.assert_both(source, (code, b"7\n", error))

    def test_loop_carried_values_and_early_transfers(self):
        body = ('<let name="x" value="1"/><let name="i" value="0"/>'
                '<repeat times="6"><set name="i" value="i+1"/>'
                '<set name="x" value="x+2"/><if test="i == 2"><continue/></if>'
                '<if test="i == 4"><break/></if><set name="x" value="x+3"/>'
                '</repeat><print value="x"/>')
        self.assert_both(program(body), (0, b"15\n", b""))
        fn = ('<function name="f" params="x:u64" returns="u64">'
              '<let name="v" value="x+1"/><if test="x == 0"><return value="v"/></if>'
              '<set name="v" value="7"/><return value="v"/></function>')
        self.assert_both(program('<print value="f(0)"/><print value="f(1)"/>',fn),
                         (0, b"1\n7\n", b""))

    def test_seeded_straight_line_programs(self):
        rng = random.Random(20261214)
        for case in range(40):
            state = {name:rng.randrange(1<<64) for name in "abcd"}
            body = "".join(f'<let name="{n}" value="{v}"/>' for n,v in state.items())
            expected = []
            for _ in range(24):
                target, left, right = (rng.choice("abcd") for _ in range(3))
                op = rng.choice(("+", "-", "*", "^"))
                value = {"+":lambda a,b:a+b, "-":lambda a,b:a-b,
                         "*":lambda a,b:a*b, "^":lambda a,b:a^b}[op](state[left],state[right])
                body += f'<set name="{target}" value="{left} {op} {right}"/>'
                state[target] = value & MASK
                if rng.randrange(4) == 0:
                    body += f'<print value="{target}"/>'
                    expected.append(state[target])
            body += '<print value="a"/>'
            expected.append(state["a"])
            with self.subTest(case=case):
                self.assert_both(program(body), (0, "".join(f"{v}\n" for v in expected).encode(), b""))
