"""N2.76: a nested <let> reuses a loop-counter register when their intervals are disjoint.

``_nested_let_homes`` gives a loop- or branch-body scalar a leftover callee-saved
register. Before N2.76 every loop-counter register counted as permanently busy,
even when the counter's loop lies after the hot loop that declares the nested
scalar. A counter register is really live only over its own loop subtree, so a
nested let whose pre-order interval is disjoint from every counter loop can
share it. The ``tiny-cpu`` interpreter now keeps its per-step ``word`` in RBX
(the register of the later output-loop counters) instead of a stack slot.

These tests pin the interval rule (disjoint counter shared, overlapping or
inside-the-loop counter not shared, an unlocatable counter conservative), the
``tiny-cpu`` register assignment and its direct-load/test encoding, that
Ring3/kernel never run the nested-home pass, and C <-> native parity for a
shared counter, an overlapping nested let, a call-free function and ``tiny-cpu``.
"""
from __future__ import annotations

from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import IfIR, LetIR, RepeatIR, WhileIR, lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    RBX, R12, R13, R14, R15, _CodeGen, _make_frame, _nested_let_homes,
    compile_kernel_source, compile_source, compile_user_source,
)
from scripts.benchmark_linux import tiny_cpu_input, tiny_cpu_reference  # noqa: E402

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
POOL = (R12, R13, R14, R15, RBX)
TOP4 = "".join(f'<let name="a{i}" type="u64" value="{i + 1}"/>' for i in range(4))
PRINTS4 = ('<print value="a0 + a1 + a2 + a3"/>'
           '<print value="a0 + a1 + a2 + a3"/>')


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def entry_of(body: str):
    return lower(program(body), target="linux").entry


def find_let(nodes, name: str):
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


def shared_counter_body() -> str:
    """A nested let in a hot loop followed by a separate output <for> loop."""
    return (TOP4
            + '<while test="a3 &lt; 6">'
              '<let name="t" type="u64" value="a0 + a3"/>'
              '<set name="a2" value="a2 + t + t"/>'
              '<set name="a3" value="a3 + 1"/></while>'
              '<for name="i" from="0" to="4">'
              '<set name="a2" value="a2 + i"/></for>'
            + PRINTS4)


class AllocationTests(unittest.TestCase):
    def test_nested_let_shares_a_later_disjoint_counter_register(self):
        entry = entry_of(shared_counter_body())
        t = find_let(entry, "t")
        frame = _make_frame(entry, register_locals=True)
        # Four top-level scalars take R12-R15. The only later loop is the
        # output <for>, whose counter sits in RBX; ``t`` is declared and dead
        # inside the earlier <while>, disjoint from that loop, so it reuses RBX.
        self.assertEqual(set(frame.registers.values()), {R12, R13, R14, R15, RBX})
        self.assertEqual(frame.registers[t.id], RBX)
        self.assertNotIn(t.id, frame.slots)
        self.assertEqual(set(frame.counters.values()), {RBX})

    def test_nested_let_inside_the_counter_loop_keeps_its_slot(self):
        body = (TOP4
                + '<for name="i" from="0" to="4">'
                  '<let name="t" type="u64" value="a0 + i"/>'
                  '<set name="a2" value="a2 + t + t"/></for>'
                + PRINTS4)
        entry = entry_of(body)
        t = find_let(entry, "t")
        frame = _make_frame(entry, register_locals=True)
        # The <for> counter holds RBX over the whole loop subtree, so the
        # nested let inside that same loop cannot share it and keeps its slot.
        self.assertEqual(set(frame.counters.values()), {RBX})
        self.assertNotIn(t.id, frame.registers)
        self.assertIn(t.id, frame.slots)

    def test_nested_let_live_across_the_counter_loop_keeps_its_slot(self):
        body = (TOP4
                + '<if test="a0 == 1">'
                  '<let name="p" type="u64" value="a1 + 1"/>'
                  '<for name="i" from="0" to="4">'
                  '<set name="a2" value="a2 + p + i"/></for>'
                  '<set name="a2" value="a2 + p + p"/></if>'
                + PRINTS4)
        entry = entry_of(body)
        p = find_let(entry, "p")
        frame = _make_frame(entry, register_locals=True)
        # ``p`` is read after the inner <for>, so its interval overlaps that
        # loop's counter interval in RBX: it must not share RBX.
        self.assertEqual(set(frame.counters.values()), {RBX})
        self.assertNotIn(p.id, frame.registers)
        self.assertIn(p.id, frame.slots)

    def test_nested_let_before_a_disjoint_counter_loop_shares_it(self):
        body = (TOP4
                + '<if test="a0 == 1">'
                  '<let name="p" type="u64" value="a1 + 1"/>'
                  '<set name="a2" value="a2 + p + p"/>'
                  '<for name="i" from="0" to="4">'
                  '<set name="a2" value="a2 + i"/></for></if>'
                + PRINTS4)
        entry = entry_of(body)
        p = find_let(entry, "p")
        frame = _make_frame(entry, register_locals=True)
        # ``p``'s last read is before the <for> starts, so the register RBX is
        # free again during its interval and it reuses the counter register.
        self.assertEqual(frame.registers[p.id], RBX)
        self.assertNotIn(p.id, frame.slots)

    def test_unlocatable_counter_stays_busy_over_the_whole_body(self):
        body = (TOP4
                + '<if test="a0 == 1">'
                  '<let name="p" type="u64" value="a1 + 1"/>'
                  '<set name="a2" value="a2 + p + p"/></if>'
                + PRINTS4)
        entry = entry_of(body)
        p = find_let(entry, "p")
        # A counter whose loop node is not in this body's positions is treated
        # as busy over the whole body instead of being silently shareable.
        homes = _nested_let_homes(entry, {R12, R13, R14, R15}, POOL,
                                  counter_homes={123456789: RBX})
        self.assertNotIn(p.id, homes)

    def test_tiny_cpu_word_reuses_the_output_loop_counter_register(self):
        source = (ROOT / "benchmarks" / "linux" / "tiny-cpu.html").read_text(
            encoding="utf-8")
        generator = _CodeGen(lower(source, target="linux"))
        generator.run()
        word = find_let(generator.program.entry, "word")
        frame = _make_frame(
            generator.program.entry, register_locals=True, compact_layout=True,
            inline_functions=generator._inline_functions, avoid=generator._reserved,
            static_arrays=frozenset(generator._static_arrays),
            readonly_arrays=generator._readonly_arrays)
        self.assertEqual(frame.registers[word.id], RBX)
        self.assertNotIn(word.id, frame.slots)
        self.assertEqual(set(frame.counters.values()), {RBX})
        code = bytes(generator.asm.code)
        # MOV RBX, [R12*8 + abs32] (the code[pc] word load straight into its
        # home) and TEST BL, 0x0F (the low-nibble validity check on it).
        self.assertIn(bytes.fromhex("4a 8b 1c e5"), code)
        self.assertIn(bytes.fromhex("f6 c3 0f"), code)

    def test_ring3_and_kernel_targets_never_call_the_nested_home_pass(self):
        user_source = (
            '<program><main><let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="8">'
            '<let name="t" type="u64" value="i + 1"/>'
            '<print value="t + t"/><set name="i" value="i + 1"/></while>'
            '<print value="1"/><halt/></main></program>')
        kernel_source = (
            '<kernel arch="x86_64"><onboot><let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="8">'
            '<let name="t" type="u64" value="i + 1"/>'
            '<print value="t + t"/><set name="i" value="i + 1"/></while>'
            '<halt/></onboot></kernel>')
        with mock.patch("compiler.native_x86._nested_let_homes",
                        side_effect=AssertionError(
                            "nested home pass ran on Ring3/kernel")):
            compile_user_source(user_source)
            compile_kernel_source(kernel_source)


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class ParityTests(unittest.TestCase):
    def check_inputs(self, source: str, inputs: list[bytes]):
        """Run native (and GCC's C when present) on every stdin; return outputs."""
        with tempfile.TemporaryDirectory(prefix="htmlk-n276-reuse-") as directory:
            work = Path(directory)
            native = work / "native"
            compile_source(source).write(native)
            oracle = None
            if GCC:
                c_path = work / "oracle.c"
                c_path.write_text(compile_html(source, target="linux"),
                                  encoding="utf-8")
                oracle = work / "oracle"
                built = subprocess.run(
                    ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                     str(c_path), "-o", str(oracle)],
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(built.returncode, 0, built.stderr)
            outputs = []
            for stdin in inputs:
                got = subprocess.run([str(native)], input=stdin,
                                     capture_output=True, timeout=30)
                self.assertEqual(got.returncode, 0, (stdin, got.stderr))
                if oracle is not None:
                    want = subprocess.run([str(oracle)], input=stdin,
                                          capture_output=True, timeout=30)
                    self.assertEqual((got.returncode, got.stdout, got.stderr),
                                     (want.returncode, want.stdout, want.stderr),
                                     (source, stdin))
                outputs.append(got.stdout)
            return outputs

    def test_shared_counter_register_matches_the_c_backend(self):
        source = program(
            '<input name="n" type="u64"/>'
            + TOP4
            + '<while test="a3 &lt; n">'
              '<let name="t" type="u64" value="a0 + a3"/>'
              '<set name="a2" value="a2 + t + t"/>'
              '<set name="a3" value="a3 + 1"/></while>'
              '<for name="i" from="0" to="4">'
              '<set name="a2" value="a2 + i"/></for>'
              '<print value="a2 + a0"/><print value="a1 + a2"/>'
              '<print value="a3 + a2"/><print value="a0 + a1 + a3"/>')
        outputs = self.check_inputs(source, [b"0\n", b"1\n", b"7\n", b"200\n"])
        self.assertEqual(outputs, [b"14\n15\n17\n7\n",
                                   b"14\n15\n17\n7\n",
                                   b"50\n51\n56\n10\n",
                                   b"40194\n40195\n40393\n203\n"])

    def test_overlapping_nested_lets_match_the_c_backend(self):
        source = program(
            '<input name="n" type="u64"/>'
            + TOP4
            + '<for name="i" from="0" to="4">'
              '<let name="t" type="u64" value="a0 + i"/>'
              '<set name="a2" value="a2 + t + t"/></for>'
              '<if test="a0 == 1">'
              '<let name="p" type="u64" value="a1 + n"/>'
              '<for name="k" from="0" to="3">'
              '<set name="a2" value="a2 + p + k"/></for>'
              '<set name="a2" value="a2 + p + p"/></if>'
              '<print value="a2 + a0"/><print value="a1 + a2"/>'
              '<print value="a3 + a2"/><print value="a0 + a1 + a3"/>')
        outputs = self.check_inputs(source, [b"0\n", b"5\n", b"100\n"])
        self.assertEqual(outputs, [b"52\n53\n55\n7\n",
                                   b"82\n83\n85\n7\n",
                                   b"652\n653\n655\n7\n"])

    def test_call_free_function_shared_counter_matches_the_c_backend(self):
        functions = (
            '<function name="work" params="n:u64" returns="u64">'
            '<let name="s" type="u64" value="0"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n">'
            '<let name="t" type="u64" value="i + 1"/>'
            '<set name="s" value="s + t + t + t"/>'
            '<set name="i" value="i + 1"/></while>'
            '<for name="k" from="0" to="3">'
            '<set name="s" value="s + k"/></for>'
            '<return value="s"/></function>')
        source = program(
            '<input name="n" type="u64"/><print value="work(n)"/>', functions)
        outputs = self.check_inputs(source, [b"0\n", b"5\n", b"200\n"])
        self.assertEqual(outputs, [b"6\n", b"51\n", b"60306\n"])

    def test_tiny_cpu_benchmark_matches_its_oracle_and_the_c_backend(self):
        source = (ROOT / "benchmarks" / "linux" / "tiny-cpu.html").read_text(
            encoding="utf-8")
        inputs = [tiny_cpu_input(1), tiny_cpu_input(9), tiny_cpu_input(200)]
        outputs = self.check_inputs(source, inputs)
        for limit, output in zip((1, 9, 200), outputs):
            self.assertEqual(output, tiny_cpu_reference(4 * limit + 16, limit))


if __name__ == "__main__":
    unittest.main()
