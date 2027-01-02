"""N2.83: a bounded-shift counter scalar may live in RCX when its region is safe.

A loop that shifts by ``v % 64`` (or ``v & 63``) has to put the count in CL.
With ``v`` in a stack slot or a callee-saved register, every shift first
copies it into RCX (``MOV RCX, v``); the sieve marking and counting loops did
that once per iteration inside a 7- or 12-instruction body. N2.83 homes one
shift-count scalar in RCX when its whole live region (declaration through last
use, extended over every loop it is live across) is proven free of every
emitter that writes RCX for its own use. Only the statement and expression
shapes the bitset loops need are accepted, so anything else keeps the normal
allocation and stays byte-identical.

These tests pin the bounded-count shape helper, the sieve frame allocation and
disassembly (marking 9 -> 8 and counting 13 -> 12 instructions per iteration),
the refusal cases (calls, non-power-of-two moduli, literal-index static stores,
non-RMW stores, single reads, live-out counters, pair increments with a
literal delta, overlapping regions), disjoint RCX sharing, the Linux-only
gate (Ring3/kernel never call the pass), and native output / C parity.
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

from compiler import native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.ir_expr import (  # noqa: E402
    BinaryIR, IfIR, LetIR, RepeatIR, WhileIR,
)
from compiler.native_x86 import (  # noqa: E402
    RBX, RCX, R12, R13, R14, R15, _CodeGen, _bounded_shift_counter,
    _make_frame, compile_kernel_source, compile_source, compile_user_source,
)
from scripts.benchmark_linux import oracle as benchmark_oracle  # noqa: E402

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
ARRAY = '<array name="a" type="u64" length="1562501"/>'


def program(body: str) -> str:
    return f"<program><main>{body}</main></program>"


def find_let(nodes, name: str):
    for node in nodes:
        if isinstance(node, LetIR) and node.binding.name == name:
            return node.binding
        found = None
        if isinstance(node, IfIR):
            found = find_let(node.body, name) or find_let(node.alternative, name)
        elif isinstance(node, (RepeatIR, WhileIR)):
            found = find_let(node.body, name)
        if found is not None:
            return found
    return None


def optimized(source: str):
    return _CodeGen(lower(source, target="linux"))


def frame_of(source: str, **overrides):
    cg = optimized(source)
    options = dict(static_arrays=frozenset(cg._static_arrays),
                   bss_arrays=frozenset(cg._static_arrays),
                   bounded_shifts=cg._bounded_shifts)
    options.update(overrides)
    return cg, _make_frame(cg.program.entry, register_locals=True, **options)


def run_native(source: str, stdin: bytes = b"") -> tuple[int, bytes, bytes]:
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / "app"
        compile_source(source).write(binary)
        done = subprocess.run([str(binary)], input=stdin, capture_output=True,
                              timeout=20)
        return done.returncode, done.stdout, done.stderr


def check_c_parity(test: unittest.TestCase, source: str) -> None:
    native = run_native(source)
    if not GCC:
        return
    with tempfile.TemporaryDirectory() as directory:
        c_source = Path(directory) / "program.c"
        c_source.write_text(compile_html(source, target="linux"), encoding="utf-8")
        binary = Path(directory) / "reference"
        built = subprocess.run(["gcc", "-std=c11", "-O2", str(c_source), "-o", str(binary)],
                               capture_output=True, timeout=120)
        if built.returncode != 0:  # pragma: no cover - toolchain dependent
            test.skipTest("gcc could not build the C reference: "
                          + built.stderr.decode("utf-8", "replace")[:200])
        reference = subprocess.run([str(binary)], capture_output=True, timeout=20)
    test.assertEqual(native, (reference.returncode, reference.stdout, reference.stderr))


COUNT_LOOP = """
<let name="limit" value="70"/><let name="count" value="0"/><let name="sum" value="0"/>
<let name="k" value="1"/>
<while test="k &lt;= limit">
  <if test="((a[k / 64] >> (k % 64)) &amp; 1) == 0">
    <set name="count" value="count + 1"/><set name="sum" value="sum + k"/>
  </if>
  <set name="k" value="k + 1"/>
</while>
<print value="count"/><print value="sum"/>
"""


class ShapeHelperTests(unittest.TestCase):
    def test_bounded_shift_counter_recognises_mod64_and_and63(self) -> None:
        def shift(expr: str):
            source = program('<let name="v" type="u64" value="3"/>'
                             f'<let name="x" type="u64" value="{expr}"/>'
                             '<print value="x"/>')
            cg = optimized(source)
            v = find_let(cg.program.entry, "v")
            x = find_let(cg.program.entry, "x")
            value = next(node.value for node in cg.program.entry
                         if isinstance(node, LetIR) and node.binding.id == x.id)
            return v.id, value

        v_id, mod64 = shift("1 &lt;&lt; (v % 64)")
        self.assertEqual(_bounded_shift_counter(mod64), v_id)
        v_id, and63 = shift("1 &lt;&lt; (v &amp; 63)")
        self.assertEqual(_bounded_shift_counter(and63), v_id)
        _v, mod63 = shift("1 &lt;&lt; (v % 63)")
        self.assertIsNone(_bounded_shift_counter(mod63))
        _v, literal = shift("1 &lt;&lt; 6")
        self.assertIsNone(_bounded_shift_counter(literal))

    def test_non_bounded_or_other_shapes_return_none(self) -> None:
        source = program(ARRAY +
                         '<let name="v" value="1"/>'
                         '<while test="v &lt; 70">'
                         '<let name="x" value="a[v / 64] &gt;&gt; (v % 63)"/>'
                         '<let name="y" value="a[v / 64] &gt;&gt; (v % 64)"/>'
                         '<let name="z" value="a[v / 64] &gt;&gt; 3"/>'
                         '<print value="x"/><print value="y"/><print value="z"/>'
                         '<set name="v" value="v + 1"/></while><halt/>')
        cg = optimized(source)
        v = find_let(cg.program.entry, "v")
        results = {}

        def walk(nodes):
            for node in nodes:
                if isinstance(node, LetIR) and node.binding.name in ("x", "y", "z"):
                    results[node.binding.name] = _bounded_shift_counter(node.value)
                if isinstance(node, IfIR):
                    walk(node.body)
                    walk(node.alternative)
                elif isinstance(node, (RepeatIR, WhileIR)):
                    walk(node.body)

        walk(cg.program.entry)
        self.assertIsNone(results["x"])   # v % 63 is not the 64-count form
        self.assertIsNone(results["z"])   # literal count
        # The structural helper still names v for the `% 64` shift; whether
        # the proof pass accepts the region is tested at the frame level.
        self.assertEqual(results["y"], v.id)


class AllocationTests(unittest.TestCase):
    def test_sieve_places_both_loop_counters_in_rcx(self) -> None:
        source = (ROOT / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        cg, frame = frame_of(source)
        m = find_let(cg.program.entry, "m")
        k = find_let(cg.program.entry, "k")
        p = find_let(cg.program.entry, "p")
        limit = find_let(cg.program.entry, "limit")
        count = find_let(cg.program.entry, "count")
        summ = find_let(cg.program.entry, "sum")
        self.assertEqual(frame.registers[m.id], RCX)
        self.assertEqual(frame.registers[k.id], RCX)
        self.assertNotIn(m.id, frame.slots)
        self.assertNotIn(k.id, frame.slots)
        self.assertEqual(frame.registers[p.id], R12)
        self.assertEqual(frame.registers[limit.id], R13)
        self.assertEqual(frame.registers[count.id], R14)
        self.assertEqual(frame.registers[summ.id], R15)
        self.assertIn(RCX, frame.homes())
        self.assertEqual(frame.size, 16)

    def test_default_frame_arguments_keep_the_old_allocation(self) -> None:
        source = (ROOT / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        cg = optimized(source)
        frame = _make_frame(cg.program.entry, register_locals=True,
                            static_arrays=frozenset(cg._static_arrays))
        m = find_let(cg.program.entry, "m")
        k = find_let(cg.program.entry, "k")
        self.assertNotIn(RCX, frame.homes())
        self.assertEqual(frame.registers[m.id], RBX)
        self.assertEqual(frame.registers[k.id], R12)

    def test_disjoint_sequential_counters_share_rcx(self) -> None:
        source = program(ARRAY + COUNT_LOOP +
                         '<let name="m" value="1"/>'
                         '<while test="m &lt;= limit">'
                         '<if test="((a[m / 64] >> (m % 64)) &amp; 1) == 0">'
                         '<set name="count" value="count + 1"/>'
                         '<set name="sum" value="sum + m"/></if>'
                         '<set name="m" value="m + 1"/></while>'
                         '<print value="count"/><print value="sum"/><halt/>')
        cg, frame = frame_of(source)
        k = find_let(cg.program.entry, "k")
        m = find_let(cg.program.entry, "m")
        self.assertEqual(frame.registers[k.id], RCX)
        self.assertEqual(frame.registers[m.id], RCX)
        self.assertNotIn(k.id, frame.slots)
        self.assertNotIn(m.id, frame.slots)

    def test_nested_loop_takes_rcx_only_for_the_safe_inner_counter(self) -> None:
        source = program(ARRAY +
                         '<let name="limit" value="100"/><let name="count" value="0"/>'
                         '<let name="k" value="2"/>'
                         '<while test="k &lt; limit">'
                         '<let name="m" value="k * 3"/>'
                         '<while test="m &lt; limit">'
                         '<if test="((a[m / 64] >> (m % 64)) &amp; 1) == 0">'
                         '<set name="count" value="count + 1"/></if>'
                         '<set name="m" value="m + 1"/></while>'
                         '<set name="k" value="k + 1"/></while>'
                         '<print value="count"/><print value="count"/><halt/>')
        cg, frame = frame_of(source)
        k = find_let(cg.program.entry, "k")
        m = find_let(cg.program.entry, "m")
        # The outer region contains the inner shift, whose count is m, not k,
        # so only the inner counter is proven and takes RCX.
        self.assertEqual(frame.registers[m.id], RCX)
        self.assertNotEqual(frame.registers.get(k.id), RCX)

    def test_single_read_counter_keeps_normal_allocation(self) -> None:
        source = program(ARRAY +
                         '<let name="limit" value="100"/><let name="x" value="0"/>'
                         '<let name="k" value="2"/>'
                         '<while test="k &lt; limit">'
                         '<set name="x" value="a[k / 64] &gt;&gt; (k % 64)"/>'
                         '<set name="k" value="k + 1"/></while>'
                         '<print value="x"/><print value="x"/><halt/>')
        cg, frame = frame_of(source)
        k = find_let(cg.program.entry, "k")
        self.assertNotEqual(frame.registers.get(k.id), RCX)

    def test_counter_read_after_the_loop_is_refused(self) -> None:
        source = program(ARRAY +
                         '<let name="limit" value="100"/>'
                         '<let name="k" value="2"/>'
                         '<while test="k &lt; limit">'
                         '<store name="a" index="k / 64" '
                         'value="a[k / 64] | (1 &lt;&lt; (k % 64))"/>'
                         '<set name="k" value="k + 1"/></while>'
                         '<print value="k"/><print value="k"/><halt/>')
        cg, frame = frame_of(source)
        k = find_let(cg.program.entry, "k")
        # The region now reaches the print calls after the loop, which clobber
        # RCX, so the counter keeps its normal home.
        self.assertNotEqual(frame.registers.get(k.id), RCX)

    def test_call_inside_the_loop_is_refused(self) -> None:
        source = program(ARRAY +
                         '<let name="limit" value="100"/>'
                         '<let name="k" value="2"/>'
                         '<while test="k &lt; limit">'
                         '<store name="a" index="k / 64" '
                         'value="a[k / 64] | (1 &lt;&lt; (k % 64))"/>'
                         '<print value="k"/>'
                         '<set name="k" value="k + 1"/></while><halt/>')
        cg, frame = frame_of(source)
        k = find_let(cg.program.entry, "k")
        self.assertNotEqual(frame.registers.get(k.id), RCX)

    def test_non_power_of_two_modulo_in_region_is_refused(self) -> None:
        source = program(ARRAY +
                         '<let name="limit" value="100"/><let name="count" value="0"/>'
                         '<let name="k" value="2"/>'
                         '<while test="k &lt; limit">'
                         '<if test="((a[k / 64] >> (k % 64)) &amp; 1) == (k % 3)">'
                         '<set name="count" value="count + 1"/></if>'
                         '<set name="k" value="k + 1"/></while>'
                         '<print value="count"/><print value="count"/><halt/>')
        cg, frame = frame_of(source)
        k = find_let(cg.program.entry, "k")
        self.assertNotEqual(frame.registers.get(k.id), RCX)

    def test_literal_index_static_store_is_refused(self) -> None:
        # A constant limit folds k/64 to the literal 0, so `_emit_store` takes
        # the static "bss" element branch rather than the flat RMW path; the
        # general value lowering loads a[0] into RCX for the AND, which would
        # clobber an RCX counter. The pass must refuse the loop.
        source = program(ARRAY +
                         '<let name="limit" value="3"/><let name="x" value="0"/>'
                         '<let name="k" value="1"/>'
                         '<while test="k &lt;= limit">'
                         '<store name="a" index="k / 64" '
                         'value="a[k / 64] &amp; (1 &lt;&lt; (k % 64))"/>'
                         '<set name="x" value="x + a[0]"/><set name="k" value="k + 1"/></while>'
                         '<print value="x"/><print value="x"/><halt/>')
        cg, frame = frame_of(source)
        k = find_let(cg.program.entry, "k")
        self.assertNotEqual(frame.registers.get(k.id), RCX)

    def test_non_rmw_store_with_computed_index_is_refused(self) -> None:
        for store in ('<store name="a" index="k / 64" value="k"/>',
                      '<store name="a" index="k / 64" '
                      'value="a[k / 64] - (1 &lt;&lt; (k % 64))"/>'):
            with self.subTest(store=store):
                source = program(ARRAY +
                                 '<let name="limit" value="100"/>'
                                 '<let name="k" value="2"/>'
                                 '<while test="k &lt; limit">' + store +
                                 '<set name="k" value="k + 1"/></while>'
                                 '<print value="a[0]"/><print value="a[0]"/><halt/>')
                cg, frame = frame_of(source)
                k = find_let(cg.program.entry, "k")
                self.assertNotEqual(frame.registers.get(k.id), RCX)

    def test_pair_increment_with_literal_delta_is_refused(self) -> None:
        source = program(ARRAY +
                         '<let name="limit" value="100"/><let name="count" value="0"/>'
                         '<let name="sum" value="0"/><let name="k" value="2"/>'
                         '<while test="k &lt; limit">'
                         '<if test="((a[k / 64] >> (k % 64)) &amp; 1) == 0">'
                         '<set name="count" value="count + 1"/>'
                         '<set name="sum" value="sum + 7"/></if>'
                         '<set name="k" value="k + 1"/></while>'
                         '<print value="count"/><print value="count"/>'
                         '<print value="sum"/><print value="sum"/><halt/>')
        cg, frame = frame_of(source)
        k = find_let(cg.program.entry, "k")
        count = find_let(cg.program.entry, "count")
        # count/sum are homed, so the pair fold applies; its delta is a
        # literal that would be loaded through RCX, so k is refused.
        self.assertIn(count.id, frame.registers)
        self.assertNotEqual(frame.registers.get(k.id), RCX)

    def test_register_locals_off_never_runs_the_pass(self) -> None:
        source = (ROOT / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        cg = optimized(source)
        with mock.patch.object(native_x86, "_shift_counter_homes",
                               side_effect=AssertionError("pass ran off the Linux gate")):
            frame = _make_frame(cg.program.entry, register_locals=False)
        self.assertIsNone(frame.registers)

    def test_ring3_and_kernel_never_call_the_pass(self) -> None:
        source = ('<kernel arch="x86_64">'
                  '<function name="f" params="x:u64" returns="u64">'
                  '<let name="s" type="u64" value="0"/>'
                  '<let name="k" type="u64" value="1"/>'
                  '<while test="k &lt; 4" max="8">'
                  '<set name="s" value="s + (1 &lt;&lt; (k % 64)) + x"/>'
                  '<set name="k" value="k + 1"/></while>'
                  '<return value="s"/></function>'
                  '<onboot><print value="f(1)"/><halt/></onboot></kernel>')
        expected_user = compile_user_source(source).image
        expected_kernel = compile_kernel_source(source).obj
        with mock.patch.object(native_x86, "_shift_counter_homes",
                               side_effect=AssertionError("pass ran on Ring3/kernel")):
            self.assertEqual(compile_user_source(source).image, expected_user)
            self.assertEqual(compile_kernel_source(source).obj, expected_kernel)

    def test_linux_compile_calls_the_pass(self) -> None:
        source = program(ARRAY + COUNT_LOOP + '<halt/>')
        calls = []
        real = native_x86._shift_counter_homes

        def counting(*arguments, **keywords):
            result = real(*arguments, **keywords)
            calls.append(result)
            return result

        with mock.patch.object(native_x86, "_shift_counter_homes", counting):
            compile_source(source)
        self.assertTrue(any(calls))


class EncodingTests(unittest.TestCase):
    def test_sieve_disassembly_has_the_eight_and_twelve_instruction_loops(self) -> None:
        source = (ROOT / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        image = compile_source(source)
        text = bytes(image.text)
        self.assertEqual(len(text), 1349)
        self.assertEqual(len(image.data), 139)
        self.assertEqual(len(image.elf), 1875)
        mark_fast = bytes.fromhex("49 89 ca 49 c1 ea 06 b8 01 00 00 00 48 d3 e0")
        self.assertEqual(text.count(mark_fast), 1)
        mark_full = bytes.fromhex(
            "49 89 ca 49 c1 ea 06 b8 01 00 00 00 48 d3 e0 "
            "4a 09 04 d5 28 10 42 00 4c 01 e1 4c 39 e9 76 e1")
        self.assertEqual(text.count(mark_full), 1)
        count_full = bytes.fromhex(
            "48 89 c8 48 c1 e8 06 48 8b 04 c5 28 10 42 00 48 d3 e8 "
            "48 83 e0 01 48 ff c8 49 29 c6 48 21 c8 49 01 c7 48 ff c1 "
            "4c 39 e9")
        self.assertEqual(text.count(count_full), 1)
        # No MOV RCX, RBX k-copy (the old marking loop) remains, and RCX is
        # the count register for both shift forms (fast/slow copies plus the
        # outer p bit test).
        self.assertEqual(text.count(bytes.fromhex("48 89 d9")), 0)
        self.assertEqual(text.count(bytes.fromhex("48 d3 e0")), 2)
        self.assertEqual(text.count(bytes.fromhex("48 d3 e8")), 3)
        # The two remaining r12 -> rcx copies belong to the outer p bit test
        # and the marking let value (p*p), not the inner loops.
        self.assertEqual(text.count(bytes.fromhex("4c 89 e1")), 2)

    def test_sieve_matches_the_benchmark_oracle(self) -> None:
        if not HOST:
            self.skipTest("executes native Linux")
        source = (ROOT / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        for n in (1000, 10000):
            with self.subTest(n=n):
                stdin = f"{n}\n".encode("ascii")
                rc, stdout, stderr = run_native(source, stdin)
                self.assertEqual((rc, stderr), (0, b""))
                self.assertEqual(stdout, benchmark_oracle("sieve", stdin))


@unittest.skipUnless(HOST, "executes native Linux")
class ExecutionTests(unittest.TestCase):
    def test_count_loop_matches_expected_and_c(self) -> None:
        source = program(ARRAY + COUNT_LOOP + '<halt/>')
        rc, stdout, stderr = run_native(source)
        self.assertEqual((rc, stderr), (0, b""))
        # Empty bitset: all 70 values pass the zero-bit test.
        self.assertEqual(stdout, b"70\n2485\n")
        check_c_parity(self, source)

    def test_mark_then_count_with_and_mask_matches_c(self) -> None:
        source = program(
            ARRAY +
            '<let name="limit" value="140"/><let name="count" value="0"/>'
            '<let name="sum" value="0"/>'
            '<let name="k" value="1"/>'
            '<while test="k &lt;= limit">'
            '<store name="a" index="k / 64" '
            'value="a[k / 64] | (1 &lt;&lt; (k &amp; 63))"/>'
            '<set name="k" value="k + 1"/></while>'
            '<let name="j" value="1"/>'
            '<while test="j &lt;= limit">'
            '<if test="((a[j / 64] >> (j &amp; 63)) &amp; 1) == 0">'
            '<set name="count" value="count + 1"/>'
            '<set name="sum" value="sum + j"/></if>'
            '<set name="j" value="j + 1"/></while>'
            '<print value="count"/><print value="sum"/><halt/>')
        rc, stdout, stderr = run_native(source)
        self.assertEqual((rc, stderr), (0, b""))
        # Bit k set for k = 1..140, so every tested bit is one: count 0, sum 0.
        self.assertEqual(stdout, b"0\n0\n")
        check_c_parity(self, source)

    def test_whole_sieve_program_matches_c(self) -> None:
        source = (ROOT / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        rc, stdout, stderr = run_native(source, b"5000\n")
        self.assertEqual((rc, stderr), (0, b""))
        self.assertEqual(stdout, benchmark_oracle("sieve", b"5000\n"))
        check_c_parity_for_stdin = source.replace(
            '<input name="n" type="u64"/>',
            '<let name="n" type="u64" value="5000"/>')
        check_c_parity(self, check_c_parity_for_stdin)

    def test_literal_delta_pair_refusal_executes_correctly(self) -> None:
        source = program(
            ARRAY +
            '<let name="limit" value="80"/><let name="count" value="0"/>'
            '<let name="sum" value="0"/><let name="k" value="2"/>'
            '<while test="k &lt; limit">'
            '<if test="((a[k / 64] >> (k % 64)) &amp; 1) == 0">'
            '<set name="count" value="count + 1"/>'
            '<set name="sum" value="sum + 7"/></if>'
            '<set name="k" value="k + 1"/></while>'
            '<print value="count"/><print value="sum"/><halt/>')
        rc, stdout, stderr = run_native(source)
        self.assertEqual((rc, stderr), (0, b""))
        pairs = 80 - 2
        self.assertEqual(stdout, f"{pairs}\n{7 * pairs}\n".encode("ascii"))
        check_c_parity(self, source)

    def test_nested_loop_program_matches_expected(self) -> None:
        source = program(
            ARRAY +
            '<let name="limit" value="100"/><let name="count" value="0"/>'
            '<let name="k" value="2"/>'
            '<while test="k &lt; limit">'
            '<let name="m" value="k * 3"/>'
            '<while test="m &lt; limit">'
            '<if test="((a[m / 64] >> (m % 64)) &amp; 1) == 0">'
            '<set name="count" value="count + 1"/></if>'
            '<set name="m" value="m + 1"/></while>'
            '<set name="k" value="k + 1"/></while>'
            '<print value="count"/><print value="count"/><halt/>')
        expected = 0
        k = 2
        while k < 100:
            m = k * 3
            while m < 100:
                expected += 1
                m += 1
            k += 1
        rc, stdout, stderr = run_native(source)
        self.assertEqual((rc, stderr), (0, b""))
        self.assertEqual(stdout, f"{expected}\n{expected}\n".encode("ascii"))
        check_c_parity(self, source)

    def test_refused_call_in_loop_program_matches_c(self) -> None:
        source = program(
            ARRAY +
            '<let name="limit" value="20"/><let name="count" value="0"/>'
            '<let name="k" value="1"/>'
            '<while test="k &lt;= limit">'
            '<store name="a" index="k / 64" '
            'value="a[k / 64] | (1 &lt;&lt; (k % 64))"/>'
            '<set name="count" value="count + a[k / 64]"/><print value="k"/>'
            '<set name="k" value="k + 1"/></while>'
            '<print value="count"/><halt/>')
        rc, stdout, stderr = run_native(source)
        self.assertEqual((rc, stderr), (0, b""))
        expected_lines = [str(k) for k in range(1, 21)]
        # a[0] holds bits 1..k after the k-th store: 2**(k+1) - 2 each time.
        expected_lines.append(str(sum((1 << (k + 1)) - 2 for k in range(1, 21))))
        self.assertEqual(stdout.decode().split(), expected_lines)
        check_c_parity(self, source)


if __name__ == "__main__":
    unittest.main()
