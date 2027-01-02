"""N2.84: bulk REP MOVSB fast path for the Linux ``<read mode="bytes">`` helper.

The N2 PR1 read_bytes helper called stdin_getc (a call/ret plus a cursor
update) for every byte and stored each byte through a LEA + store stub.
N2.84 keeps the whole copy in registers on the Linux ``_optimize_operands``
gate: R8 is the destination cursor, R9 the destination end (buf + want),
RSI/RDX the stdin cursor pair and RCX/R10 the per-chunk scratch. Each loop
turn copies min(buffered, still wanted) bytes with one REP MOVSB; the stdin
buffer is refilled through stdin_getc only when it is empty, and the byte that
stdin_getc consumed is handed back to the buffer by rewinding the cursor word.
EOF is observed only when the buffer is empty with bytes still wanted.

These tests pin the fast-loop and refill encodings, the ungated per-byte loop
kept for a disabled Linux gate, the Ring3/kernel boundary (the helper is
Linux-only and never emitted elsewhere), exact boundary inputs (multiples of
the 64 KiB refill, partial wants, want == 0, EOF before/after content,
allow_eof off), all 256 byte values across refills, piped short reads, cursor
hand-off between bytes/word/line reads, a chunk-reading microbench and C
<-> --native parity for every probe.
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
from compiler.ir import lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    _CodeGen, compile_kernel_source, compile_source, compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
EOF_MARKER = b"HTMLK_INPUT_ERROR: EOF\n"
RANGE_MARKER = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
REFILL_BYTES = 65536

# N2.84 fast copy loop:
#   MOV RCX,R9 / SUB RCX,R8 / JBE finish
#   MOV R10,RDX / SUB R10,RSI / JBE refill
#   CMP R10,RCX / CMOVB RCX,R10 / MOV RDI,R8 / REP MOVSB / MOV R8,RDI / JMP loop
FAST_LOOP_HEAD = bytes.fromhex("4c 89 c9 4c 29 c1 76")
FAST_LOOP_MID = bytes.fromhex("49 89 d2 49 29 f2 76")
FAST_LOOP_TAIL = bytes.fromhex(
    "49 39 ca 49 0f 42 ca 4c 89 c7 f3 a4 49 89 f8 eb")
FAST_LOOP_PATTERN = re.compile(
    re.escape(FAST_LOOP_HEAD) + rb"." + re.escape(FAST_LOOP_MID)
    + rb"." + re.escape(FAST_LOOP_TAIL) + rb".", re.DOTALL)
CMOVB_RCX_R10 = bytes.fromhex("49 0f 42 ca")
REP_MOVSB = bytes.fromhex("f3 a4")
# Refill stub: store cursor, call stdin_getc, CMP EAX,-1 / JE eof, reload
# cursor / DEC RSI / reload end / JMP loop.
REFILL_CMP_EOF = bytes.fromhex("83 f8 ff")
REFILL_REWIND = bytes.fromhex("48 ff ce")
# Ungated per-byte loop markers: MOV [rdx], al and the slot reloads.
UNSTORE_BYTE = bytes.fromhex("88 02")


def native_program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def bytes_seq_program(capacity: int, *, want: int | None = None,
                      with_eof: bool = True, reads: int = 1) -> str:
    """``reads`` sequential mode="bytes" reads, each printing n, eof, raw."""
    declarations = (f'<let name="b" type="bytes" length="{capacity}"/>'
                    '<let name="n" type="u64" value="0"/>'
                    '<let name="eof" type="bool" value="false"/>')
    if want is not None:
        declarations += f'<let name="want" type="u64" value="{want}"/>'
    want_attr = ' want="want"' if want is not None else ""
    eof_attr = ' eof="eof"' if with_eof else ""
    body = declarations
    for _ in range(reads):
        body += (f'<read into="b" count="n" mode="bytes"{want_attr}{eof_attr}/>'
                 '<print value="n"/>'
                 '<if test="eof"><print>1</print><else><print>0</print></else></if>'
                 '<print value="b" length="n" newline="false"/>'
                 '<print>|</print>')
    return native_program(body + "<halt/>")


def bytes_loop_program(capacity: int, want: int | None = None) -> str:
    """Read chunks until EOF, printing count and total bytes."""
    want_decl = (f'<let name="want" type="u64" value="{want}"/>'
                 if want is not None else "")
    want_attr = ' want="want"' if want is not None else ""
    return native_program(
        f'<let name="b" type="bytes" length="{capacity}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>'
        '<let name="chunks" type="u64" value="0"/>'
        '<let name="total" type="u64" value="0"/>' + want_decl +
        '<while test="done == false">'
        f'<read into="b" count="n" mode="bytes"{want_attr} eof="done"/>'
        '<if test="done == false">'
        '<set name="chunks" value="chunks + 1"/>'
        '<set name="total" value="total + n"/>'
        '</if></while>'
        '<print value="chunks"/><print value="total"/><halt/>')


def bytes_raw_loop_program(capacity: int, want: int | None = None) -> str:
    """Read chunks until EOF and echo every raw byte unchanged."""
    want_decl = (f'<let name="want" type="u64" value="{want}"/>'
                 if want is not None else "")
    want_attr = ' want="want"' if want is not None else ""
    return native_program(
        f'<let name="b" type="bytes" length="{capacity}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>' + want_decl +
        '<while test="done == false">'
        f'<read into="b" count="n" mode="bytes"{want_attr} eof="done"/>'
        '<if test="done == false">'
        '<print value="b" length="n" newline="false"/>'
        '</if></while><halt/>')


def chunkread_program(capacity: int) -> str:
    """Chunk-reading microbench: wants ``capacity`` bytes per read."""
    return native_program(
        f'<let name="b" type="bytes" length="{capacity}"/>'
        f'<let name="want" type="u64" value="{capacity}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>'
        '<let name="chunks" type="u64" value="0"/>'
        '<let name="total" type="u64" value="0"/>'
        '<let name="sum" type="u64" value="0"/>'
        '<while test="done == false">'
        '<read into="b" count="n" mode="bytes" want="want" eof="done"/>'
        '<if test="done == false">'
        '<set name="chunks" value="chunks + 1"/>'
        '<set name="total" value="total + n"/>'
        '<set name="sum" value="(sum + b[0] + b[n - 1]) % 65536"/>'
        '</if></while>'
        '<print value="chunks"/><print value="total"/><print value="sum"/>'
        '<halt/>')


def model_read(data: bytes, index: int, cap: int, want: int,
               allow_eof: bool):
    """One read_bytes call -> (kind, count, raw, index)."""
    if want > cap:
        return "range", 0, b"", index
    if want == 0:
        return "ok", 0, b"", index
    take = min(want, len(data) - index)
    if take == 0:
        if allow_eof:
            return "done", 0, b"", index
        return "eof_fault", 0, b"", index
    return "ok", take, data[index:index + take], index + take


def model_seq(data: bytes, cap: int, want: int | None, reads: int,
              with_eof: bool = True) -> tuple[int, bytes, bytes]:
    wanted = cap if want is None else want
    out = bytearray()
    index = 0
    for _ in range(reads):
        kind, count, raw, index = model_read(data, index, cap, wanted,
                                             with_eof)
        if kind == "range":
            return 67, bytes(out), RANGE_MARKER
        if kind == "eof_fault":
            return 67, bytes(out), EOF_MARKER
        eof = b"1" if kind == "done" else b"0"
        out += str(count).encode() + b"\n" + eof + b"\n" + raw + b"|\n"
    return 0, bytes(out), b""


def model_loop(data: bytes, cap: int, want: int | None):
    wanted = cap if want is None else want
    index = 0
    chunks = total = 0
    while True:
        kind, count, _raw, index = model_read(data, index, cap, wanted, True)
        if kind == "done":
            return 0, f"{chunks}\n{total}\n".encode(), b""
        if kind in ("range", "eof_fault"):
            return 67, b"", RANGE_MARKER if kind == "range" else EOF_MARKER
        chunks += 1
        total += count


class ReadBytesFastEncodingTests(unittest.TestCase):
    def test_fast_bulk_loop_and_refill_encodings(self):
        text = bytes(compile_source(bytes_seq_program(8)).text)
        self.assertEqual(text.count(FAST_LOOP_HEAD), 1)
        matches = list(FAST_LOOP_PATTERN.finditer(text))
        self.assertEqual(len(matches), 1)
        self.assertEqual(text.count(CMOVB_RCX_R10), 1)
        # Refill: CMP EAX,-1 / JE eof and, on the refill path, the cursor
        # reload + DEC RSI rewind before the end reload.
        self.assertIn(REFILL_CMP_EOF, text)
        refill = text.index(REFILL_REWIND)
        self.assertLess(refill, text.index(FAST_LOOP_HEAD))
        # The old per-byte store stub is gone from the gated helper; the only
        # REP MOVSB left besides the bulk copy is out_bytes' own copy.
        self.assertNotIn(UNSTORE_BYTE, text)
        self.assertEqual(text.count(REP_MOVSB), 2)

    def test_ungated_linux_gate_keeps_the_per_byte_loop(self):
        source = bytes_seq_program(8)
        generator = _CodeGen(lower(source, target="linux"))
        generator._optimize_operands = False
        generator._optimize_constants = False
        generator.run()
        text = bytes(generator.asm.code)
        self.assertNotIn(FAST_LOOP_HEAD, text)
        self.assertNotIn(CMOVB_RCX_R10, text)
        self.assertIn(UNSTORE_BYTE, text)
        self.assertEqual(text.count(REP_MOVSB), 1)   # out_bytes only

    def test_word_and_line_readers_do_not_emit_the_bulk_loop(self):
        for mode in ("word", "line"):
            source = native_program(
                f'<let name="b" type="bytes" length="8"/>'
                '<let name="n" type="u64" value="0"/>'
                f'<read into="b" count="n" mode="{mode}"/>'
                '<print value="n"/><halt/>')
            text = bytes(compile_source(source).text)
            self.assertNotIn(FAST_LOOP_HEAD, text, mode)
            self.assertNotIn(CMOVB_RCX_R10, text, mode)

    def test_linux_compiles_call_the_helper_and_other_targets_never(self):
        target_source = (
            '<kernel arch="x86_64">'
            '<function name="mix" params="a:u64,b:u64" returns="u64">'
            '<let name="x" value="a"/><return value="x + b"/></function>'
            '<onboot><print value="mix(3, 5)"/><halt/></onboot></kernel>')
        expected_user = compile_user_source(target_source).image
        expected_kernel = compile_kernel_source(target_source).obj

        def refuse(*_args, **_kwargs):
            raise AssertionError("N2.84 read_bytes fast path is Linux-only")

        with mock.patch.object(_CodeGen, "_emit_read_bytes", refuse):
            self.assertEqual(compile_user_source(target_source).image,
                             expected_user)
            self.assertEqual(compile_kernel_source(target_source).obj,
                             expected_kernel)
        calls = []
        original = _CodeGen._emit_read_bytes

        def spy(self):
            calls.append(1)
            return original(self)

        with mock.patch.object(_CodeGen, "_emit_read_bytes", spy):
            compile_source(bytes_seq_program(8))
        self.assertEqual(len(calls), 1)


@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class ReadBytesFastExecutionTests(unittest.TestCase):
    def compile_pair(self, source: str) -> tuple[Path, Path | None]:
        directory = self.enterContext(
            tempfile.TemporaryDirectory(prefix="htmlk-n284-bytes-"))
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
        returns min(65536, remaining). ``use_file=False`` feeds a pipe, whose
        reads may be short and split the want across several refills.
        """
        in_directory = self.enterContext(
            tempfile.TemporaryDirectory(prefix="htmlk-n284-in-"))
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

    def test_want_sequences_against_the_model(self):
        cases = [
            # (capacity, want, reads, stdin, with_eof)
            (16, None, 2, b"\x00\n\r\x80\xff\x01", True),
            (16, 3, 4, b"\x00\n\r\x80\xff", True),
            (8, 1, 10, b"abc", True),
            (8, 8, 3, b"abcdefgh", True),
            (8, 4, 3, b"", True),
            (8, 0, 3, b"abcdef", True),
            (8, 0, 2, b"", True),
            (5, 5, 2, b"xyz", True),
            (5, 5, 2, b"", False),
            (5, 5, 2, b"ab", False),
        ]
        built: dict[tuple[int, int | None, int, bool], tuple[Path, Path | None]] = {}
        for cap, want, reads, data, with_eof in cases:
            key = (cap, want, reads, with_eof)
            if key not in built:
                source = bytes_seq_program(cap, want=want, reads=reads,
                                           with_eof=with_eof)
                built[key] = self.compile_pair(source)
            binary, oracle = built[key]
            expected = model_seq(data, cap, want, reads, with_eof)
            self.check_case(binary, oracle, data, outcome=expected)

    def test_want_zero_then_positive_consumes_nothing_early(self):
        source = native_program(
            '<let name="b" type="bytes" length="8"/>'
            '<let name="want" type="u64" value="0"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="true"/>'
            '<read into="b" count="n" mode="bytes" want="want" eof="eof"/>'
            '<print value="n"/>'
            '<if test="eof"><print>1</print><else><print>0</print></else></if>'
            '<set name="want" value="4"/>'
            '<read into="b" count="n" mode="bytes" want="want" eof="eof"/>'
            '<print value="n"/>'
            '<print value="b" length="n" newline="false"/><halt/>')
        binary, oracle = self.compile_pair(source)
        self.check_case(binary, oracle, b"WXYZ!",
                        outcome=(0, b"0\n0\n4\nWXYZ", b""))

    def test_exact_refill_boundaries_and_three_refills(self):
        cases = [
            (4096, 4096, b"".join(bytes([i & 0xFF]) for i in range(REFILL_BYTES))),
            (4096, 4096, b"".join(bytes([i & 0xFF]) for i in range(REFILL_BYTES + 1))),
            (4096, 4096, (bytes(range(256)) * 600)),  # 153,600: two refills + rest
            (65536, 65536, (bytes(range(256)) * 600)),
            (100, None, b"z" * 65537),
            (7, 3, b"abcdefghijklmnopqrstuvwxyz" * 3000),  # refill split mid-want
        ]
        built: dict[tuple[int, int | None], tuple[Path, Path | None]] = {}
        for cap, want, data in cases:
            key = (cap, want)
            if key not in built:
                built[key] = self.compile_pair(bytes_loop_program(cap, want))
            binary, oracle = built[key]
            expected = model_loop(data, cap, want)
            self.check_case(binary, oracle, data, outcome=expected)

    def test_piped_short_reads_still_complete_a_want(self):
        source = bytes_loop_program(4096, 4096)
        binary, oracle = self.compile_pair(source)
        data = bytes(range(256)) * 800   # 204,800 bytes through a pipe
        expected = model_loop(data, 4096, 4096)
        self.check_case(binary, oracle, data, outcome=expected,
                        use_file=False)

    def test_all_byte_values_survive_refills_unchanged(self):
        source = bytes_raw_loop_program(1024, 1024)
        binary, oracle = self.compile_pair(source)
        data = bytes(range(256)) * 300 + b"\x00\xff\x00"  # 76,803 bytes
        self.check_case(binary, oracle, data, outcome=(0, data, b""))
        # Also with the default capacity-as-want form and an odd tail.
        source = bytes_raw_loop_program(4096)
        binary, oracle = self.compile_pair(source)
        data = bytes(range(255, -1, -1)) * 257 + b"\r\n\x00"
        self.check_case(binary, oracle, data, outcome=(0, data, b""))

    def test_want_above_capacity_faults_before_consuming(self):
        source = bytes_seq_program(8, want=9, reads=1)
        binary, oracle = self.compile_pair(source)
        self.check_case(binary, oracle, b"abcdefghij",
                        outcome=(67, b"", RANGE_MARKER))

    def test_cursor_hand_off_between_bytes_word_and_line(self):
        source = native_program(
            '<let name="b" type="bytes" length="16"/>'
            '<let name="want" type="u64" value="3"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="done" type="bool" value="false"/>'
            '<read into="b" count="n" mode="bytes" want="want" eof="done"/>'
            '<print value="n"/>'
            '<print value="b" length="n" newline="false"/><print>|</print>'
            '<read into="b" count="n" mode="line" eof="done"/>'
            '<print value="n"/>'
            '<print value="b" length="n" newline="false"/><print>|</print>'
            '<read into="b" count="n" mode="bytes" want="want" eof="done"/>'
            '<print value="n"/>'
            '<print value="b" length="n" newline="false"/><print>|</print>'
            '<read into="b" count="n" mode="word" eof="done"/>'
            '<print value="n"/>'
            '<print value="b" length="n" newline="false"/><print>|</print>'
            '<halt/>')
        binary, oracle = self.compile_pair(source)
        data = b"abc rest of line\n  tail\n"
        # 3 bytes "abc", then the line tail " rest of line" (13), then
        # "  t" (3), then the word "ail".
        expected = (0,
                    b"3\nabc|\n13\n rest of line|\n3\n  t|\n3\nail|\n", b"")
        self.check_case(binary, oracle, data, outcome=expected)

    def test_chunkread_microbench_matches_the_model(self):
        data = bytes((i * 73 + 11) & 0xFF for i in range(1024 * 1024 + 17))
        for cap in (256, 4096):
            binary, oracle = self.compile_pair(chunkread_program(cap))
            self.check_case(binary, oracle, data,
                            outcome=(0, model_chunkread(data, cap), b""))

    def test_cli_run_native_probe(self):
        directory = self.enterContext(
            tempfile.TemporaryDirectory(prefix="htmlk-n284-cli-"))
        source_path = Path(directory) / "bytes.html"
        source_path.write_text(bytes_loop_program(8, 5), encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "htmlk.py"), "run",
             "--native", "--json", str(source_path)],
            input=b"abcdefghijklm", capture_output=True, cwd=ROOT,
            timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        import json
        report = json.loads(done.stdout.decode("utf-8"))
        self.assertTrue(report["ok"])
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["stdout"], "3\n13\n")


def model_chunkread(data: bytes, cap: int) -> bytes:
    """stdout of chunkread_program(cap): chunks, total, ((sum of first+last)%65536)."""
    chunks = total = acc = 0
    index = 0
    while True:
        kind, count, raw, index = model_read(data, index, cap, cap, True)
        if kind == "done":
            return f"{chunks}\n{total}\n{acc}\n".encode()
        chunks += 1
        total += count
        acc = (acc + raw[0] + raw[-1]) % 65536


if __name__ == "__main__":
    unittest.main()
