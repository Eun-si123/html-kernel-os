"""N2.71: the Linux <read mode="word"> scanner keeps the stdin cursor in
registers and classifies bytes with one 256-entry .data table.

read_word used to call stdin_getc once per input byte and classify it with two
compares. The N2.71 scanner keeps the cursor (RSI), its end (RDX), the buffer
(RDI) and the capacity (RCX) for the whole call, indexes INPUT_WORD_TABLE with
the byte in RAX, and calls stdin_getc only when the 64 KiB buffer is empty
(once per refill, plus EOF). The .bss cursor word is written only on the way
into a refill and on return.

These tests pin the encodings, the table predicate, the Ring3/kernel gate, and
the observable contract against a Python model: whitespace skipping, the
terminator being consumed, content bytes beyond capacity (OUT_OF_RANGE), EOF
while skipping (EOF marker or done=true), bytes with high bit set, buffer
refills inside and at the end of a word, and cursor hand-off to a following
<read mode="line">.
"""
from __future__ import annotations

from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import native_x86  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    INPUT_WORD_TABLE, RAX, RBP, RDI, R8, R11, RSP, _Assembler,
    compile_kernel_source, compile_source, compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
WHITESPACE = frozenset({0x20, 0x09, 0x0A, 0x0B, 0x0C, 0x0D})
EOF_MARKER = b"HTMLK_INPUT_ERROR: EOF\n"
OUT_OF_RANGE_MARKER = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
REFILL_BYTES = 65536


def native_program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, stdin: bytes = b""):
    binary = work / "native"
    compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=60, check=False)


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


class TableAndEncodingTests(unittest.TestCase):
    def test_input_word_table_is_the_whitespace_predicate(self):
        self.assertEqual(len(INPUT_WORD_TABLE), 256)
        for byte in range(256):
            expected = 0 if byte in WHITESPACE else 1
            self.assertEqual(INPUT_WORD_TABLE[byte], expected, hex(byte))

    def test_cmp_byte_base_index_imm8_encoding(self):
        asm = _Assembler(compact_immediates=True)
        asm.cmp_byte_base_index_imm8(R11, RAX, 0)
        self.assertEqual(bytes(asm.code), bytes.fromhex("41 80 3c 03 00"))
        high_index = _Assembler(compact_immediates=True)
        high_index.cmp_byte_base_index_imm8(RDI, R8, 0)
        self.assertEqual(bytes(high_index.code), bytes.fromhex("42 80 3c 07 00"))
        for base, index in ((RBP, RAX), (RDI, RSP)):
            bad = _Assembler(compact_immediates=True)
            with self.assertRaises(native_x86.NativeBackendError):
                bad.cmp_byte_base_index_imm8(base, index, 0)

    def test_word_scanner_is_a_register_loop_with_the_table(self):
        image = compile_source(native_program(
            '<let name="b" type="bytes" length="16"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="done" type="bool" value="false"/>'
            '<while test="done == false">'
            '<read into="b" count="n" mode="word" eof="done"/></while>'
            '<print value="n"/>'))
        text = image.text
        self.assertIn(INPUT_WORD_TABLE, image.data)
        # entry: cursor, end, buffer and cap loaded once
        self.assertIn(bytes.fromhex("48 8b 35"), text)   # MOV RSI, [RIP+BSS_STDIN_PTR]
        self.assertIn(bytes.fromhex("48 8b 15"), text)   # MOV RDX, [RIP+BSS_STDIN_END]
        self.assertIn(bytes.fromhex("4c 8d 1d"), text)   # LEA R11, [RIP+table]
        # hot loop: cap check, indexed store, cursor advance, table classify
        self.assertIn(bytes.fromhex("49 39 c8"), text)   # CMP R8, RCX
        self.assertIn(bytes.fromhex("42 88 04 07"), text)  # MOV [rdi+r8], al
        self.assertIn(bytes.fromhex("49 ff c0"), text)   # INC R8
        self.assertIn(bytes.fromhex("48 39 d6"), text)   # CMP RSI, RDX
        self.assertIn(bytes.fromhex("0f b6 06"), text)   # MOVZX EAX, byte [rsi]
        self.assertIn(bytes.fromhex("48 ff c6"), text)   # INC RSI
        self.assertIn(bytes.fromhex("41 80 3c 03 00"), text)  # CMP byte [r11+rax], 0
        # the cursor is stored back to .bss once on return (after the exit label)
        self.assertNotIn(bytes.fromhex("46 88 0c 02"), text)  # N2.70 per-byte store gone
        self.assertNotIn(bytes.fromhex("4d 8d 51 f7"), text)  # no LEA r10,[r9-9] classify

    def test_ring3_and_kernel_never_emit_the_word_scanner(self):
        def refuse(*_arguments, **_keywords):
            raise AssertionError("Linux-only N2.71 scanner ran on a non-Linux target")

        target_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" value="a"/><return value="x + b"/></function>'
            '<onboot><print value="mix(3, 5)"/><halt/></onboot></kernel>')
        expected_user = compile_user_source(target_source).image
        expected_kernel = compile_kernel_source(target_source).obj
        with mock.patch.object(_Assembler, "cmp_byte_base_index_imm8", refuse), \
                mock.patch.object(_Assembler, "lea_rip_data_linux", refuse):
            user = compile_user_source(target_source)
            kernel = compile_kernel_source(target_source)
        self.assertEqual(user.image, expected_user)
        self.assertEqual(kernel.obj, expected_kernel)
        self.assertNotIn(INPUT_WORD_TABLE, user.code)
        self.assertNotIn(INPUT_WORD_TABLE, user.data)
        self.assertNotIn(INPUT_WORD_TABLE, kernel.text)
        self.assertNotIn(INPUT_WORD_TABLE, kernel.rodata)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class WordScannerExecutionTests(unittest.TestCase):
    def check_echo(self, data: bytes, cap: int) -> None:
        words, error = simulate_words(data, cap)
        source = word_echo_program(cap)
        with tempfile.TemporaryDirectory(prefix="htmlk-n271-word-") as directory:
            observed = run_native(source, Path(directory), stdin=data)
        if error == "OUT_OF_RANGE":
            completed = b"".join(word + b"\n" + f"{len(word)}\n".encode()
                                  for word in words)
            self.assertEqual(observed.returncode, 67)
            self.assertEqual(observed.stderr, OUT_OF_RANGE_MARKER)
            self.assertEqual(observed.stdout, completed)
            return
        self.assertEqual((observed.returncode, observed.stderr), (0, b""))
        self.assertEqual(observed.stdout, echo_stdout(words))

    def test_whitespace_and_empty_inputs(self):
        self.check_echo(b"", 16)
        self.check_echo(b" \t\n\r\x0b\x0c  \n", 16)
        self.check_echo(b"alpha beta\tgamma\n delta\r\x0b\x0cepsilon ", 16)
        self.check_echo(b"one two", 16)

    def test_control_and_high_bytes_are_content(self):
        # NUL, 0x01, 0x7F, 0x80 and 0xFF are not whitespace; only space and 9..13 are.
        self.check_echo(b"\x00\x01\xff\x80\x7f mid\x1f\x0bend", 16)
        self.check_echo(bytes(range(256)), 300)

    def test_word_ending_at_the_buffer_boundary(self):
        self.check_echo(b"x" * REFILL_BYTES + b" y", REFILL_BYTES)
        self.check_echo(b"a" * (REFILL_BYTES - 1) + b" " + b"bc", REFILL_BYTES)

    def test_many_words_across_several_refills(self):
        payload = b" ".join(
            bytes([0x61 + (i % 26)]) * (1 + (i % 15)) for i in range(16000))
        self.assertGreater(len(payload), 2 * REFILL_BYTES)
        self.check_echo(payload, 16)
        self.check_echo(b"z" * REFILL_BYTES + b"\n" + payload, REFILL_BYTES)

    def test_word_at_capacity_is_accepted_and_one_more_faults(self):
        self.check_echo(b"12345678 next", 8)
        self.check_echo(b"1234567 12345678 tail", 8)
        self.check_echo(b"123456789 next", 8)          # 9th content byte faults
        self.check_echo(b"12345678 " + b"y" * 9, 8)    # the second word faults
        self.check_echo(b"y" * REFILL_BYTES, REFILL_BYTES)  # exact-cap word at EOF

    def test_eof_while_skipping_faults_without_allow_eof(self):
        source = native_program(
            '<let name="b" type="bytes" length="16"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="b" count="n" mode="word"/>'
            '<print value="n"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n271-eof-") as directory:
            work = Path(directory)
            empty = run_native(source, work, stdin=b"")
            self.assertEqual((empty.returncode, empty.stdout, empty.stderr),
                             (67, b"", EOF_MARKER))
            spaces = run_native(source, work, stdin=b" \t\n" * 100)
            self.assertEqual((spaces.returncode, spaces.stdout, spaces.stderr),
                             (67, b"", EOF_MARKER))
            word = run_native(source, work, stdin=b"  hello  ")
            self.assertEqual((word.returncode, word.stdout, word.stderr),
                             (0, b"5\n", b""))
            across = run_native(source, work, stdin=b" \n" * (REFILL_BYTES // 2))
            self.assertEqual((across.returncode, across.stdout, across.stderr),
                             (67, b"", EOF_MARKER))

    def test_cursor_hands_off_to_a_following_line_read(self):
        source = native_program(
            '<let name="b" type="bytes" length="16"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="b" count="n" mode="word"/>'
            '<print value="b" length="n"/>'
            '<read into="b" count="n" mode="line"/>'
            '<print value="b" length="n"/>'
            '<read into="b" count="n" mode="word"/>'
            '<print value="b" length="n"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n271-mix-") as directory:
            observed = run_native(source, Path(directory),
                                  stdin=b"  hello world\nsecond word\n")
        self.assertEqual((observed.returncode, observed.stderr), (0, b""))
        self.assertEqual(observed.stdout, b"hello\nworld\nsecond\n")

    def test_a_full_word_is_printed_before_the_next_word_faults(self):
        # cap content bytes are fine when the next byte is whitespace; a later
        # word with a content byte beyond capacity faults after the first word
        # was reported (the fault path flushes buffered stdout).
        source = word_echo_program(4)
        with tempfile.TemporaryDirectory(prefix="htmlk-n271-cap-") as directory:
            observed = run_native(source, Path(directory), stdin=b"abcd efghi")
        self.assertEqual((observed.returncode, observed.stderr),
                         (67, OUT_OF_RANGE_MARKER))
        self.assertEqual(observed.stdout, b"abcd\n4\n")


if __name__ == "__main__":
    unittest.main()
