"""N2.62: loop- and branch-body <let> scalars take leftover register homes."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.ir import IfIR, LetIR, RepeatIR, WhileIR, lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    RBX, R11, R12, R13, R14, R15,
    _make_frame, _register_locals, compile_source,
)
import scripts.benchmark_compute as bench  # noqa: E402

HOST = sys.platform == "linux" and platform.machine() == "x86_64"
MASK = (1 << 64) - 1


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def entry_of(body):
    return lower(program(body), target="linux").entry


def find_let(nodes, name):
    """The binding of the first <let name=...> anywhere under these statements."""
    for node in nodes:
        if isinstance(node, LetIR) and node.binding.name == name:
            return node.binding
        children = []
        if isinstance(node, IfIR):
            children = list(node.body) + list(node.alternative)
        elif isinstance(node, (RepeatIR, WhileIR)):
            children = list(node.body)
        if children:
            found = find_let(children, name)
            if found is not None:
                return found
    return None


def execute(source):
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / "app"
        compile_source(source).write(binary)
        result = subprocess.run([str(binary)], capture_output=True, timeout=10)
        return result.returncode, result.stdout, result.stderr


class AllocationTests(unittest.TestCase):
    def test_loop_body_let_takes_a_leftover_register(self):
        body = ('<let name="v" type="u64" value="1"/>'
                '<repeat times="8"><let name="t" type="u64" value="v + 1"/>'
                '<set name="v" value="t + t"/><print value="t"/></repeat>')
        entry = entry_of(body)
        v = entry[0].binding
        t = find_let(entry, "t")
        frame = _make_frame(entry, register_locals=True)
        # The top-level allocation is exactly the old one; the loop-body ``t``
        # takes the first register no other home took (R13, after v=R12 and the
        # repeat counter RBX), and no scalar keeps a slot.
        self.assertEqual(_register_locals(entry), {v.id: R12})
        self.assertEqual(frame.registers, {v.id: R12, t.id: R13})
        self.assertEqual(set(frame.counters.values()), {RBX})
        self.assertEqual(frame.slots, {})

    def test_no_leftover_register_keeps_the_nested_let_in_a_slot(self):
        body = ("".join(f'<let name="a{i}" type="u64" value="{i + 1}"/>'
                        for i in range(5))
                + '<repeat times="4"><let name="inner" type="u64" value="a0 + 1"/>'
                  '<set name="a1" value="inner + inner"/></repeat>'
                + "".join(f'<print value="a{i}"/><print value="a{i}"/>'
                          f'<print value="a{i}"/>' for i in range(5)))
        entry = entry_of(body)
        inner = find_let(entry, "inner")
        frame = _make_frame(entry, register_locals=True)
        # All five pool registers belong to the top-level scalars: the nested
        # binding is not homed and keeps its slot.
        self.assertEqual(set(frame.registers.values()),
                         {R12, R13, R14, R15, RBX})
        self.assertNotIn(inner.id, frame.registers)
        self.assertIn(inner.id, frame.slots)

    def test_disjoint_branch_lets_share_one_leftover_register(self):
        body = ("".join(f'<let name="a{i}" type="u64" value="{i + 1}"/>'
                        for i in range(4))
                + '<if test="a0 == 1">'
                  '<let name="p" type="u64" value="a1 + 2"/>'
                  '<set name="a0" value="p + p"/>'
                  '<else>'
                  '<let name="q" type="u64" value="a2 + 3"/>'
                  '<set name="a1" value="q + q"/>'
                  '</else></if>'
                + "".join(f'<print value="a{i}"/><print value="a{i}"/>'
                          f'<print value="a{i}"/>' for i in range(4)))
        entry = entry_of(body)
        p = find_let(entry, "p")
        q = find_let(entry, "q")
        frame = _make_frame(entry, register_locals=True)
        self.assertEqual(frame.registers[p.id], RBX)
        self.assertEqual(frame.registers[q.id], RBX)
        self.assertNotIn(p.id, frame.slots)

    def test_overlapping_nested_lets_take_different_registers(self):
        body = ('<let name="a0" type="u64" value="1"/>'
                '<let name="a1" type="u64" value="2"/>'
                '<if test="a0 == 1">'
                '<let name="p" type="u64" value="a1 + 1"/>'
                '<let name="q" type="u64" value="a0 + 2"/>'
                '<set name="a0" value="p + q + p + q"/></if>'
                '<print value="a0"/><print value="a0"/><print value="a0"/>'
                '<print value="a1"/><print value="a1"/><print value="a1"/>')
        entry = entry_of(body)
        p = find_let(entry, "p")
        q = find_let(entry, "q")
        frame = _make_frame(entry, register_locals=True)
        self.assertIn(p.id, frame.registers)
        self.assertIn(q.id, frame.registers)
        self.assertNotEqual(frame.registers[p.id], frame.registers[q.id])

    def test_outer_nested_let_stays_live_across_the_inner_loop(self):
        body = ('<let name="a0" type="u64" value="1"/>'
                '<let name="a1" type="u64" value="2"/>'
                '<let name="a2" type="u64" value="0"/>'
                '<if test="a0 == 1">'
                '<let name="p" type="u64" value="a1 + 1"/>'
                '<repeat times="4">'
                '<set name="a2" value="a2 + p + p + p"/>'
                '<let name="q" type="u64" value="a2 + 2"/>'
                '<set name="a2" value="a2 + q + q"/></repeat></if>'
                '<print value="a0"/><print value="a0"/><print value="a0"/>'
                '<print value="a1"/><print value="a1"/><print value="a1"/>'
                '<print value="a2"/><print value="a2"/><print value="a2"/>')
        entry = entry_of(body)
        p = find_let(entry, "p")
        q = find_let(entry, "q")
        frame = _make_frame(entry, register_locals=True)
        # One leftover register (R15) remains after the three scalars and the
        # loop counter. ``p`` is read in the loop test body, so the back edge
        # extends its interval over the whole loop: ``q``, declared later in
        # that same body, cannot share R15 and stays in its slot.
        self.assertEqual(frame.registers[p.id], R15)
        self.assertNotIn(q.id, frame.registers)
        self.assertIn(q.id, frame.slots)
        self.assertEqual(set(frame.counters.values()), {RBX})

    def test_single_read_nested_let_keeps_its_slot(self):
        body = ("".join(f'<let name="a{i}" type="u64" value="{i + 1}"/>'
                        for i in range(4))
                + '<if test="a0 == 1">'
                  '<let name="once" type="u64" value="a1 + 1"/>'
                  '<set name="a2" value="once"/></if>'
                + "".join(f'<print value="a{i}"/><print value="a{i}"/>'
                          f'<print value="a{i}"/>' for i in range(4))
                + '<print value="a2"/>')
        entry = entry_of(body)
        once = find_let(entry, "once")
        frame = _make_frame(entry, register_locals=True)
        self.assertNotIn(once.id, frame.registers)
        self.assertIn(once.id, frame.slots)

    def test_nested_homes_are_off_when_register_locals_is_off(self):
        body = ('<let name="v" type="u64" value="1"/>'
                '<repeat times="4"><let name="t" type="u64" value="v + 1"/>'
                '<set name="v" value="t + t"/></repeat><print value="v"/>')
        entry = entry_of(body)
        frame = _make_frame(entry)
        self.assertIsNone(frame.registers)
        # Ring3/kernel emission passes register_locals=False and keeps the
        # binding in its slot as before.
        self.assertIn(find_let(entry, "t").id, frame.slots)


class CodegenTests(unittest.TestCase):
    def test_local_cse_nested_lets_are_homed_and_the_frame_disappears(self):
        source = (ROOT / "benchmarks" / "compute" / "local-cse.html").read_text()
        fn = lower(source, target="linux").functions[0]
        frame = _make_frame(fn.body, fn.params, register_locals=True, call_free=True)
        a = find_let(fn.body, "a")
        b = find_let(fn.body, "b")
        self.assertIn(a.id, frame.registers)
        self.assertIn(b.id, frame.registers)
        self.assertNotEqual(frame.registers[a.id], frame.registers[b.id])
        self.assertEqual(frame.slots, {})
        self.assertEqual(frame.size, 0)
        exact = bench.function_bytes(
            source, helpers=bench.WORKLOAD_HELPERS.get("local-cse", ()),
            external_helpers=bench.WORKLOAD_EXTERNAL.get("local-cse", ()))
        self.assertEqual(len(exact), 42)  # 45 before N2.78's nested destination form
        # No stack frame at all: no RBP prologue and no frame store remains.
        self.assertNotIn(b"\x55", exact[:1])
        self.assertNotIn(b"\x48\x89\x45", exact)

    def test_dyn_array_nested_let_is_homed(self):
        source = (ROOT / "benchmarks" / "compute" / "dyn-array.html").read_text()
        fn = lower(source, target="linux").functions[0]
        frame = _make_frame(fn.body, fn.params, register_locals=True, call_free=True)
        t = find_let(fn.body, "t")
        self.assertIn(t.id, frame.registers)
        self.assertEqual(frame.registers[t.id], R11)
        self.assertEqual(frame.counters is not None, True)
        exact = bench.function_bytes(
            source, helpers=bench.WORKLOAD_HELPERS.get("dyn-array", ()),
            external_helpers=bench.WORKLOAD_EXTERNAL.get("dyn-array", ()))
        self.assertEqual(len(exact), 173)  # 166 with N2.68's ENTER prologue, reverted


@unittest.skipUnless(HOST, "executes native Linux")
class ExecutionTests(unittest.TestCase):
    def test_nested_let_loop_matches_oracle(self):
        body = ('<let name="total" type="u64" value="0"/>'
                '<repeat times="7">'
                '<let name="a" type="u64" value="(total ^ (total &gt;&gt; 7)) * 3"/>'
                '<let name="b" type="u64" value="(a + 5) ^ total"/>'
                '<if test="(a &amp; 1) == 0">'
                '<set name="total" value="total + a + b + b"/>'
                '<else><set name="total" value="total + a + b"/></else>'
                '</if></repeat>'
                '<print value="total"/>')
        total = 0
        for _ in range(7):
            a = ((total ^ (total >> 7)) * 3) & MASK
            b = ((a + 5) ^ total) & MASK
            if a & 1 == 0:
                total = (total + a + b + b) & MASK
            else:
                total = (total + a + b) & MASK
        self.assertEqual(execute(program(body)),
                         (0, f"{total}\n".encode(), b""))

    def test_local_cse_benchmark_matches_oracle(self):
        source = (ROOT / "benchmarks" / "compute" / "local-cse.html").read_text()
        v = 20261212
        for _ in range(64):
            v = (((v ^ (v >> 7)) * 3) + ((v ^ (v >> 7)) * 3) + 1) & MASK
        self.assertEqual(execute(source), (0, f"{v}\n".encode(), b""))

    def test_dyn_array_benchmark_matches_oracle(self):
        source = (ROOT / "benchmarks" / "compute" / "dyn-array.html").read_text()
        v = 20261212
        a = [0] * 64
        for i in range(64):
            a[i] = (((v ^ (v >> 17)) * 3) + i) & MASK
            v = (v * 5 + 1) & MASK
        j = v % 64
        for _ in range(64):
            t = a[j]
            v = t ^ (t >> 7)
            a[j] = (v + 1) & MASK
            j = (j + ((v & 7) + 1)) & MASK
            if j >= 64:
                j -= 64
        self.assertEqual(execute(source), (0, f"{v}\n".encode(), b""))


if __name__ == "__main__":
    unittest.main()
