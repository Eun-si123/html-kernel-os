"""N2.82: read_line fast-path scanner for the Linux <read mode="line"> helper.

The N2.70 read_line still called stdin_getc and a store stub for every byte
(~25 instructions and two calls/byte). N2.82 keeps the stdin cursor (RSI), its
end (RDX), the destination buffer (RDI), cap (RCX) and a 256-entry classifier
table (R11) in registers for the whole call, like the N2.71/N2.80 word scanner,
and adds a gate before the first byte of a line: when the buffered bytes after
the current byte strictly exceed the capacity left (RDX - RSI > cap - n),
neither a content byte nor a CR lookahead the cap check accepts can reach the
buffer end, so the fast loop drops the per-byte buffer check (8 instructions
per content byte). Buffer boundaries, refills and tight caps stay on the slow
register loop, which calls stdin_getc only at a 64 KiB boundary.

These tests pin the gate and fast-loop encodings, the slow register loop, the
Ring3/kernel boundary (no scanner outside the Linux path), exact inputs where
the gate switches between fast and slow (avail == cap + 1 and cap + 2 at a
64 KiB chunk edge), CRLF split across a refill, CR at a chunk's last byte or at
EOF, cap-1/cap/cap+1 around CR and LF, high bytes, empty stdin, lines spanning
refills at the largest caps, word<->line cursor hand-off, and C <-> --native
parity for every probe.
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
    INPUT_LINE_TABLE, INPUT_WORD_TABLE, R8, R10, _ALU, _Assembler,
    compile_kernel_source, compile_source, compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
EOF_MARKER = b"HTMLK_INPUT_ERROR: EOF\n"
RANGE_MARKER = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
REFILL_BYTES = 65536

# N2.82 entry gate: MOV R9,RDX / SUB R9,RSI / SUB R9,1 / JB slow_fetch
# (CF when the buffer is empty), then MOV R10,RCX / SUB R10,R8 /
# SUB R9,R10 / JBE slow_fetch (slow when A - 1 <= cap - n).
GATE_ENTRY = bytes.fromhex("49 89 d1 49 29 f1 49 83 e9 01 72")
GATE_TAIL = bytes.fromhex("49 89 ca 4d 29 c2 4d 29 d1 76")
# Refill gate (after the current byte is already fetched): no SUB R9,1.
GATE_REFILL = bytes.fromhex("49 89 d1 49 29 f1 49 89 ca 4d 29 c2 4d 29 d1 76")
CMP_CAP = bytes.fromhex("49 39 c8")            # CMP R8, RCX
STORE_AL = bytes.fromhex("42 88 04 07")        # MOV [rdi+r8], al
STORE_R9 = bytes.fromhex("46 88 0c 07")        # MOV [rdi+r8], r9b (CR)
LOAD_BYTE = bytes.fromhex("0f b6 06")          # MOVZX EAX, byte [rsi]
INC_RSI = bytes.fromhex("48 ff c6")            # INC RSI
INC_R8 = bytes.fromhex("49 ff c0")             # INC R8
CLASSIFY = bytes.fromhex("41 80 3c 03 00")     # CMP byte [r11+rax], 0
CLASSIFY_LF = bytes.fromhex("41 80 3c 03 02")  # CMP byte [r11+rax], 2 (LF)
CMP_CURSOR = bytes.fromhex("48 39 d6")         # CMP RSI, RDX
MOV_R9_13 = bytes.fromhex("6a 0d 41 59")       # PUSH 13 / POP R9


def native_program(body: str) -> str:
    return f"<program><main>{body}</main></program>"


def line_loop_program(cap: int) -> str:
    """Read every line until EOF, printing count + raw + '|' per line."""
    return native_program(
        f'<let name="b" type="bytes" length="{cap}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>'
        '<while test="done == false">'
        '<read into="b" count="n" mode="line" eof="done"/>'
        '<if test="done == false">'
        '<print value="n"/><print value="b" length="n" newline="false"/>'
        '<print>|</print>'
        '</if></while><print>END</print><halt/>')


def line_count_program(cap: int) -> str:
    """Read every line until EOF, printing the line count and total bytes."""
    return native_program(
        f'<let name="b" type="bytes" length="{cap}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>'
        '<let name="lines" type="u64" value="0"/>'
        '<let name="total" type="u64" value="0"/>'
        '<while test="done == false">'
        '<read into="b" count="n" mode="line" eof="done"/>'
        '<if test="done == false">'
        '<set name="lines" value="lines + 1"/>'
        '<set name="total" value="total + n"/>'
        '</if></while><print value="lines"/><print value="total"/>'
        '<print>END</print><halt/>')


def line_single_program(cap: int, *, with_eof: bool = True) -> str:
    eof = ' eof="done"' if with_eof else ""
    return native_program(
        f'<let name="b" type="bytes" length="{cap}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>'
        f'<read into="b" count="n" mode="line"{eof}/>'
        '<if test="done"><print>1</print><else><print>0</print></else></if>'
        '<print value="n"/>'
        '<print value="b" length="n" newline="false"/><halt/>')


def pad_to(prefix: bytes, position: int) -> bytes:
    """``prefix`` followed by spaces up to ``position`` bytes (word padding)."""
    assert len(prefix) <= position
    return prefix + b" " * (position - len(prefix))


def pad_lines(prefix: bytes, position: int) -> bytes:
    """``prefix`` followed by empty lines up to ``position`` bytes."""
    assert len(prefix) <= position
    return prefix + b"\n" * (position - len(prefix))


# --- independent Python model of the read_line state machine ---------------

def model_one_line(data: bytes, i: int, cap: int):
    """One read_line call (allow_eof=1) -> (kind, n, buf, i)."""
    n = 0
    buf = bytearray()
    pending = None
    length = len(data)
    while True:
        if pending is not None:
            b = pending
            pending = None
        elif i < length:
            b = data[i]
            i += 1
        else:
            b = -1
        if b == -1:
            if n == 0:
                return "done", 0, b"", i
            return "line", n, bytes(buf), i
        if b == 10:
            return "line", n, bytes(buf), i
        if b == 13:
            if i < length:
                c2 = data[i]
                i += 1
            else:
                c2 = -1
            if c2 == 10:
                return "line", n, bytes(buf), i
            if n >= cap:
                return "range", n, bytes(buf), i
            buf.append(13)
            n += 1
            if c2 == -1:
                return "line", n, bytes(buf), i
            pending = c2
            continue
        if n >= cap:
            return "range", n, bytes(buf), i
        buf.append(b)
        n += 1


def simulate_lines(data: bytes, cap: int):
    """loop program: (exit, stdout, stderr)."""
    out = bytearray()
    i = 0
    while True:
        kind, n, buf, i = model_one_line(data, i, cap)
        if kind == "done":
            return 0, bytes(out) + b"END\n", b""
        if kind == "range":
            return 67, bytes(out), RANGE_MARKER
        out += str(n).encode() + b"\n" + buf + b"|\n"


def simulate_count(data: bytes, cap: int):
    """count program: (exit, stdout, stderr)."""
    lines = total = 0
    i = 0
    while True:
        kind, n, _buf, i = model_one_line(data, i, cap)
        if kind == "done":
            return 0, f"{lines}\n{total}\nEND\n".encode(), b""
        if kind == "range":
            return 67, b"", RANGE_MARKER
        lines += 1
        total += n


def simulate_single(data: bytes, cap: int, with_eof: bool = True):
    kind, n, buf, _ = model_one_line(data, 0, cap)
    if kind == "range":
        return 67, b"", RANGE_MARKER
    if kind == "done":
        if not with_eof:
            return 67, b"", EOF_MARKER
        return 0, b"1\n0\n", b""
    return 0, b"0\n" + str(n).encode() + b"\n" + buf, b""


def rel8_jcc_then(head: bytes, tail: bytes):
    """Regex: ``head``, a rel8 Jcc opcode 0x70..0x7f, its displacement, ``tail``."""
    return re.compile(re.escape(head) + rb"[\x70-\x7f]." + re.escape(tail),
                      re.DOTALL)


class LineScannerEncodingTests(unittest.TestCase):
    def test_classifier_table_and_gates_are_emitted_once(self):
        image = compile_source(line_single_program(8))
        text = bytes(image.text)
        self.assertEqual(len(INPUT_LINE_TABLE), 256)
        self.assertEqual(INPUT_LINE_TABLE[0x0A], 2)
        self.assertEqual(INPUT_LINE_TABLE[0x0D], 1)
        self.assertEqual(sum(1 for v in INPUT_LINE_TABLE if v == 0), 254)
        self.assertIn(INPUT_LINE_TABLE, image.data)
        self.assertEqual(text.count(GATE_ENTRY), 1)
        self.assertEqual(text.count(GATE_REFILL), 1)
        gate = text.index(GATE_ENTRY)
        # Entry gate tail follows the JB rel8 operand and displacement.
        self.assertEqual(text[gate + len(GATE_ENTRY) + 1:
                              gate + len(GATE_ENTRY) + 1 + len(GATE_TAIL)], GATE_TAIL)
        after_gate = gate + len(GATE_ENTRY) + 2 + len(GATE_TAIL)
        # First byte fetch then fast_classify (CMP byte [r11+rax], 0 / JNE).
        self.assertEqual(text[after_gate:after_gate + len(LOAD_BYTE)], LOAD_BYTE)
        self.assertEqual(text[after_gate + 3:after_gate + 6], INC_RSI)
        classify = after_gate + 6
        self.assertEqual(text[classify:classify + 5], CLASSIFY)
        self.assertEqual(text[classify + 5], 0x75)                 # JNE rel8
        fast = classify + 7                                        # fast_loop
        self.assertEqual(text[fast:fast + 3], CMP_CAP)
        self.assertEqual(text[fast + 3:fast + 5], bytes.fromhex("0f 83"))
        body = fast + 9
        expected = STORE_AL + INC_R8 + LOAD_BYTE + INC_RSI + CLASSIFY + b"\x74"
        self.assertEqual(text[body:body + len(expected)], expected)
        # JNE/JE byte tail: the loop head is a rel8 branch back to CMP R8, RCX.
        self.assertEqual(text[body + len(expected) - 1], 0x74)
        after_loop = body + len(expected) + 1  # +1 JE rel8 displacement
        self.assertEqual(text[after_loop:after_loop + 5], CLASSIFY_LF)
        self.assertEqual(text[after_loop + 5:after_loop + 7], bytes.fromhex("0f 84"))
        fast_cr = after_loop + 11
        cr_pattern = re.compile(
            re.escape(LOAD_BYTE + INC_RSI + CLASSIFY_LF + bytes.fromhex("0f 84"))
            + rb".{4}" + re.escape(CMP_CAP + bytes.fromhex("0f 83")) + rb".{4}"
            + re.escape(MOV_R9_13 + STORE_R9 + INC_R8 + b"\xeb"), re.DOTALL)
        self.assertIsNotNone(cr_pattern.match(text, fast_cr))

    def test_fast_loop_has_no_per_byte_cursor_check(self):
        text = bytes(compile_source(line_single_program(8)).text)
        gate = text.index(GATE_ENTRY)
        slow = text.find(CMP_CURSOR, gate)
        self.assertNotEqual(slow, -1)
        fast_segment = text[gate:slow]
        self.assertNotIn(CMP_CURSOR, fast_segment)
        self.assertEqual(fast_segment.count(STORE_AL), 1)
        # First fetch into fast_classify, the loop tail and the CR lookahead.
        self.assertEqual(fast_segment.count(LOAD_BYTE), 3)
        # Five capacity checks: fast loop, fast CR, slow content, slow CR,
        # slow CR-at-EOF. Two are rel32 (fast), three rel8 (slow).
        self.assertEqual(text.count(CMP_CAP), 5)
        self.assertEqual(text.count(CMP_CAP + bytes.fromhex("0f 83")), 2)
        self.assertEqual(text.count(CMP_CAP + bytes.fromhex("73")), 3)
        # Two buffer-end checks: the slow fetch and the slow CR lookahead.
        self.assertEqual(text.count(CMP_CURSOR), 2)
        self.assertEqual(text.count(CMP_CURSOR + bytes.fromhex("73")), 2)

    def test_slow_loop_keeps_refill_checks_and_cr_store(self):
        text = bytes(compile_source(line_single_program(8)).text)
        # Slow content: CMP R8,RCX / JAE rel8 / store AL / INC R8 / JMP slow_fetch.
        self.assertIsNotNone(
            rel8_jcc_then(CMP_CAP, STORE_AL + INC_R8 + b"\xe9").search(text))
        # Slow CR lookahead: CMP RSI,RDX / JAE rel8 / fetch / INC / JMP.
        self.assertIsNotNone(
            rel8_jcc_then(CMP_CURSOR, LOAD_BYTE + INC_RSI + b"\xeb").search(text))
        # Slow content store is followed by a jump, never the fast loop tail.
        self.assertIn(CLASSIFY_LF + b"\x0f\x84", text)
        # CR stores at cap check (fast CR, slow CR, slow CR at EOF): three
        # PUSH 13 / POP R9 + store r9b sites; two of them in the slow loop.
        self.assertEqual(text.count(STORE_R9), 3)
        self.assertEqual(text.count(MOV_R9_13), 3)
        slow_cr_stores = rel8_jcc_then(
            CMP_CAP, MOV_R9_13 + STORE_R9 + INC_R8).findall(text)
        self.assertEqual(len(slow_cr_stores), 2)
        # A read_word program does not emit the line table or gates.
        word_image = compile_source(native_program(
            '<let name="b" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="b" count="n" mode="word"/><print value="n"/><halt/>'))
        self.assertIn(INPUT_WORD_TABLE, word_image.data)
        self.assertNotIn(INPUT_LINE_TABLE, word_image.data)
        word_text = bytes(word_image.text)
        self.assertEqual(word_text.count(GATE_ENTRY), 0)
        self.assertEqual(word_text.count(STORE_R9), 0)

    def test_ring3_and_kernel_never_emit_the_line_scanner(self):
        target_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" value="a"/><return value="x + b"/></function>'
            '<onboot><print value="mix(3, 5)"/><halt/></onboot></kernel>')
        expected_user = compile_user_source(target_source).image
        expected_kernel = compile_kernel_source(target_source).obj
        original = _Assembler.alu_rr

        def refuse(self, opcode, dst, src):
            if opcode == _ALU["sub"] and dst == R10 and src == R8:
                raise AssertionError(
                    "N2.82 read_line gate ran on a non-Linux target")
            return original(self, opcode, dst, src)

        with mock.patch.object(_Assembler, "alu_rr", refuse):
            user = compile_user_source(target_source)
            kernel = compile_kernel_source(target_source)
        self.assertEqual(user.image, expected_user)
        self.assertEqual(kernel.obj, expected_kernel)
        self.assertNotIn(GATE_ENTRY, bytes(user.code))
        self.assertNotIn(GATE_ENTRY, bytes(kernel.text))
        # Control: the two Linux gates emit SUB R10,R8 exactly twice.
        calls = []

        def spy(self, opcode, dst, src):
            if opcode == _ALU["sub"] and dst == R10 and src == R8:
                calls.append(1)
            return original(self, opcode, dst, src)

        with mock.patch.object(_Assembler, "alu_rr", spy):
            compile_source(line_single_program(8))
        self.assertEqual(len(calls), 2)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class LineScannerExecutionTests(unittest.TestCase):
    def compile_pair(self, source: str) -> tuple[Path, Path | None]:
        directory = self.enterContext(
            tempfile.TemporaryDirectory(prefix="htmlk-n282-line-"))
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
            tempfile.TemporaryDirectory(prefix="htmlk-n282-in-"))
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

    def test_avail_equal_cap_plus_one_stays_on_the_slow_path(self):
        cap = 8
        binary, oracle = self.compile_pair(line_count_program(cap))
        # p = R - cap - 1: the line starts with exactly cap + 1 buffered bytes,
        # so the entry gate (A >= cap + 2) is false and the line is read by the
        # slow register loop.
        p = REFILL_BYTES - cap - 1
        ok = pad_lines(b"", p) + b"A" * cap + b"\n" + b"next\n"
        self.assertEqual(simulate_count(ok, cap),
                         (0, f"{p + 2}\n{cap + 4}\nEND\n".encode(), b""))
        self.check_case(binary, oracle, ok, outcome=simulate_count(ok, cap))
        # cap + 1 content bytes at that position faults in the slow loop.
        fault = pad_lines(b"", p) + b"B" * (cap + 1) + b"\n"
        self.assertEqual(simulate_count(fault, cap), (67, b"", RANGE_MARKER))
        self.check_case(binary, oracle, fault, outcome=simulate_count(fault, cap))

    def test_avail_equal_cap_plus_two_takes_the_fast_path(self):
        cap = 8
        binary, oracle = self.compile_pair(line_count_program(cap))
        # p = R - cap - 2: the line starts with exactly cap + 2 buffered bytes,
        # the smallest input the entry gate accepts.
        p = REFILL_BYTES - cap - 2
        for tail, expect_rc in ((b"\n", 0), (b"\r\n", 0), (b"", 0),
                                (b"\r", 67), (b"Z\n", 67), (b"\rZ\n", 67)):
            data = pad_lines(b"", p) + b"A" * cap + tail
            expected = simulate_count(data, cap)
            self.assertEqual(expected[0], expect_rc, tail)
            with self.subTest(tail=tail):
                self.check_case(binary, oracle, data, outcome=expected)
        # A fast-path line of cap + 1 content bytes faults at the cap check.
        fault = pad_lines(b"", p) + b"B" * (cap + 1) + b"\n"
        self.assertEqual(simulate_count(fault, cap), (67, b"", RANGE_MARKER))
        self.check_case(binary, oracle, fault, outcome=simulate_count(fault, cap))

    def test_crlf_split_across_a_refill_boundary(self):
        cap = 8
        binary, oracle = self.compile_pair(line_count_program(cap))
        # CR is the last byte of chunk 1 and LF the first byte of chunk 2: the
        # CR lookahead must refill (slow_cr_refill) and strip the CRLF.
        data = pad_lines(b"", REFILL_BYTES - 1) + b"\r\nabc\r\n"
        self.assertEqual(simulate_count(data, cap),
                         (0, f"{REFILL_BYTES + 1}\n3\nEND\n".encode(), b""))
        self.check_case(binary, oracle, data, outcome=simulate_count(data, cap))
        # CR at the chunk's last byte followed by content in chunk 2: the CR
        # is stored and the content joins the same line (2 bytes).
        data = pad_lines(b"", REFILL_BYTES - 1) + b"\rX\n"
        self.assertEqual(simulate_count(data, cap),
                         (0, f"{REFILL_BYTES}\n2\nEND\n".encode(), b""))
        self.check_case(binary, oracle, data, outcome=simulate_count(data, cap))
        # CR at the chunk's last byte, then EOF: a one-byte CR line.
        data = pad_lines(b"", REFILL_BYTES - 1) + b"\r"
        self.assertEqual(simulate_count(data, cap),
                         (0, f"{REFILL_BYTES}\n1\nEND\n".encode(), b""))
        self.check_case(binary, oracle, data, outcome=simulate_count(data, cap))
        # CR CR LF split across the edge: a one-byte CR line, then an empty line
        # if a LF follows, or a 2-byte \r\r line.
        data = pad_lines(b"", REFILL_BYTES - 1) + b"\r\r\n"
        self.check_case(binary, oracle, data, outcome=simulate_count(data, cap))
        data = pad_lines(b"", REFILL_BYTES - 1) + b"\r\r"
        self.assertEqual(simulate_count(data, cap),
                         (0, f"{REFILL_BYTES}\n2\nEND\n".encode(), b""))
        self.check_case(binary, oracle, data, outcome=simulate_count(data, cap))

    def test_cr_at_the_last_buffer_byte_then_over_cap_faults(self):
        cap = 8
        binary, oracle = self.compile_pair(line_count_program(cap))
        # A cap-byte line fills chunk 1 and its CR is the last buffer byte:
        # the lookahead refills. At n == cap a CR followed by LF is stripped
        # (no cap check), but a CR followed by anything else faults.
        p = REFILL_BYTES - cap - 1
        data = pad_lines(b"", p) + b"Q" * cap + b"\r\n"
        self.assertEqual(simulate_count(data, cap),
                         (0, f"{p + 1}\n{cap}\nEND\n".encode(), b""))
        self.check_case(binary, oracle, data, outcome=simulate_count(data, cap))
        fault = pad_lines(b"", p) + b"Q" * cap + b"\rx\n"
        self.assertEqual(simulate_count(fault, cap), (67, b"", RANGE_MARKER))
        self.check_case(binary, oracle, fault, outcome=simulate_count(fault, cap))
        fault_eof = pad_lines(b"", p) + b"Q" * cap + b"\r"
        self.assertEqual(simulate_count(fault_eof, cap), (67, b"", RANGE_MARKER))
        self.check_case(binary, oracle, fault_eof,
                        outcome=simulate_count(fault_eof, cap))
        # The same complete line one byte earlier (CR inside chunk 1, LF is
        # the last byte) stays on the fast or slow path without faulting.
        p = REFILL_BYTES - cap - 2
        data = pad_lines(b"", p) + b"Q" * cap + b"\r\n"
        self.assertEqual(len(data), REFILL_BYTES)
        self.check_case(binary, oracle, data, outcome=simulate_count(data, cap))

    def test_cap_boundary_around_cr_and_lf_on_the_fast_path(self):
        cap = 8
        binary, oracle = self.compile_pair(line_loop_program(cap))
        # A short first line leaves the rest of the line in the fast region
        # (buffered bytes >= cap + 2) while the line itself sits at the cap.
        cases = [
            b"a\n" + b"C" * cap + b"\n",
            b"a\n" + b"C" * cap + b"\r\n",
            b"a\n" + b"C" * cap,
            b"a\n" + b"C" * (cap - 1) + b"\n",
            b"a\n" + b"C" * cap + b"\r",          # CR at n == cap, EOF: fault
            b"a\n" + b"C" * cap + b"\rZ\n",       # CR at n == cap, non-LF: fault
            b"a\n" + b"C" * (cap - 1) + b"\r\r\n",  # lone CR then CRLF
            b"a\n" + b"C" * (cap - 1) + b"\rZ\n",
            b"a\n" + b"\r\r\n",
            b"a\n" + b"\r\n",
            b"a\n" + b"\n",
        ]
        for data in cases:
            with self.subTest(head=data[:14]):
                expected = simulate_lines(data, cap)
                for use_file in (True, False):
                    self.check_case(binary, oracle, data, use_file=use_file,
                                    outcome=expected)

    def test_empty_and_terminator_only_stdin(self):
        cap = 8
        binary, oracle = self.compile_pair(line_loop_program(cap))
        for data in (b"", b"\n", b"\r\n", b"\r", b"\r\r\n", b"\r\r",
                     b"\n\n\n", b"\r\n\r\n", b"\n" * (REFILL_BYTES // 2)):
            with self.subTest(length=len(data)):
                self.check_case(binary, oracle, data,
                                outcome=simulate_lines(data, cap))
        # Single read with eof=: empty stdin reports done=1/count=0; without
        # eof= the same empty stdin faults EOF.
        single, single_oracle = self.compile_pair(line_single_program(cap))
        for data in (b"", b"\n", b"\r\n", b"\r", b"abc", b"abc\r", b"a\r\n"):
            with self.subTest(single=data):
                expected = simulate_single(data, cap)
                self.check_case(single, single_oracle, data, outcome=expected)
        strict, strict_oracle = self.compile_pair(
            line_single_program(cap, with_eof=False))
        self.assertEqual(simulate_single(b"", cap, False),
                         (67, b"", EOF_MARKER))
        self.check_case(strict, strict_oracle, b"",
                        outcome=(67, b"", EOF_MARKER))
        self.check_case(strict, strict_oracle, b"abcdefgh\n",
                        outcome=(0, b"0\n8\nabcdefgh", b""))

    def test_high_bytes_0x80_0xff_are_content(self):
        cap = 300
        binary, oracle = self.compile_pair(line_loop_program(cap))
        raw = bytes(range(256))
        for data in (raw + b"\n", raw[::-1] + b"\r\n",
                     b"\xff" * 200 + b"\r" + b"\x80" * 50 + b"\n",
                     b"\xc2\xa9\n" + b"\xed\x95\x9c\xea\xb8\x80\n",
                     bytes(range(0x80, 0x100)) + b"\r" + b"\xfe"):
            with self.subTest(length=len(data)):
                expected = simulate_lines(data, cap)
                self.assertEqual(expected[0], 0)
                self.check_case(binary, oracle, data, outcome=expected)

    def test_lines_spanning_a_refill_boundary_at_the_max_caps(self):
        # cap = 65534: at a chunk start A = 65536 = cap + 2, so the line
        # enters the fast loop and its terminator sits on the last buffer
        # bytes (content ends at byte 65533, CR at 65534, LF at 65535).
        cap = 65534
        binary, oracle = self.compile_pair(line_count_program(cap))
        data = b"Q" * cap + b"\r\n" + b"tail\r\n"
        self.assertEqual(simulate_count(data, cap),
                         (0, f"2\n{cap + 4}\nEND\n".encode(), b""))
        self.check_case(binary, oracle, data, outcome=simulate_count(data, cap))
        # One byte over cap in the fast loop faults at the cap check.
        fault = b"Q" * (cap + 1) + b"\n"
        self.assertEqual(simulate_count(fault, cap), (67, b"", RANGE_MARKER))
        self.check_case(binary, oracle, fault, outcome=simulate_count(fault, cap))
        # cap = 65536: the parser maximum. A = 65536 < cap + 2, so the line
        # stays on the slow path and spans a full buffer plus a refill.
        cap = 65536
        binary, oracle = self.compile_pair(line_count_program(cap))
        data = b"h" * cap + b"\n" + b"next\n"
        self.assertEqual(simulate_count(data, cap),
                         (0, f"2\n{cap + 4}\nEND\n".encode(), b""))
        self.check_case(binary, oracle, data, outcome=simulate_count(data, cap))
        fault = b"h" * (cap + 1) + b"\n"
        self.assertEqual(simulate_count(fault, cap), (67, b"", RANGE_MARKER))
        self.check_case(binary, oracle, fault, outcome=simulate_count(fault, cap))
        # A line that starts in chunk 1 and ends in chunk 2 with cap 4096:
        # 100 bytes in chunk 1 and 100 in chunk 2.
        cap = 4096
        binary, oracle = self.compile_pair(line_count_program(cap))
        data = pad_lines(b"", REFILL_BYTES - 100) + b"z" * 200 + b"\n" + b"b" * 100 + b"\n"
        self.assertEqual(simulate_count(data, cap),
                         (0, f"{REFILL_BYTES - 98}\n300\nEND\n".encode(), b""))
        self.check_case(binary, oracle, data, outcome=simulate_count(data, cap))
        # A line longer than cap across the boundary (4097 bytes) faults.
        fault = pad_lines(b"", REFILL_BYTES - 100) + b"z" * 4097 + b"\n"
        self.assertEqual(simulate_count(fault, cap), (67, b"", RANGE_MARKER))
        self.check_case(binary, oracle, fault, outcome=simulate_count(fault, cap))

    def test_many_lines_across_three_refills(self):
        cap = 16
        binary, oracle = self.compile_pair(line_loop_program(cap))
        lines = [bytes([0x61 + (i % 26)]) * (i % 15) for i in range(18000)]
        payload = b"".join(
            line + (b"\r\n" if i % 7 == 0 else b"\n")
            for i, line in enumerate(lines))
        self.assertGreater(len(payload), 2 * REFILL_BYTES)
        expected = simulate_lines(payload, cap)
        self.assertEqual(expected[0], 0)
        self.check_case(binary, oracle, payload, outcome=expected)

    def test_cursor_hands_off_between_word_and_line_reads(self):
        source = native_program(
            '<let name="b" type="bytes" length="16"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="b" count="n" mode="word"/>'
            '<print value="b" length="n"/>'
            '<read into="b" count="n" mode="line"/>'
            '<print value="b" length="n"/>'
            '<read into="b" count="n" mode="line"/>'
            '<print value="b" length="n"/>'
            '<read into="b" count="n" mode="word"/>'
            '<print value="b" length="n"/>')
        binary, oracle = self.compile_pair(source)
        self.check_case(binary, oracle, b"  hello world\nsecond line\nthird word\n",
                        outcome=(0, b"hello\nworld\nsecond line\nthird\n", b""))
        # The hand-off right at a chunk boundary: the word read skips the
        # space padding, reads "hello" and consumes its trailing space as the
        # last byte of chunk 1, so the line read starts at the refill.
        data = pad_to(b"", REFILL_BYTES - 6) + b"hello " + b"second\r\nthird\nfour\n"
        self.assertEqual(len(data[:REFILL_BYTES]), REFILL_BYTES)
        self.check_case(binary, oracle, data,
                        outcome=(0, b"hello\nsecond\nthird\nfour\n", b""))

    def test_cli_run_native_boundary_probe(self):
        directory = self.enterContext(
            tempfile.TemporaryDirectory(prefix="htmlk-n282-cli-"))
        source_path = Path(directory) / "line.html"
        source_path.write_text(line_single_program(8), encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "htmlk.py"), "run",
             "--native", "--json", str(source_path)],
            input=b"abc\r\n", capture_output=True, cwd=ROOT,
            timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        import json
        report = json.loads(done.stdout.decode("utf-8"))
        self.assertTrue(report["ok"])
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["stdout"], "0\n3\nabc")
        fault = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "htmlk.py"), "run",
             "--native", "--json", str(source_path)],
            input=b"abcdefghij\n", capture_output=True, cwd=ROOT,
            timeout=60, check=False)
        report = json.loads(fault.stdout.decode("utf-8"))
        self.assertFalse(report["ok"])
        self.assertEqual(report["exit_code"], 67)
        self.assertEqual(report["stderr"], RANGE_MARKER.decode())


if __name__ == "__main__":
    unittest.main()
