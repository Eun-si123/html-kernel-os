"""N2.81: a non-zero ``<for>`` index aliases its loop counter register.

N2.42/N2.69 aliased a loop index to the hidden counter register (or its temp
slot) only when ``from`` was zero, because the counter always ran 0..count-1
and the visible index was ``counter + first``. A non-zero ``from`` therefore
kept a stack slot and copied ``LEA home+first -> slot`` at the top of every
iteration (fizzbuzz's ``from=1`` loop: 27 instructions per plain iteration).

N2.81 lets the counter start at ``first`` instead, so the visible index IS the
counter register and the bound becomes ``first + count`` (restricted to a
non-negative literal start whose bound still fits the sign-extended imm32
compare). ``_emit_repeat`` initialises an aliased counter with its ``first``
value and compares against ``first + count``; loops that are not aliased keep
the 0-based counter and the copy exactly as before. The magic-reciprocal
``x % d == 0`` test also compares a register-homed dividend in place instead
of copying it back through RAX, removing the last reload on the fizzbuzz path.

These tests pin the bound rule, the aliased frame/register assignment, the
decline cases (written index, bound above 0x7FFFFFFF, negative IR start), the
SSE2 byte-sum loop with a non-zero start, Ring3/kernel isolation, the
fizzbuzz encodings and oracle, and native <-> C parity across boundaries.
"""
from __future__ import annotations

from pathlib import Path
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import Pos, RepeatIR, lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    RBX, _for_index_alias_bound, _loop_index_alias_homes, _make_frame,
    compile_kernel_source, compile_source, compile_user_source,
)
from scripts.benchmark_linux import oracle as benchmark_oracle  # noqa: E402

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
INDEX_STORE = bytes.fromhex("48 89 45 f8")      # MOV [rbp-8], RAX
INDEX_RELOAD = bytes.fromhex("48 8b 45 f8")     # MOV RAX, [rbp-8]
PUSH_ONE_POP_RBX = bytes.fromhex("6a 01 5b")    # compact MOV rbx, 1
FIZZ_BOUND = bytes.fromhex("48 81 fb 41 42 0f 00")  # CMP RBX, 1000001
CMP_RBX_RDX = bytes.fromhex("48 39 d3")         # CMP RBX, RDX


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def first_repeat(entry):
    found = []

    def walk(nodes):
        for node in nodes:
            if isinstance(node, RepeatIR):
                found.append(node)
            if hasattr(node, "body"):
                walk(node.body)
            if hasattr(node, "alternative"):
                walk(node.alternative)

    walk(entry)
    return found[0]


def run_native(source: str, stdin: bytes = b"") -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory(prefix="htmlk-n281-") as directory:
        binary = Path(directory) / "native"
        compile_source(source).write(binary)
        return subprocess.run([str(binary)], input=stdin,
                              capture_output=True, timeout=20)


def check_parity(case: unittest.TestCase, source: str, stdin: bytes = b"",
                 outcome: tuple[int, bytes, bytes] | None = None
                 ) -> subprocess.CompletedProcess:
    if not HOST:
        case.skipTest("executes Linux x86-64 machine code")
    native = run_native(source, stdin)
    if outcome is not None:
        case.assertEqual((native.returncode, native.stdout, native.stderr), outcome)
    if GCC:
        with tempfile.TemporaryDirectory(prefix="htmlk-n281-gcc-") as directory:
            c_path = Path(directory) / "oracle.c"
            c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
            oracle_path = Path(directory) / "oracle"
            built = subprocess.run(
                ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(c_path), "-o", str(oracle_path)],
                capture_output=True, text=True, timeout=60)
            case.assertEqual(built.returncode, 0, built.stderr)
            want = subprocess.run([str(oracle_path)], input=stdin,
                                  capture_output=True, timeout=20)
            case.assertEqual(
                (native.returncode, native.stdout, native.stderr),
                (want.returncode, want.stdout, want.stderr))
    return native


def sum_loop(first: int, last: int, body: str = "") -> str:
    return program(
        '<let name="x" type="u64" value="0"/>'
        f'<for name="i" from="{first}" to="{last}">'
        f'{body}<set name="x" value="x + i"/></for><print value="x"/>')


class ForIndexAliasBoundTests(unittest.TestCase):
    def test_for_index_alias_bound_range(self) -> None:
        def bound(first, count):
            node = RepeatIR(pos=Pos(1, 1), scope=(), weight=1, count=count,
                            body=(), index=None, source_form="for", first=first)
            return _for_index_alias_bound(node)

        self.assertEqual(bound(None, 4), 4)
        self.assertEqual(bound(0, 4), 4)
        self.assertEqual(bound(1, 1), 2)
        self.assertEqual(bound(2, 4), 6)
        self.assertEqual(bound(2147483643, 4), 0x7FFFFFFF)
        self.assertIsNone(bound(2147483644, 4))       # 0x80000000 > imm32 max
        self.assertIsNone(bound(2147483647, 1))
        self.assertIsNone(bound(10 ** 12, 1))
        self.assertIsNone(bound(-1, 4))

    def test_small_nonzero_start_aliases_counter_register(self) -> None:
        source = sum_loop(2, 5)
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        loop = first_repeat(entry)
        home = frame.counters[id(loop)]
        self.assertEqual(frame.registers[loop.index.id], home)
        self.assertNotIn(loop.index.id, frame.slots)
        self.assertEqual(frame.repeat_index_aliases, frozenset())
        check_parity(self, source, outcome=(0, b"14\n", b""))

    def test_zero_start_keeps_the_existing_alias(self) -> None:
        source = sum_loop(0, 3)
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        loop = first_repeat(entry)
        self.assertEqual(frame.registers[loop.index.id], frame.counters[id(loop)])
        self.assertNotIn(INDEX_STORE, compile_source(source).text)
        check_parity(self, source, outcome=(0, b"6\n", b""))

    def test_written_index_declines_the_alias(self) -> None:
        source = sum_loop(1, 4, '<set name="i" value="i + 10"/>')
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        loop = first_repeat(entry)
        self.assertNotIn(loop.index.id, frame.registers)
        self.assertIn(loop.index.id, frame.slots)
        self.assertEqual(frame.repeat_index_aliases, frozenset())
        check_parity(self, source, outcome=(0, b"50\n", b""))

    def test_bound_above_imm32_declines_the_alias(self) -> None:
        source = sum_loop(2147483647, 2147483650)
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        loop = first_repeat(entry)
        self.assertNotIn(loop.index.id, frame.registers)
        self.assertIn(loop.index.id, frame.slots)
        self.assertIn(INDEX_STORE, compile_source(source).text)
        check_parity(self, source, outcome=(0, b"8589934594\n", b""))

    def test_bound_at_imm32_max_still_aliases(self) -> None:
        source = sum_loop(2147483643, 2147483646)
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True, compact_layout=True)
        loop = first_repeat(entry)
        self.assertEqual(frame.registers[loop.index.id], frame.counters[id(loop)])
        expected = sum(range(2147483643, 2147483647))
        check_parity(self, source, outcome=(0, f"{expected}\n".encode(), b""))

    def test_negative_ir_start_declines_the_alias(self) -> None:
        source = sum_loop(1, 4)
        entry = lower(source, target="linux").entry
        loop = first_repeat(entry)
        negative = replace(loop, first=-1)
        self.assertIsNone(_for_index_alias_bound(negative))
        self.assertEqual(
            _loop_index_alias_homes((negative,), {id(negative): RBX}, {}), {})
        self.assertEqual(
            _loop_index_alias_homes((loop,), {id(loop): RBX}, {}),
            {loop.index.id: RBX})

    def test_sse2_bytes_sum_loop_with_nonzero_start(self) -> None:
        source = program(
            '<let name="b" type="bytes" length="64" '
            'text="abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ!!"/>'
            '<let name="s" type="u64" value="0"/>'
            '<for name="i" from="1" to="40">'
            '<set name="s" value="s + u64(b[i])"/></for>'
            '<print value="s"/>')
        image = compile_source(source)
        self.assertIn(bytes.fromhex("0f f6"), image.text)   # PSADBW vector loop
        self.assertIn(PUSH_ONE_POP_RBX, image.text)
        self.assertNotIn(INDEX_STORE, image.text)
        self.assertNotIn(INDEX_RELOAD, image.text)
        data = b"abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ!!"
        expected = sum(data[1:41])
        check_parity(self, source, outcome=(0, f"{expected}\n".encode(), b""))

    def test_small_non_vector_bytes_sum_with_nonzero_start(self) -> None:
        source = program(
            '<let name="b" type="bytes" length="16" text="0123456789abcdef"/>'
            '<let name="s" type="u64" value="0"/>'
            '<for name="i" from="3" to="10">'
            '<set name="s" value="s + u64(b[i])"/></for>'
            '<print value="s"/>')
        expected = sum(b"0123456789abcdef"[3:11])
        check_parity(self, source, outcome=(0, f"{expected}\n".encode(), b""))


class ForIndexAliasExecutionTests(unittest.TestCase):
    FUNCTIONS = ('<function name="twice" params="x:u64" returns="u64">'
                 '<return value="x * 2"/></function>')

    def test_control_flow_and_nested_nonzero_loops(self) -> None:
        cases = [
            (program('<let name="s" type="u64" value="0"/>'
                     '<for name="i" from="1" to="4">'
                     '<if test="i == 2"><continue/></if>'
                     '<if test="i == 4"><break/></if>'
                     '<set name="s" value="s + i"/></for><print value="s"/>'),
             b"4\n"),
            (program('<let name="x" type="u64" value="0"/>'
                     '<for name="i" from="2" to="4">'
                     '<for name="j" from="10" to="12">'
                     '<set name="x" value="x + i * j"/></for></for>'
                     '<print value="x"/>'),
             b"297\n"),
            (program('<array name="a" type="u64" length="8"/>'
                     '<for name="i" from="1" to="7">'
                     '<store name="a" index="i" value="i * 2"/></for>'
                     '<print value="a[7]"/><print value="a[1]"/>'),
             b"14\n2\n"),
            (program('<for name="i" from="1" to="4">'
                     '<print value="twice(i)"/></for>', self.FUNCTIONS),
             b"2\n4\n6\n8\n"),
            (program('<for name="i" from="100" to="102">'
                     '<print value="i"/></for>'
                     '<for name="k" from="1" to="1"><print value="k"/></for>'),
             b"100\n101\n102\n1\n"),
            (program('<let name="s" type="u64" value="0"/>'
                     '<for name="i" from="1" to="20">'
                     '<set name="s" value="s + i % 15"/></for>'
                     '<print value="s"/>'),
             f"{sum(i % 15 for i in range(1, 21))}\n".encode()),
        ]
        for source, expected in cases:
            with self.subTest(expected=expected):
                check_parity(self, source, outcome=(0, expected, b""))

    def test_batched_first_and_count_matrix(self) -> None:
        parts = []
        expected = []
        for first in (0, 1, 2, 5, 7, 31, 100, 255, 256, 4096):
            for count in (1, 2, 3, 8, 15, 16, 17):
                last = first + count - 1
                parts.append(
                    f'<let name="s_{first}_{count}" type="u64" value="0"/>'
                    f'<for name="i_{first}_{count}" from="{first}" to="{last}">'
                    f'<set name="s_{first}_{count}" '
                    f'value="s_{first}_{count} + i_{first}_{count} * 3 + 1"/>'
                    f'</for><print value="s_{first}_{count}"/>')
                expected.append(sum(i * 3 + 1 for i in range(first, first + count)))
        source = program("".join(parts))
        check_parity(self, source,
                     outcome=(0, "".join(f"{v}\n" for v in expected).encode(), b""))

    def test_randomized_programs_match_generated_c(self) -> None:
        rng = random.Random(281)
        templates = (
            '<let name="s" type="u64" value="{acc}"/>'
            '<for name="i" from="{first}" to="{last}">'
            '<set name="s" value="s + (i % 7) * {k} + {bias}"/></for>'
            '<print value="s"/>',
            '<let name="s" type="u64" value="{acc}"/>'
            '<for name="i" from="{first}" to="{last}">'
            '<if test="i % 2 == 0"><set name="s" value="s + i"/>'
            '</if><else><set name="s" value="s + {k}"/></else></for>'
            '<print value="s"/>',
            '<let name="s" type="u64" value="{acc}"/>'
            '<for name="i" from="{first}" to="{last}">'
            '<if test="i % 3 == 0"><continue/></if>'
            '<set name="s" value="s + i * {k}"/></for>'
            '<print value="s"/>',
        )
        for case in range(8):
            first = rng.choice([0, 1, 2, 3, 9, 40, 1000])
            count = rng.randint(1, 25)
            template = templates[case % len(templates)]
            source = program(template.format(
                acc=rng.randint(0, 9), first=first, last=first + count - 1,
                k=rng.randint(1, 9), bias=rng.randint(0, 5)))
            with self.subTest(case=case):
                check_parity(self, source)


class ForIndexAliasTargetTests(unittest.TestCase):
    def test_ring3_and_kernel_never_alias_an_index(self) -> None:
        source = (
            '<kernel arch="x86_64">'
            '<function name="f" params="x:u64" returns="u64">'
            '<let name="s" type="u64" value="0"/>'
            '<for name="i" from="1" to="4"><set name="s" value="s + i + x"/></for>'
            '<return value="s"/></function>'
            '<onboot><print value="f(1)"/><halt/></onboot></kernel>')
        expected_user = compile_user_source(source).image
        expected_kernel = compile_kernel_source(source).obj

        def refuse(*_arguments, **_keywords):
            raise AssertionError("the loop-index alias ran outside the Linux gate")

        with mock.patch.object(native_x86, "_loop_index_alias_homes", refuse):
            self.assertEqual(compile_user_source(source).image, expected_user)
            self.assertEqual(compile_kernel_source(source).obj, expected_kernel)
        linux_source = program(
            '<let name="s" type="u64" value="0"/>'
            '<for name="i" from="1" to="4">'
            '<set name="s" value="s + i"/></for><print value="s"/>')
        entry = lower(linux_source, target="linux").entry
        frame = _make_frame(entry, register_locals=False)
        loop = first_repeat(entry)
        self.assertIsNone(frame.registers)
        self.assertIsNone(frame.counters)
        self.assertIn(loop.index.id, frame.slots)


class FizzbuzzN281Tests(unittest.TestCase):
    def test_fizzbuzz_encodings(self) -> None:
        source = (ROOT / "benchmarks" / "linux" / "fizzbuzz.html").read_text(
            encoding="utf-8")
        image = compile_source(source)
        text = bytes(image.text)
        self.assertEqual(len(text), 409)
        self.assertEqual(len(image.data), 251)
        self.assertIn(PUSH_ONE_POP_RBX, text)         # counter starts at 1
        self.assertNotIn(bytes.fromhex("31 db"), text)  # no XOR EBX, EBX
        self.assertIn(FIZZ_BOUND, text)               # bound is 1 + 1_000_000
        self.assertEqual(text.count(CMP_RBX_RDX), 3)  # three in-place mod tests
        self.assertNotIn(INDEX_STORE, text)
        self.assertNotIn(INDEX_RELOAD, text)
        self.assertNotIn(bytes.fromhex("48 8d 43 01"), text)  # no LEA 1(rbx)

    def test_fizzbuzz_matches_the_oracle(self) -> None:
        if not HOST:
            self.skipTest("executes Linux x86-64 machine code")
        source = (ROOT / "benchmarks" / "linux" / "fizzbuzz.html").read_text(
            encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-n281-fizz-") as directory:
            binary = Path(directory) / "fizzbuzz"
            compile_source(source).write(binary)
            observed = subprocess.run([str(binary)], capture_output=True, timeout=30)
        expected = benchmark_oracle("fizzbuzz")
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))


if __name__ == "__main__":
    unittest.main()
