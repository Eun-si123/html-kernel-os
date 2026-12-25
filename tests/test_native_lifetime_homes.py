"""Conservative scalar intervals and lexical counter reuse."""
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest

from compiler.ir import IfIR, LetIR, RepeatIR, WhileIR, lower
from compiler.native_x86 import _make_frame, compile_source

MASK = (1 << 64) - 1
HOST = sys.platform == "linux" and platform.machine() == "x86_64"


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def phases(count=8):
    body = ""
    for i in range(count):
        name = f"v{i}"
        prev = "x" if i == 0 else f"v{i-1}"
        body += (f'<let name="{name}" value="{prev}"/>'
                 f'<repeat times="8"><set name="{name}" value="'
                 f'({name} ^ ({name} &gt;&gt; 7)) * 3 + 1"/></repeat>')
    return (f'<function name="mix" params="x:u64" returns="u64">{body}'
            f'<return value="v{count-1}"/></function>')


def loops(nodes):
    for node in nodes:
        if isinstance(node, (RepeatIR, WhileIR)):
            yield node
            yield from loops(node.body)
        elif isinstance(node, IfIR):
            yield from loops(node.body)
            yield from loops(node.alternative)


class AllocationTests(unittest.TestCase):
    def test_eight_phases_fold_their_copies_onto_one_scalar_home_and_one_counter(self):
        fn = lower(program('<print value="mix(1)"/>', phases()), target="linux").functions[0]
        frame = _make_frame(fn.body, fn.params, register_locals=True)
        bindings = [n.binding.id for n in fn.body if isinstance(n, LetIR)]
        homes = [frame.registers[k] for k in bindings]
        # N2.19 folds each phase's leading <let v_i = v_{i-1}/> copy: the
        # source's interval ends at the copy statement, so all eight bindings
        # take the first home and the copy emits nothing (N2.18 needed two
        # alternating homes for the same source).
        self.assertEqual(len(set(homes)), 1)
        self.assertEqual(len(frame.counters), 8)
        self.assertEqual(len(set(frame.counters.values())), 1)
        self.assertFalse(frame.temps)
        self.assertTrue(set(homes).isdisjoint(frame.counters.values()))

    def test_a_copy_keeps_a_separate_home_while_its_source_is_still_read(self):
        # ``v0`` is read again after the copy, so its interval extends past the
        # <let> and the copy cannot fold onto the source's home (N2.19).
        body = ('<let name="v0" value="1"/><let name="v1" value="v0"/>'
                '<repeat times="4"><set name="v1" value="v1 + 1"/></repeat>'
                '<print value="v0"/><print value="v1"/>')
        entry = lower(program(body), target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        v0, v1 = (n.binding.id for n in entry if isinstance(n, LetIR))
        self.assertNotEqual(frame.registers[v0], frame.registers[v1])

    def test_loop_reads_and_late_writes_extend_intervals(self):
        body = ('<let name="a" value="2"/><print value="a"/><print value="a"/>'
                '<let name="b" value="3"/>'
                '<repeat times="3"><set name="b" value="b + 1"/>'
                '<if test="b == 5"><set name="a" value="7"/></if></repeat>'
                '<print value="b"/>')
        entry = lower(program(body), target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        self.assertNotEqual(frame.registers[entry[0].binding.id],
                            frame.registers[entry[3].binding.id])

    def test_sibling_and_nested_loop_counters(self):
        body = ('<let name="v" value="1"/><repeat times="3">'
                '<if test="v == 1"><repeat times="2"><set name="v" value="v + 1"/></repeat>'
                '<else><repeat times="3"><set name="v" value="v + 2"/></repeat></else></if>'
                '</repeat><while test="v &lt; 20" max="8">'
                '<set name="v" value="v + 1"/></while><print value="v"/>')
        entry = lower(program(body), target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        outer, left, right, last = [frame.counter(n) for n in loops(entry)]
        self.assertEqual(outer, last)
        self.assertEqual(left, right)
        self.assertNotEqual(outer, left)

    def test_shared_parameter_home_is_not_released_for_counter(self):
        fn = ('<function name="f" params="x:u64" returns="u64">'
              '<let name="dead" value="x + x"/>'
              '<let name="v" value="3"/><array name="a" values="1,2,3,4"/>'
              '<repeat times="4"><set name="v" value="v + 1"/>'
              + "".join(f'<store name="a" index="{i}" value="a[{i}] + 1"/>' for i in range(4))
              + '</repeat><return value="v + a[0]"/></function>')
        ir = lower(program('<print value="f(2)"/>', fn), target="linux").functions[0]
        frame = _make_frame(ir.body, ir.params, register_locals=True)
        self.assertEqual(frame.registers[ir.params[0].id], frame.registers[ir.body[1].binding.id])
        self.assertFalse(frame.counters)


@unittest.skipUnless(HOST, "executes native Linux")
class ExecutionTests(unittest.TestCase):
    def execute(self, source):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "app"
            compile_source(source).write(exe)
            r = subprocess.run([str(exe)], capture_output=True, timeout=10)
            return r.returncode, r.stdout, r.stderr

    def test_phases_against_independent_oracle(self):
        rng = random.Random(20261214)
        seeds = [0, 1, MASK, 1 << 63] + [rng.randrange(1 << 64) for _ in range(32)]
        body = "".join(f'<print value="mix({x})"/>' for x in seeds)
        expected = []
        for v in seeds:
            for _ in range(64):
                v = ((v ^ (v >> 7)) * 3 + 1) & MASK
            expected.append(v)
        self.assertEqual(self.execute(program(body, phases())),
                         (0, "".join(f"{v}\n" for v in expected).encode(), b""))

    def test_loop_reuse_with_continue_break_and_calls(self):
        fn = ('<function name="step" params="x:u64" returns="u64">'
              '<let name="v" value="x"/><repeat times="2">'
              '<set name="v" value="v + 1"/></repeat><return value="v"/></function>')
        body = ('<let name="v" value="0"/><repeat times="3"><repeat times="4">'
                '<set name="v" value="step(v)"/><if test="v == 4"><continue/></if>'
                '<if test="v == 6"><break/></if></repeat>'
                '<repeat times="2"><set name="v" value="v + 1"/></repeat></repeat>'
                '<while test="v &lt; 30" max="64"><set name="v" value="v + 1"/></while>'
                '<print value="v"/>')
        v = 0
        for _ in range(3):
            for _ in range(4):
                v += 2
                if v == 4:
                    continue
                if v == 6:
                    break
            v += 2
        v = max(v, 30)
        self.assertEqual(self.execute(program(body, fn)), (0, f"{v}\n".encode(), b""))

    def test_shared_parameter_home_under_full_pressure_executes(self):
        fn = ('<function name="f" params="x:u64" returns="u64">'
              '<let name="dead" value="x + x"/>'
              '<let name="v" value="3"/><array name="a" values="1,2,3,4"/>'
              '<repeat times="4"><set name="v" value="v + 1"/>'
              + "".join(f'<store name="a" index="{i}" value="a[{i}] + 1"/>' for i in range(4))
              + '</repeat><return value="v + a[0]"/></function>')
        self.assertEqual(self.execute(program('<print value="f(2)"/>', fn)),
                         (0, b"12\n", b""))

    def test_late_write_and_branch_join_do_not_clobber_another_home(self):
        body = ('<let name="a" value="2"/><print value="a"/><print value="a"/>'
                '<let name="b" value="3"/><repeat times="3">'
                '<set name="b" value="b + 1"/>'
                '<if test="b == 5"><set name="a" value="7"/></if>'
                '</repeat><print value="b"/><print value="a"/>')
        self.assertEqual(self.execute(program(body)), (0, b"2\n2\n6\n7\n", b""))
