"""P0 regression: <while test> array/bytes indexes are re-read every iteration.

The N2 proof pass ``_proven_array_bounds`` rewrote the ``<while>`` test under
the straight-line facts from loop entry. A counter initialized to 0 had the
singleton interval ``0..0``, so ``a[i]`` in the test became the literal access
``a[0]`` with ``STATIC_IN_RANGE`` even though the loop body advances ``i``.
The native backend then tested the entry element forever while the generated C
oracle re-read ``a[i]`` on every loop-head evaluation. In real programs this
silently skipped leading-whitespace skippers such as
``while start < n and is_space(line[start])``.

These tests pin the pass rule (a body-written index stays dynamic in the test,
while an un-written index is still proven), the Python-expected outputs, and
native <-> generated C parity for array/bytes conditions, the config-validator
whitespace skipper, nested loops, index mutation and element mutation.
"""
from __future__ import annotations

from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import (  # noqa: E402
    ArrayLoadIR, BoundsRule, LiteralIR, VarIR, WhileIR, lower,
)
from compiler.native_x86 import _proven_array_bounds, compile_source  # noqa: E402

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
BOUNDS_STATUS = 66
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"

MINIMAL_REPRO = """<!-- Minimal wrong-code repro on main 84c85f5, Linux --native (N2):
     array [32,32,112], loop while i < 3 and a[i] == 32.
     Correct output: count=2 i=2. -->
<program>
  <main>
    <array name="a" type="u64" values="32, 32, 112"/>
    <let name="i" type="u64" value="0"/>
    <let name="count" type="u64" value="0"/>
    <while test="i &lt; 3 and a[i] == 32" max="4">
      <set name="count" value="count + 1"/>
      <set name="i" value="i + 1"/>
    </while>
    <print value="count"/>
    <print value="i"/>
    <halt/>
  </main>
</program>
"""

BYTES_SKIPPER_READ = """<program>
  <function name="is_space" params="c:u64" returns="bool">
    <return value="c == 32 or c == 9"/>
  </function>
  <main>
    <let name="line" type="bytes" length="64"/>
    <let name="n" type="u64" value="0"/>
    <let name="eof" type="bool" value="false"/>
    <read into="line" count="n" mode="line" eof="eof"/>
    <let name="start" type="u64" value="0"/>
    <while test="start &lt; n and is_space(line[start])" max="65537">
      <set name="start" value="start + 1"/>
    </while>
    <print value="start"/>
    <print value="line[start]"/>
    <print value="n"/>
    <halt/>
  </main>
</program>
"""


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def collect_while_tests(statements):
    """Every ArrayLoadIR appearing in a <while> test, depth first."""
    found = []

    def walk_expr(expr):
        if isinstance(expr, ArrayLoadIR):
            found.append(expr)
        for child in expr.children():
            walk_expr(child)

    def walk(nodes):
        for node in nodes:
            if isinstance(node, WhileIR):
                walk_expr(node.test)
                walk(node.body)
            elif hasattr(node, "body"):
                walk(node.body)
                alternative = getattr(node, "alternative", None)
                if alternative:
                    walk(alternative)

    walk(statements)
    return found


def run_program(binary: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([str(binary)], input=stdin,
                          capture_output=True, timeout=20)


def run_native(source: str, stdin: bytes = b"") -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory(prefix="htmlk-while-index-") as directory:
        binary = Path(directory) / "native"
        compile_source(source).write(binary)
        return run_program(binary, stdin)


def run_c_oracle(source: str, stdin: bytes = b"") -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory(prefix="htmlk-while-index-gcc-") as directory:
        work = Path(directory)
        c_path = work / "oracle.c"
        c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
        binary = work / "oracle"
        built = subprocess.run(
            ["gcc", "-std=c11", "-O2", "-w", str(c_path), "-o", str(binary)],
            capture_output=True, text=True, timeout=60)
        if built.returncode != 0:
            raise AssertionError("gcc rejected the C backend output:\n" + built.stderr)
        return run_program(binary, stdin)


def outcome(result: subprocess.CompletedProcess) -> tuple[int, bytes, bytes]:
    return result.returncode, result.stdout, result.stderr


class WhileConditionIndexProofTests(unittest.TestCase):
    def proven_while_loads(self, source: str):
        ir = lower(source, target="linux")
        rewritten, unguarded = _proven_array_bounds(ir.entry)
        return collect_while_tests(rewritten), unguarded

    def test_written_index_in_while_test_is_not_frozen_to_its_entry_value(self):
        loads, unguarded = self.proven_while_loads(MINIMAL_REPRO)
        self.assertEqual(len(loads), 1)
        load = loads[0]
        self.assertEqual(load.array.name, "a")
        self.assertIsInstance(load.index, VarIR)
        self.assertEqual(load.index.binding.name, "i")
        self.assertIs(load.bounds, BoundsRule.RUNTIME_CHECKED)
        self.assertNotIn(id(load), unguarded)

    def test_written_bytes_index_in_while_test_is_not_frozen(self):
        source = program(
            '<let name="line" type="bytes" length="8" text="  port"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 6 and line[i] == 32" max="8">'
            '<set name="i" value="i + 1"/></while>'
            '<print value="line[0]"/>')
        loads, _ = self.proven_while_loads(source)
        self.assertEqual(len(loads), 1)
        self.assertIsInstance(loads[0].index, VarIR)
        self.assertIs(loads[0].bounds, BoundsRule.RUNTIME_CHECKED)

    def test_index_not_written_by_the_body_is_still_proven_static(self):
        source = program(
            '<array name="a" type="u64" values="1, 7, 3"/>'
            '<let name="j" type="u64" value="1"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 3 and a[j] == 7" max="4">'
            '<set name="i" value="i + 1"/></while>'
            '<print value="i"/>')
        loads, _ = self.proven_while_loads(source)
        self.assertEqual(len(loads), 1)
        self.assertIsInstance(loads[0].index, LiteralIR)
        self.assertEqual(loads[0].index.value, 1)
        self.assertIs(loads[0].bounds, BoundsRule.STATIC_IN_RANGE)

    def test_array_stored_by_the_body_keeps_its_guard_in_the_while_test(self):
        source = program(
            '<array name="a" type="u64" length="2"/>'
            '<array name="b" type="u64" values="10, 20"/>'
            '<store name="a" index="0" value="1"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 4 and b[a[0]] == 20" max="4">'
            '<store name="a" index="0" value="5"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="i"/>')
        loads, unguarded = self.proven_while_loads(source)
        outer = [load for load in loads if load.array.name == "b"]
        self.assertEqual(len(outer), 1)
        self.assertIs(outer[0].bounds, BoundsRule.RUNTIME_CHECKED)
        self.assertNotIn(id(outer[0]), unguarded)


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class WhileConditionIndexDifferentialTests(unittest.TestCase):
    def assert_parity(self, source: str, expected: tuple[int, bytes, bytes],
                      stdin: bytes = b"", label: str = "") -> None:
        native = run_native(source, stdin)
        self.assertEqual(outcome(native), expected, label)
        if GCC:
            self.assertEqual(outcome(run_c_oracle(source, stdin)), expected, label)

    def test_minimal_repro_prints_two_two(self):
        # Python oracle over [32, 32, 112]: a[0] and a[1] match, a[2] stops.
        self.assert_parity(MINIMAL_REPRO, (0, b"2\n2\n", b""), label="minimal repro")

    def test_short_circuit_while_conditions_on_arrays_and_bytes(self):
        cases = {
            "u64 array": (program(
                '<array name="a" type="u64" values="32, 32, 112, 0"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 3 and a[i] == 32" max="4">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"2\n2\n"),
            "u32 array": (program(
                '<array name="a" type="u32" values="32, 32, 112"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 3 and a[i] == 32" max="4">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"2\n2\n"),
            "i64 array": (program(
                '<array name="a" type="i64" values="-1, -1, 5"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 3 and a[i] == -1" max="4">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"2\n2\n"),
            "bytes": (program(
                '<let name="line" type="bytes" length="8" text="  port"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 6 and line[i] == 32" max="8">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"2\n2\n"),
            "load first": (program(
                '<array name="a" type="u64" values="32, 32, 112, 32"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="a[i] == 32 and i &lt; 4" max="5">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"2\n2\n"),
            "dynamic compare": (program(
                '<array name="a" type="u64" values="1, 2, 3, 4"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 4 and a[i] == i + 1" max="5">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"4\n4\n"),
            "index expression": (program(
                '<array name="a" type="u64" values="0, 32, 112, 112"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 2 and a[i + 1] == 32" max="4">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"1\n1\n"),
            "nested array index": (program(
                '<array name="a" type="u64" values="5, 7, 5"/>'
                '<array name="idx" type="u64" values="0, 1, 2"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 3 and a[idx[i]] == 5" max="4">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"1\n1\n"),
        }
        for name, (source, stdout) in cases.items():
            with self.subTest(case=name):
                self.assert_parity(source, (0, stdout, b""), label=name)

    def test_leading_whitespace_skipper_matches_the_config_validator_pattern(self):
        # Literal line: "  port" -> skip two spaces, stop at 'p' (112).
        literal = """<program>
  <function name="is_space" params="c:u64" returns="bool">
    <return value="c == 32 or c == 9"/>
  </function>
  <main>
    <let name="line" type="bytes" length="64" text="  port"/>
    <let name="n" type="u64" value="6"/>
    <let name="start" type="u64" value="0"/>
    <while test="start &lt; n and is_space(line[start])" max="65537">
      <set name="start" value="start + 1"/>
    </while>
    <print value="start"/>
    <print value="line[start]"/>
    <print value="n"/>
    <halt/>
  </main>
</program>"""
        self.assert_parity(literal, (0, b"2\n112\n6\n", b""), label="literal skipper")
        # Direct byte compares: "   key=value" skips three spaces, then scans
        # to '=' (61) at index 6.
        direct = program(
            '<let name="line" type="bytes" length="64" text="   key=value"/>'
            '<let name="n" type="u64" value="12"/>'
            '<let name="start" type="u64" value="0"/>'
            '<while test="start &lt; n and (line[start] == 32 or line[start] == 9)"'
            ' max="65537"><set name="start" value="start + 1"/></while>'
            '<let name="eq" type="u64" value="start"/>'
            '<while test="eq &lt; n and line[eq] != 61" max="65537">'
            '<set name="eq" value="eq + 1"/></while>'
            '<print value="start"/><print value="eq"/><print value="line[eq]"/>')
        self.assert_parity(direct, (0, b"3\n6\n61\n", b""), label="direct skipper")
        # The same skipper reading a line from stdin, as the real validator does.
        for stdin, stdout in ((b"  port\n", b"2\n112\n6\n"),
                              (b"\t host=1\n", b"2\n104\n8\n"),
                              (b"x\n", b"0\n120\n1\n")):
            with self.subTest(stdin=stdin):
                self.assert_parity(BYTES_SKIPPER_READ, (0, stdout, b""),
                                   stdin=stdin, label="stdin skipper")

    def test_nested_while_loops_with_both_condition_indexes(self):
        # Outer runs i=0,1 (two rows); inner runs j=0,1,2 (three columns)
        # each time: count=6, i=2.
        source = program(
            '<array name="a" type="u64" values="1, 1, 0, 1"/>'
            '<array name="b" type="u64" values="1, 1, 1, 0"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="j" type="u64" value="0"/>'
            '<let name="count" type="u64" value="0"/>'
            '<while test="i &lt; 4 and a[i] == 1" max="8">'
            '<set name="j" value="0"/>'
            '<while test="j &lt; 4 and b[j] == 1" max="8">'
            '<set name="count" value="count + 1"/>'
            '<set name="j" value="j + 1"/></while>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="count"/><print value="i"/>')
        self.assert_parity(source, (0, b"6\n2\n", b""), label="nested loops")

    def test_body_index_mutations_are_reobserved_every_iteration(self):
        cases = {
            # Step by two over [5,0,5,0,5,0]: i=0,2,4 -> count=3, i=6.
            "step two": (program(
                '<array name="a" type="u64" values="5, 0, 5, 0, 5, 0"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 6 and a[i] == 5" max="8">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 2"/></while>'
                '<print value="count"/><print value="i"/>'), b"3\n6\n"),
            # Conditional extra jump after the second iteration: i=0,1,4,5.
            "conditional jump": (program(
                '<array name="a" type="u64" values="1, 1, 1, 1, 1, 1"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 6 and a[i] == 1" max="10">'
                '<set name="count" value="count + 1"/>'
                '<if test="count == 2"><set name="i" value="i + 2"/></if>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"4\n6\n"),
            # Counting down: i=5,4,3,2,1 then the guard i > 0 stops it.
            "decrement": (program(
                '<array name="a" type="u64" values="5, 5, 5, 5, 5, 5"/>'
                '<let name="i" type="u64" value="5"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 6 and a[i] == 5 and i &gt; 0" max="10">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i - 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"5\n0\n"),
        }
        for name, (source, stdout) in cases.items():
            with self.subTest(case=name):
                self.assert_parity(source, (0, stdout, b""), label=name)

    def test_body_array_element_mutation_is_observed_by_the_condition(self):
        cases = {
            # Overwrite a[i] with 99 as it is visited: i=0,1 pass, a[2]=112 stops.
            "same element": (program(
                '<array name="a" type="u64" values="32, 32, 112"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 3 and a[i] == 32" max="4">'
                '<store name="a" index="i" value="99"/>'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/><print value="a[0]"/>'),
                b"2\n2\n99\n"),
            # Patch the next element: after i=0 sets a[1]=7, the next test stops.
            "next element": (program(
                '<array name="a" type="u64" values="32, 32, 32"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 3 and a[i] == 32" max="4">'
                '<store name="a" index="i + 1" value="7"/>'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/><print value="a[1]"/>'),
                b"1\n1\n7\n"),
        }
        for name, (source, stdout) in cases.items():
            with self.subTest(case=name):
                self.assert_parity(source, (0, stdout, b""), label=name)

    def test_out_of_range_index_in_the_while_test_still_faults_like_c(self):
        # a[i] is read without an i < length guard: after i reaches 3 the next
        # loop-head evaluation must fault rather than keep reading a[0].
        source = program(
            '<array name="a" type="u64" values="32, 32, 32"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="count" type="u64" value="0"/>'
            '<while test="a[i] == 32" max="5">'
            '<set name="count" value="count + 1"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="count"/><print value="i"/>')
        self.assert_parity(source, (BOUNDS_STATUS, b"", BOUNDS_MARKER), label="c19")

    def test_out_of_range_index_after_a_body_store_faults_like_c(self):
        # b[1] succeeds on the first iteration; the body sets a[0]=5 so the
        # next test must fault on b[5] rather than reuse the pre-loop hull.
        source = program(
            '<array name="a" type="u64" length="2"/>'
            '<array name="b" type="u64" values="10, 20"/>'
            '<store name="a" index="0" value="1"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 4 and b[a[0]] == 20" max="4">'
            '<store name="a" index="0" value="5"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="i"/>')
        self.assert_parity(source, (BOUNDS_STATUS, b"", BOUNDS_MARKER), label="fault")

    def test_unbounded_while_conditions_reevaluate_the_index(self):
        cases = {
            "index guard": (program(
                '<array name="a" type="u64" values="32, 32, 112, 0"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="i &lt; 3 and a[i] == 32">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"2\n2\n"),
            "value stops loop": (program(
                '<array name="a" type="u64" values="32, 112, 32"/>'
                '<let name="i" type="u64" value="0"/>'
                '<let name="count" type="u64" value="0"/>'
                '<while test="a[i] == 32">'
                '<set name="count" value="count + 1"/>'
                '<set name="i" value="i + 1"/></while>'
                '<print value="count"/><print value="i"/>'), b"1\n1\n"),
        }
        for name, (source, stdout) in cases.items():
            with self.subTest(case=name):
                self.assert_parity(source, (0, stdout, b""), label=name)

    def test_stable_index_while_condition_still_matches_c(self):
        source = program(
            '<array name="a" type="u64" values="1, 7, 3"/>'
            '<let name="j" type="u64" value="1"/>'
            '<let name="i" type="u64" value="0"/>'
            '<let name="count" type="u64" value="0"/>'
            '<while test="i &lt; 3 and a[j] == 7" max="4">'
            '<set name="count" value="count + 1"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="count"/><print value="i"/><print value="a[j]"/>')
        self.assert_parity(source, (0, b"3\n3\n7\n", b""), label="stable index")


if __name__ == "__main__":
    unittest.main()
