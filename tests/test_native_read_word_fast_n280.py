"""N2.80: read_word fast-path scanner for the Linux <read mode="word"> helper.

N2.71 put the stdin cursor (RSI), its end (RDX), the buffer (RDI) and cap
(RCX) in registers and kept a per-byte refill check in the content loop
(10 instructions per content byte). A refill happens only once per 64 KiB, so
N2.80 adds a gate at the first content byte: when the remaining buffered
bytes strictly exceed cap (RDX - RSI > RCX), every byte the cap check accepts
still has a following byte inside the buffer, and the fast loop drops the
per-byte refill check (8 instructions per content byte). The original loop
stays as the slow path for the boundary cases (remaining bytes <= cap).

These tests pin the gate and fast-loop encodings, the preserved slow loop,
the Ring3/kernel boundary (no gate outside the Linux path), exact boundary
inputs where the gate switches between fast and slow (avail == cap and
avail == cap + 1 at a 64 KiB chunk edge), EOF before/at/after cap, words
crossing refill boundaries, whitespace refills, huge caps, the benchmark
wordcount oracle, and C <-> --native parity for every probe.
"""
from __future__ import annotations

from pathlib import Path
import platform
import re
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
from compiler.native_x86 import (  # noqa: E402
    INPUT_WORD_TABLE, R9, RCX, RDI, R8, R11, _ALU, _Assembler,
    compile_kernel_source, compile_source, compile_user_source,
)
from scripts.benchmark_linux import oracle as benchmark_oracle  # noqa: E402
from scripts.benchmark_linux import wordcount_text  # noqa: E402

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
WHITESPACE = frozenset({0x20, 0x09, 0x0A, 0x0B, 0x0C, 0x0D})
EOF_MARKER = b"HTMLK_INPUT_ERROR: EOF\n"
OUT_OF_RANGE_MARKER = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
REFILL_BYTES = 65536

# N2.80 gate: MOV R9,RDX / SUB R9,RSI / SUB R9,RCX / JBE rel8 (slow loop).
GATE = bytes.fromhex("49 89 d1 49 29 f1 49 29 c9 76")
CMP_CAP = bytes.fromhex("49 39 c8")            # CMP R8, RCX
STORE_BYTE = bytes.fromhex("42 88 04 07")      # MOV [rdi+r8], al
INC_R8 = bytes.fromhex("49 ff c0")             # INC R8
LOAD_BYTE = bytes.fromhex("0f b6 06")          # MOVZX EAX, byte [rsi]
INC_RSI = bytes.fromhex("48 ff c6")            # INC RSI
CLASSIFY = bytes.fromhex("41 80 3c 03 00")     # CMP byte [r11+rax], 0
CMP_CURSOR = bytes.fromhex("48 39 d6")         # CMP RSI, RDX


def native_program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def word_echo_program(cap: int) -> str:
    """Print every word, its length, then the word/byte totals."""
    return native_program(
        f'<let name="b" type="bytes" length="{cap}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>'
        '<let name="words" type="u64" value="0"/>'
        '<let name="total" type="u64" value="0"/>'
        '<while test="done == false">'
        '<read into="b" count="n" mode="word" eof="done"/>'
        '<if test="done == false">'
        '<print value="b" length="n"/>'
        '<print value="n"/>'
        '<set name="words" value="words + 1"/>'
        '<set name="total" value="total + n"/>'
        '</if></while>'
        '<print value="words"/><print value="total"/>')


def simulate_words(data: bytes, cap: int):
    """Python model of repeated allow_eof word reads -> (words, error)."""
    words: list[bytes] = []
    index = 0
    while True:
        while index < len(data) and data[index] in WHITESPACE:
            index += 1
        if index >= len(data):
            return words, None
        word = bytearray()
        while index < len(data) and data[index] not in WHITESPACE:
            if len(word) >= cap:
                return words, "OUT_OF_RANGE"
            word.append(data[index])
            index += 1
        words.append(bytes(word))


def echo_stdout(words: list[bytes]) -> bytes:
    out = b"".join(word + b"\n" + f"{len(word)}\n".encode() for word in words)
    return out + f"{len(words)}\n{sum(len(word) for word in words)}\n".encode()


def pad_to(prefix: bytes, position: int) -> bytes:
    """``prefix`` followed by spaces up to ``position`` bytes."""
    assert len(prefix) <= position
    return prefix + b" " * (position - len(prefix))


class FastGateEncodingTests(unittest.TestCase):
    def test_gate_and_fast_loop_encodings_are_emitted_once(self):
        image = compile_source(word_echo_program(16))
        text = bytes(image.text)
        self.assertIn(INPUT_WORD_TABLE, image.data)
        self.assertEqual(text.count(GATE), 1)
        gate = text.index(GATE)
        # JBE rel8 operand, then the 8-instruction fast content loop.
        self.assertEqual(text[gate + len(GATE) - 1], 0x76)
        fast = gate + len(GATE) + 1
        self.assertEqual(text[fast:fast + 3], CMP_CAP)
        # JAE out_of_range is a rel32 branch (the fault is far away).
        self.assertEqual(text[fast + 3:fast + 5], bytes.fromhex("0f 83"))
        body = fast + 9
        expected = (STORE_BYTE + INC_R8 + LOAD_BYTE + INC_RSI + CLASSIFY
                    + bytes.fromhex("75"))
        self.assertEqual(text[body:body + len(expected)], expected)
        # JNE rel8 back to the fast loop head (CMP R8, RCX), then JMP finish.
        after_body = body + len(expected)
        self.assertEqual(text[after_body], 0xe3)
        self.assertEqual(text[after_body + 1], 0xeb)
        slow = text.find(CMP_CAP, gate + len(GATE))
        self.assertNotEqual(slow, -1)
        # The slow loop keeps the per-byte refill check right after INC R8.
        self.assertIn(STORE_BYTE + INC_R8 + CMP_CURSOR + bytes.fromhex("73"),
                      text[slow:])
        # Fast and slow heads: exactly two cap-check loops, two cursor checks
        # (skip loop + slow loop).
        self.assertEqual(text.count(CMP_CAP), 2)
        self.assertEqual(text.count(CMP_CURSOR), 2)

    def test_fast_loop_has_no_per_byte_cursor_check(self):
        text = bytes(compile_source(word_echo_program(16)).text)
        gate = text.index(GATE)
        fast = gate + len(GATE) + 1
        slow = text.find(CMP_CAP, fast + 3)
        fast_loop = text[fast:slow]
        self.assertNotIn(CMP_CURSOR, fast_loop)
        self.assertEqual(fast_loop.count(STORE_BYTE), 1)
        self.assertEqual(fast_loop.count(LOAD_BYTE), 1)

    def test_benchmark_wordcount_uses_the_fast_gate(self):
        source = (ROOT / "benchmarks" / "linux" / "wordcount.html").read_text(
            encoding="utf-8")
        text = bytes(compile_source(source).text)
        self.assertEqual(text.count(GATE), 1)
        self.assertEqual(text.count(CMP_CAP), 2)
        self.assertEqual(text.count(CMP_CURSOR), 2)

    def test_ring3_and_kernel_never_emit_the_fast_gate(self):
        target_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" value="a"/><return value="x + b"/></function>'
            '<onboot><print value="mix(3, 5)"/><halt/></onboot></kernel>')
        expected_user = compile_user_source(target_source).image
        expected_kernel = compile_kernel_source(target_source).obj
        original = _Assembler.alu_rr

        def refuse(self, opcode, dst, src):
            if opcode == _ALU["sub"] and dst == R9 and src == RCX:
                raise AssertionError(
                    "N2.80 read_word fast gate ran on a non-Linux target")
            return original(self, opcode, dst, src)

        with mock.patch.object(_Assembler, "alu_rr", refuse):
            user = compile_user_source(target_source)
            kernel = compile_kernel_source(target_source)
        self.assertEqual(user.image, expected_user)
        self.assertEqual(kernel.obj, expected_kernel)
        self.assertNotIn(GATE, bytes(user.code))
        self.assertNotIn(GATE, bytes(kernel.text))
        # Control: the same gate is emitted for a Linux word reader.
        calls = []

        def spy(self, opcode, dst, src):
            if opcode == _ALU["sub"] and dst == R9 and src == RCX:
                calls.append(1)
            return original(self, opcode, dst, src)

        with mock.patch.object(_Assembler, "alu_rr", spy):
            compile_source(word_echo_program(16))
        self.assertEqual(len(calls), 1)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class FastGateExecutionTests(unittest.TestCase):
    def compile_pair(self, source: str) -> tuple[Path, Path | None]:
        directory = self.enterContext(
            tempfile.TemporaryDirectory(prefix="htmlk-n280-word-"))
        work = Path(directory)
        binary = work / "native"
        compile_source(source).write(binary)
        oracle_path = None
        if GCC:
            c_path = work / "oracle.c"
            c_path.write_text(compile_html(source, target="linux"),
                              encoding="utf-8")
            oracle_path = work / "oracle"
            built = subprocess.run(
                ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(c_path), "-o", str(oracle_path)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(built.returncode, 0, built.stderr)
        return binary, oracle_path

    def check_case(self, binary: Path, oracle: Path | None, data: bytes, *,
                   outcome=..., use_file: bool = True,
                   timeout: int = 60) -> subprocess.CompletedProcess:
        """Run native (and the C oracle when gcc exists) on ``data``.

        A regular file as stdin makes 64 KiB refills deterministic: read(2)
        returns min(65536, remaining) instead of pipe-dependent short reads.
        """
        in_directory = self.enterContext(
            tempfile.TemporaryDirectory(prefix="htmlk-n280-in-"))
        source_path = Path(in_directory) / "stdin.bin"
        source_path.write_bytes(data)

        def run_program(program: Path) -> subprocess.CompletedProcess:
            if use_file:
                with open(source_path, "rb") as handle:
                    return subprocess.run([str(program)], stdin=handle,
                                          capture_output=True, timeout=timeout,
                                          check=False)
            return subprocess.run([str(program)], input=data,
                                  capture_output=True, timeout=timeout,
                                  check=False)

        native = run_program(binary)
        if outcome is not ...:
            self.assertEqual(
                (native.returncode, native.stdout, native.stderr), outcome)
        if oracle is not None:
            want = run_program(oracle)
            self.assertEqual(
                (native.returncode, native.stdout, native.stderr),
                (want.returncode, want.stdout, want.stderr))
        return native

    def test_avail_equal_cap_boundary_stays_on_the_slow_path(self):
        cap = 8
        binary, oracle = self.compile_pair(word_echo_program(cap))
        # p = R - 1 - cap: after the first content byte there are exactly cap
        # bytes left in the 64 KiB chunk, so the gate (avail > cap) is false.
        p = REFILL_BYTES - 1 - cap
        ok = pad_to(b"", p) + b"A" * cap + b" "
        self.assertEqual(len(ok), REFILL_BYTES)
        words, error = simulate_words(ok, cap)
        self.assertIsNone(error)
        self.assertEqual(words, [b"A" * cap])
        self.check_case(binary, oracle, ok,
                        outcome=(0, echo_stdout(words), b""))
        # One content byte past cap at the last buffer byte faults.
        fault = pad_to(b"first ", p) + b"B" * (cap + 1)
        self.assertEqual(len(fault), REFILL_BYTES)
        self.check_case(binary, oracle, fault,
                        outcome=(67, b"first\n5\n", OUT_OF_RANGE_MARKER))

    def test_avail_equal_cap_plus_one_boundary_takes_the_fast_path(self):
        cap = 8
        binary, oracle = self.compile_pair(word_echo_program(cap))
        # p = R - 2 - cap: avail == cap + 1, the smallest fast-path input.
        p = REFILL_BYTES - 2 - cap
        ok = pad_to(b"", p) + b"A" * cap + b"  "
        self.assertEqual(len(ok), REFILL_BYTES)
        words, error = simulate_words(ok, cap)
        self.assertIsNone(error)
        self.assertEqual(words, [b"A" * cap])
        self.check_case(binary, oracle, ok,
                        outcome=(0, echo_stdout(words), b""))
        # cap + 1 content bytes in the fast loop fault at the cap check.
        fault = pad_to(b"first ", p) + b"B" * (cap + 1) + b" "
        self.assertEqual(len(fault), REFILL_BYTES)
        self.check_case(binary, oracle, fault,
                        outcome=(67, b"first\n5\n", OUT_OF_RANGE_MARKER))
    def test_content_byte_on_the_last_buffer_byte_then_refill(self):
        cap = 8
        binary, oracle = self.compile_pair(word_echo_program(cap))
        # The only content byte left in chunk 1 is its last byte: avail == 0
        # (gate slow), then the word continues after the refill.
        data = b" " * (REFILL_BYTES - 1) + b"XYZ ab"
        words, error = simulate_words(data, cap)
        self.assertIsNone(error)
        self.assertEqual(words, [b"XYZ", b"ab"])
        self.check_case(binary, oracle, data,
                        outcome=(0, echo_stdout(words), b""))

    def test_whitespace_refill_then_fast_word(self):
        cap = 8
        binary, oracle = self.compile_pair(word_echo_program(cap))
        # All of chunk 1 is whitespace; the skip loop refills at the boundary
        # and the first word starts at chunk 2 (gate re-entered after refill).
        data = b" " * REFILL_BYTES + b"AB CD"
        words, error = simulate_words(data, cap)
        self.assertIsNone(error)
        self.assertEqual(words, [b"AB", b"CD"])
        self.check_case(binary, oracle, data,
                        outcome=(0, echo_stdout(words), b""))
        # A whitespace byte as the very first byte of chunk 2 ends a word that
        # filled chunk 1 exactly to the boundary.
        cap_big = REFILL_BYTES
        binary_big, oracle_big = self.compile_pair(word_echo_program(cap_big))
        data = b"z" * REFILL_BYTES + b" \n"
        words, error = simulate_words(data, cap_big)
        self.assertIsNone(error)
        self.assertEqual(words, [b"z" * REFILL_BYTES])
        self.check_case(binary_big, oracle_big, data,
                        outcome=(0, echo_stdout(words), b""))

    def test_word_spanning_a_refill_boundary(self):
        # A word longer than one chunk, with the largest cap (65536), goes
        # through the slow loop and its refill stub, then the following word
        # starts in chunk 2.
        cap = 65536
        binary, oracle = self.compile_pair(word_echo_program(cap))
        data = b" " * 100 + b"C" * 65500 + b" tail"
        words, error = simulate_words(data, cap)
        self.assertIsNone(error)
        self.assertEqual([len(w) for w in words], [65500, 4])
        self.check_case(binary, oracle, data,
                        outcome=(0, echo_stdout(words), b""))
        # A word crossing the chunk boundary that exceeds a small cap faults.
        cap_small = 100
        binary_small, oracle_small = self.compile_pair(
            word_echo_program(cap_small))
        data = b" " * 65500 + b"D" * 150 + b" tail"
        self.check_case(binary_small, oracle_small, data,
                        outcome=(67, b"", OUT_OF_RANGE_MARKER))

    def test_eof_before_at_and_after_cap(self):
        cap = 8
        binary, oracle = self.compile_pair(word_echo_program(cap))
        cases = [
            b"1234567",                      # EOF one byte before cap
            b"12345678",                     # EOF exactly at cap
            b"123456789",                    # EOF past cap: OUT_OF_RANGE
            b"1234567 x",                    # short word then short tail
            b"12345678 x",                   # cap word then short tail
            b"x 123456789",                  # past cap in the second word
        ]
        for data in cases:
            with self.subTest(length=len(data), head=data[:12]):
                words, error = simulate_words(data, cap)
                # Also check the pipe path (non-file stdin).
                for use_file in (True, False):
                    if error == "OUT_OF_RANGE":
                        completed = b"".join(
                            word + b"\n" + f"{len(word)}\n".encode()
                            for word in words)
                        self.check_case(
                            binary, oracle, data, use_file=use_file,
                            outcome=(67, completed, OUT_OF_RANGE_MARKER))
                    else:
                        self.check_case(
                            binary, oracle, data, use_file=use_file,
                            outcome=(0, echo_stdout(words), b""))

    def test_eof_at_the_cap_around_a_chunk_boundary(self):
        cap = REFILL_BYTES
        binary, oracle = self.compile_pair(word_echo_program(cap))
        cases = [
            b"a" * (cap - 1),                # EOF one byte before cap
            b"a" * cap,                      # EOF exactly at cap
            b"a" * (cap + 1),                # EOF past cap: OUT_OF_RANGE
            b"a" * cap + b" bcd",           # chunk word then second word
            b"x " + b"a" * (cap + 1),        # over-cap word after a short one
        ]
        for data in cases:
            with self.subTest(length=len(data)):
                words, error = simulate_words(data, cap)
                for use_file in (True, False):
                    if error == "OUT_OF_RANGE":
                        completed = b"".join(
                            word + b"\n" + f"{len(word)}\n".encode()
                            for word in words)
                        self.check_case(
                            binary, oracle, data, use_file=use_file,
                            outcome=(67, completed, OUT_OF_RANGE_MARKER))
                    else:
                        self.check_case(
                            binary, oracle, data, use_file=use_file,
                            outcome=(0, echo_stdout(words), b""))

    def test_empty_and_whitespace_only_stdin(self):
        cap = 8
        binary, oracle = self.compile_pair(word_echo_program(cap))
        for data in (b"", b" ", b" \t\n\r\x0b\x0c  \n",
                     b" " * REFILL_BYTES,
                     b" \t\n" * (REFILL_BYTES // 3)):
            with self.subTest(length=len(data)):
                self.check_case(binary, oracle, data,
                                outcome=(0, b"0\n0\n", b""))
        # Without eof= the same inputs fault EOF while skipping.
        strict = native_program(
            '<let name="b" type="bytes" length="16"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="b" count="n" mode="word"/>'
            '<print value="n"/>')
        binary, oracle = self.compile_pair(strict)
        for data in (b"", b" \t\n", b" " * REFILL_BYTES):
            with self.subTest(strict_length=len(data)):
                self.check_case(binary, oracle, data,
                                outcome=(67, b"", EOF_MARKER))
        self.check_case(binary, oracle, b"  hello  ",
                        outcome=(0, b"5\n", b""))

    def test_long_words_beyond_cap_on_fast_and_slow_paths(self):
        cap = 8
        binary, oracle = self.compile_pair(word_echo_program(cap))
        # Fast path at the start of the buffer.
        self.check_case(binary, oracle, b"123456789 next",
                        outcome=(67, b"", OUT_OF_RANGE_MARKER))
        self.check_case(binary, oracle, b"first 123456789 next",
                        outcome=(67, b"first\n5\n", OUT_OF_RANGE_MARKER))
        # Repeated fast words around a boundary word that fits.
        data = b"one two three four five six seven eight nine ten"
        words, error = simulate_words(data, cap)
        self.assertIsNone(error)
        self.check_case(binary, oracle, data,
                        outcome=(0, echo_stdout(words), b""))

    def test_many_words_across_three_refills(self):
        cap = 16
        binary, oracle = self.compile_pair(word_echo_program(cap))
        payload = b" ".join(
            bytes([0x61 + (i % 26)]) * (1 + (i % 15)) for i in range(16000))
        self.assertGreater(len(payload), 2 * REFILL_BYTES)
        words, error = simulate_words(payload, cap)
        self.assertIsNone(error)
        self.assertEqual(len(words), 16000)
        self.check_case(binary, oracle, payload,
                        outcome=(0, echo_stdout(words), b""))

    def test_cap_near_the_refill_size_selects_fast_or_slow(self):
        # The parser caps bytes length at 65536, so cap can never exceed the
        # read buffer. cap = 65535 with a word at chunk start has avail ==
        # 65535 == cap (slow); cap = 65534 has avail == cap + 1 (fast).
        cap = 65535
        binary, oracle = self.compile_pair(word_echo_program(cap))
        data = b"Q" * 65535 + b" tail"
        words, error = simulate_words(data, cap)
        self.assertIsNone(error)
        self.assertEqual([len(w) for w in words], [65535, 4])
        self.check_case(binary, oracle, data,
                        outcome=(0, echo_stdout(words), b""))
        cap = 65534
        binary, oracle = self.compile_pair(word_echo_program(cap))
        data = b"Q" * 65534 + b" tail"
        words, error = simulate_words(data, cap)
        self.assertIsNone(error)
        self.assertEqual([len(w) for w in words], [65534, 4])
        self.check_case(binary, oracle, data,
                        outcome=(0, echo_stdout(words), b""))
        # cap = 65536: a chunk-sized word fills the buffer exactly and the
        # refill sees a whitespace byte as chunk 2's first byte.
        cap = 65536
        binary, oracle = self.compile_pair(word_echo_program(cap))
        data = b"Q" * 65536 + b" R"
        words, error = simulate_words(data, cap)
        self.assertIsNone(error)
        self.assertEqual([len(w) for w in words], [65536, 1])
        self.check_case(binary, oracle, data,
                        outcome=(0, echo_stdout(words), b""))

    def test_cursor_hands_off_between_word_and_line_reads(self):
        source = native_program(
            '<let name="b" type="bytes" length="16"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="b" count="n" mode="word"/>'
            '<print value="b" length="n"/>'
            '<read into="b" count="n" mode="line"/>'
            '<print value="b" length="n"/>'
            '<read into="b" count="n" mode="word"/>'
            '<print value="b" length="n"/>')
        binary, oracle = self.compile_pair(source)
        self.check_case(binary, oracle, b"  hello world\nsecond word\n",
                        outcome=(0, b"hello\nworld\nsecond\n", b""))
        # The word→line hand-off right at a chunk boundary: the word fills
        # chunk 1 up to its last byte and its terminator is consumed there,
        # so the line read starts exactly at the refill.
        data = pad_to(b"", REFILL_BYTES - 6) + b"hello " + b"second line\nthird word\n"
        self.assertEqual(len(data[:REFILL_BYTES]), REFILL_BYTES)
        self.check_case(binary, oracle, data,
                        outcome=(0, b"hello\nsecond line\nthird\n", b""))

    def test_benchmark_wordcount_matches_the_oracle(self):
        source = (ROOT / "benchmarks" / "linux" / "wordcount.html").read_text(
            encoding="utf-8")
        directory = self.enterContext(
            tempfile.TemporaryDirectory(prefix="htmlk-n280-bench-"))
        binary = Path(directory) / "wordcount"
        compile_source(source).write(binary)
        data = wordcount_text(22 * 1024 * 1024)
        expected = benchmark_oracle("wordcount", data)
        path = Path(directory) / "input.bin"
        path.write_bytes(data)
        with open(path, "rb") as handle:
            done = subprocess.run([str(binary)], stdin=handle,
                                  capture_output=True, timeout=60,
                                  check=False)
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertEqual(done.stdout, expected)

    def test_cli_run_native_boundary_probe(self):
        directory = self.enterContext(
            tempfile.TemporaryDirectory(prefix="htmlk-n280-cli-"))
        source_path = Path(directory) / "word.html"
        source_path.write_text(word_echo_program(8), encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "htmlk.py"), "run",
             "--native", "--json", str(source_path)],
            input=b"12345678 next", capture_output=True, cwd=ROOT,
            timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        import json
        report = json.loads(done.stdout.decode("utf-8"))
        self.assertTrue(report["ok"])
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["stdout"], "12345678\n8\nnext\n4\n2\n12\n")
        fault = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "htmlk.py"), "run",
             "--native", "--json", str(source_path)],
            input=b"123456789 next", capture_output=True, cwd=ROOT,
            timeout=60, check=False)
        report = json.loads(fault.stdout.decode("utf-8"))
        self.assertFalse(report["ok"])
        self.assertEqual(report["exit_code"], 67)
        self.assertEqual(report["stderr"], OUT_OF_RANGE_MARKER.decode())


if __name__ == "__main__":
    unittest.main()
