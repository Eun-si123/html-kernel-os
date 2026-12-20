"""Linux target: 64 KiB buffered stdin/stdout for the direct x86-64 backend.

PR1 of the N2 performance work replaces the per-byte ``read`` and per-line
``write`` syscalls with a 64 KiB stdin refill buffer and a 64 KiB stdout buffer
in the ELF ``.bss`` (a zero-file-size RW ``PT_LOAD``). This suite covers the
completion bar directly:

* the RW ``.bss`` segment exists and the build stays deterministic;
* output smaller and larger than the buffer, a single 65536-byte print, and
  empty runtime output are byte-identical to the generated C (GCC) path;
* stdin is filled across many 64 KiB refills and from partial pipe reads, and
  ``<input>`` / ``<read>`` share the same buffered stream;
* every error exit flushes stdout before its stderr marker and exit status:
  division by zero (65), array bounds (66), input EOF / invalid / range / read
  overflow (67), with both small and >64 KiB buffered output;
* a prompt printed without a newline becomes visible on a pipe before the
  program blocks on ``read(0, ...)``;
* the EINTR retry check is emitted.

GCC-dependent differential cases skip honestly when no host gcc exists; the
direct N2 execution cases run on any x86-64 Linux host.
"""
from __future__ import annotations

import os
import platform
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    BSS_SIZE, ELF_BASE, IO_BUFFER_BYTES, compile_source,
)

GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
DIVIDE_MARKER = b"HTMLK_DIVIDE_BY_ZERO\n"
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
EOF_MARKER = b"HTMLK_INPUT_ERROR: EOF\n"
INVALID_MARKER = b"HTMLK_INPUT_ERROR: INVALID_TOKEN\n"
RANGE_MARKER = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"


def program(body: str) -> str:
    return f"<program><main>{body}</main></program>"


def build_native(source: str, work: Path, name: str = "native") -> Path:
    binary = work / name
    compile_source(source).write(binary)
    return binary


def build_c(source: str, work: Path, name: str = "c") -> Path:
    c_path = work / f"{name}.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / name
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return binary


def run_native(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([str(build_native(source, work))], input=stdin,
                          capture_output=True, timeout=30, check=False)


def run_c(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([str(build_c(source, work))], input=stdin,
                          capture_output=True, timeout=30, check=False)


def assert_same_as_reference(test: unittest.TestCase, source: str, work: Path,
                             stdin: bytes = b"") -> subprocess.CompletedProcess:
    native = run_native(source, work, stdin)
    if GCC:
        oracle = run_c(source, work, stdin)
        test.assertEqual((native.returncode, native.stdout, native.stderr),
                         (oracle.returncode, oracle.stdout, oracle.stderr))
    return native


class ArtifactTests(unittest.TestCase):
    def test_rw_bss_segment_holds_the_two_64kib_buffers(self) -> None:
        image = compile_source(program("<print>hello</print>"))
        header = struct.unpack("<16sHHIQQQIHHHHHH", image.elf[:64])
        e_phoff, e_phentsize, e_phnum = header[5], header[9], header[10]
        headers = [struct.unpack("<IIQQQQQQ",
                                 image.elf[e_phoff + i * e_phentsize:
                                           e_phoff + i * e_phentsize + 56])
                   for i in range(e_phnum)]
        loads = [item for item in headers if item[0] == 1]
        self.assertEqual(len(loads), 2)
        (_, rx_flags, rx_offset, rx_vaddr, _, rx_filesz, rx_memsz, _) = loads[0]
        self.assertEqual((rx_flags, rx_offset, rx_vaddr), (5, 0, ELF_BASE))
        self.assertEqual(rx_filesz, rx_memsz)
        self.assertEqual(rx_filesz, len(image.elf))
        (_, rw_flags, rw_offset, rw_vaddr, _, rw_filesz, rw_memsz, rw_align) = loads[1]
        self.assertEqual(rw_flags, 6)                    # PF_R | PF_W
        self.assertEqual(rw_filesz, 0)                   # no bytes in the file
        self.assertEqual(rw_memsz, BSS_SIZE)
        self.assertGreaterEqual(BSS_SIZE, 2 * IO_BUFFER_BYTES)
        self.assertEqual(IO_BUFFER_BYTES, 65536)
        self.assertEqual(rw_align, 0x1000)
        self.assertEqual(rw_vaddr, ELF_BASE + (len(image.elf) + 0xFFF) // 0x1000 * 0x1000)
        self.assertEqual(rw_offset % 0x1000, rw_vaddr % 0x1000)

    def test_rebuild_is_byte_identical(self) -> None:
        source = program(
            '<let name="b" type="bytes" length="32"/>'
            '<print value="12345"/><print value="b" length="4"/>')
        first = compile_source(source).elf
        second = compile_source(source).elf
        self.assertEqual(first, second)

    def test_eintr_retry_comparison_is_emitted(self) -> None:
        image = compile_source(program(
            '<print newline="false">p: </print><input name="x" type="u64"/>'
            '<print value="x"/>'))
        # CMP RAX, -4 (imm8 form) followed by the EINTR conditional branch.
        self.assertIn(bytes.fromhex("4883f8fc"), image.text)
        # The buffered output path copies with REP MOVSB.
        self.assertIn(bytes.fromhex("f3a4"), image.text)


@unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
class StdoutBufferingTests(unittest.TestCase):
    def test_small_output_flushes_when_main_falls_off_the_end(self) -> None:
        source = program('<print newline="false">no newline </print><print value="42"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            work = Path(directory)
            native = assert_same_as_reference(self, source, work)
            self.assertEqual((native.returncode, native.stdout, native.stderr),
                             (0, b"no newline 42\n", b""))

    def test_empty_runtime_output_is_allowed(self) -> None:
        source = program(
            '<let name="b" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<print value="b" length="n" newline="false"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            work = Path(directory)
            native = assert_same_as_reference(self, source, work)
            self.assertEqual((native.returncode, native.stdout, native.stderr),
                             (0, b"", b""))

    def test_output_larger_than_the_buffer_is_complete(self) -> None:
        source = program('<for name="i" from="1" to="45000"><print value="i"/></for>')
        expected = b"".join(f"{i}\n".encode() for i in range(1, 45001))
        self.assertGreater(len(expected), 2 * IO_BUFFER_BYTES)
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            work = Path(directory)
            native = assert_same_as_reference(self, source, work)
            self.assertEqual((native.returncode, native.stdout, native.stderr),
                             (0, expected, b""))

    def test_single_print_of_65536_bytes_crosses_the_flush_boundary(self) -> None:
        source = program(
            '<let name="buf" type="bytes" length="65536"/>'
            '<for name="i" from="0" to="65535">'
            '<store name="buf" index="i" value="i * 7 % 251"/></for>'
            '<print newline="false">start-</print>'
            '<print value="buf" length="65536" newline="false"/>'
            '<print newline="false">-end</print>')
        expected = (b"start-" + bytes((i * 7) % 251 for i in range(65536)) + b"-end")
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            work = Path(directory)
            native = assert_same_as_reference(self, source, work)
            self.assertEqual((native.returncode, native.stdout, native.stderr),
                             (0, expected, b""))

    def test_output_crossing_several_buffer_refills_matches_expected(self) -> None:
        source = program(
            '<let name="s" type="bytes" length="64" text="0123456789abcdef"/>'
            '<for name="i" from="1" to="9000">'
            '<print value="s" length="16" newline="false"/></for>')
        expected = b"0123456789abcdef" * 9000
        self.assertGreater(len(expected), 2 * IO_BUFFER_BYTES)
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            work = Path(directory)
            native = assert_same_as_reference(self, source, work)
            self.assertEqual((native.returncode, native.stdout, native.stderr),
                             (0, expected, b""))


LINE_COUNT_SOURCE = program(
    '<let name="buf" type="bytes" length="256"/>'
    '<let name="n" type="u64" value="0"/>'
    '<let name="done" type="bool" value="false"/>'
    '<let name="lines" type="u64" value="0"/>'
    '<let name="total" type="u64" value="0"/>'
    '<while test="done == false">'
    '<read into="buf" count="n" mode="line" eof="done"/>'
    '<if test="done == false">'
    '<set name="lines" value="lines + 1"/>'
    '<set name="total" value="total + n"/>'
    '</if></while>'
    '<print value="lines"/><print value="total"/>')


@unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
class StdinBufferingTests(unittest.TestCase):
    def test_stdin_across_many_64kib_refills(self) -> None:
        data = b"".join(b"line %06d abcdefghijklmnopqrstuvwxyz\n" % i
                        for i in range(6000))
        # 234000 bytes: three full refills plus a partial remainder.
        self.assertGreater(len(data), 3 * IO_BUFFER_BYTES)
        lines = data.count(b"\n")
        expected = f"{lines}\n{len(data) - lines}\n".encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            work = Path(directory)
            native = assert_same_as_reference(self, LINE_COUNT_SOURCE, work, data)
            self.assertEqual((native.returncode, native.stdout, native.stderr),
                             (0, expected, b""))

    def test_partial_pipe_reads_are_assembled_across_refills(self) -> None:
        data = b"".join(b"line %06d abcdefghijklmnopqrstuvwxyz\n" % i
                        for i in range(6000))
        lines = data.count(b"\n")
        expected = f"{lines}\n{len(data) - lines}\n".encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            binary = build_native(LINE_COUNT_SOURCE, Path(directory))
            process = subprocess.Popen([str(binary)], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            chunks = (771, 3, 65535, 1024, 4096, 13, 70000)
            position = 0
            try:
                while position < len(data):
                    size = chunks[(position // 7) % len(chunks)]
                    process.stdin.write(data[position:position + size])
                    process.stdin.flush()
                    position += size
                process.stdin.close()
            except BrokenPipeError:
                pass
            stdout = process.stdout.read()
            stderr = process.stderr.read()
            returncode = process.wait(timeout=30)
            process.stdout.close()
            process.stderr.close()
        self.assertEqual((returncode, stdout, stderr), (0, expected, b""))

    def test_input_and_read_share_the_buffered_stream(self) -> None:
        source = program(
            '<input name="x" type="u64"/>'
            '<let name="buf" type="bytes" length="32"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="done" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="word" eof="done"/>'
            '<print value="x"/><print value="n"/>'
            '<print value="buf" length="n" newline="false"/>'
            '<input name="y" type="i64"/><print value="y"/>')
        stdin = b"42 hello\n  -77\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            work = Path(directory)
            native = assert_same_as_reference(self, source, work, stdin)
            self.assertEqual((native.returncode, native.stdout, native.stderr),
                             (0, b"42\n5\nhello-77\n", b""))

    def test_word_count_over_large_input_matches_c(self) -> None:
        source = program(
            '<let name="buf" type="bytes" length="64"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="done" type="bool" value="false"/>'
            '<let name="words" type="u64" value="0"/>'
            '<let name="chars" type="u64" value="0"/>'
            '<while test="done == false">'
            '<read into="buf" count="n" mode="word" eof="done"/>'
            '<if test="done == false">'
            '<set name="words" value="words + 1"/>'
            '<set name="chars" value="chars + n"/>'
            '</if></while>'
            '<print value="words"/><print value="chars"/>')
        words = [b"alpha", b"beta", b"gamma", b"delta", b"epsilon"]
        data = b" ".join(words[i % len(words)] for i in range(14000)) + b"\n"
        self.assertGreater(len(data), IO_BUFFER_BYTES)
        expected_chars = sum(len(w) for i in range(14000) for w in [words[i % len(words)]])
        expected = f"14000\n{expected_chars}\n".encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            work = Path(directory)
            native = assert_same_as_reference(self, source, work, data)
            self.assertEqual((native.returncode, native.stdout, native.stderr),
                             (0, expected, b""))


@unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
class FlushBeforeErrorTests(unittest.TestCase):
    """stdout printed before any error exit is never lost and matches C."""

    CASES = (
        ("divzero-small",
         '<print newline="false">before </print><print value="123"/>'
         '<let name="z" type="u64" value="0"/><print value="10 / z"/>',
         b"", 65, b"before 123\n", DIVIDE_MARKER),
        ("divzero-large",
         '<for name="i" from="1" to="20000"><print value="i"/></for>'
         '<let name="z" type="u64" value="0"/><print value="10 / z"/>',
         b"", 65, b"".join(f"{i}\n".encode() for i in range(1, 20001)), DIVIDE_MARKER),
        ("array-bounds",
         '<print>before</print><array name="v" type="u64" length="4"/>'
         '<let name="i" type="u64" value="7"/><print value="v[i]"/>',
         b"", 66, b"before\n", BOUNDS_MARKER),
        ("input-eof-after-prompt",
         '<print newline="false">prompt: </print><input name="x" type="u64"/>',
         b"", 67, b"prompt: ", EOF_MARKER),
        ("input-invalid-after-print",
         '<print>before</print><input name="x" type="u64"/>',
         b"12x", 67, b"before\n", INVALID_MARKER),
        ("input-range-after-print",
         '<print>before</print><input name="x" type="u32"/>',
         b"4294967296", 67, b"before\n", RANGE_MARKER),
        ("read-word-overflow",
         '<print>before</print><let name="b" type="bytes" length="4"/>'
         '<let name="n" type="u64" value="0"/>'
         '<read into="b" count="n" mode="word"/>',
         b"abcdefgh", 67, b"before\n", RANGE_MARKER),
        ("read-line-eof",
         '<print newline="false">p></print><let name="b" type="bytes" length="16"/>'
         '<let name="n" type="u64" value="0"/>'
         '<read into="b" count="n" mode="line"/>',
         b"", 67, b"p>", EOF_MARKER),
        ("read-overflow-large-output",
         '<for name="i" from="1" to="20000"><print value="i"/></for>'
         '<let name="b" type="bytes" length="4"/>'
         '<let name="n" type="u64" value="0"/>'
         '<read into="b" count="n" mode="word"/>',
         b"abcdefgh", 67, b"".join(f"{i}\n".encode() for i in range(1, 20001)),
         RANGE_MARKER),
    )

    def test_every_error_exit_flushes_stdout_before_stderr(self) -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            work = Path(directory)
            for name, body, stdin, code, stdout, marker in self.CASES:
                with self.subTest(case=name):
                    source = program(body)
                    native = assert_same_as_reference(self, source, work, stdin)
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (code, stdout, marker))


@unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
class InteractiveOrderingTests(unittest.TestCase):
    """A prompt without a newline is written before the program blocks on stdin."""

    SOURCES = (
        ("input",
         program('<print newline="false">prompt: </print>'
                 '<input name="x" type="u64"/><print value="x"/>'),
         b"42\n", b"prompt: ", b"42\n"),
        ("read-line",
         program('<print newline="false">name? </print>'
                 '<let name="buf" type="bytes" length="32"/>'
                 '<let name="n" type="u64" value="0"/>'
                 '<let name="done" type="bool" value="false"/>'
                 '<read into="buf" count="n" mode="line" eof="done"/>'
                 '<print value="buf" length="n" newline="false"/>'),
         b"eun\n", b"name? ", b"eun"),
        ("read-word",
         program('<print newline="false">word? </print>'
                 '<let name="buf" type="bytes" length="32"/>'
                 '<let name="n" type="u64" value="0"/>'
                 '<let name="done" type="bool" value="false"/>'
                 '<read into="buf" count="n" mode="word" eof="done"/>'
                 '<print value="buf" length="n" newline="false"/>'),
         b"eun rest\n", b"word? ", b"eun"),
    )

    def test_prompt_is_visible_before_stdin_is_written(self) -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-") as directory:
            work = Path(directory)
            for name, source, stdin, prompt, rest in self.SOURCES:
                binaries = [("native", build_native(source, work, f"{name}-native"))]
                if GCC:
                    binaries.append(("c", build_c(source, work, f"{name}-c")))
                for backend, binary in binaries:
                    with self.subTest(case=name, backend=backend):
                        process = subprocess.Popen(
                            [str(binary)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                        try:
                            ready, _, _ = select.select([process.stdout], [], [], 5.0)
                            self.assertTrue(ready, "prompt was not flushed before read(0)")
                            observed = os.read(process.stdout.fileno(), len(prompt))
                            self.assertEqual(observed, prompt)
                            process.stdin.write(stdin)
                            process.stdin.flush()
                            process.stdin.close()
                            tail = process.stdout.read()
                            stderr = process.stderr.read()
                            returncode = process.wait(timeout=30)
                        finally:
                            if process.poll() is None:
                                process.kill()
                                process.wait(timeout=10)
                            for stream in (process.stdin, process.stdout, process.stderr):
                                if not stream.closed:
                                    stream.close()
                        self.assertEqual((returncode, tail, stderr), (0, rest, b""))


@unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
class StdoutWriteErrorTests(unittest.TestCase):
    """A failed stdout write reports exit status 1 in N2 as in generated C."""

    def test_dev_full_write_failure_matches_the_c_exit_status(self) -> None:
        if not os.path.exists("/dev/full"):
            self.skipTest("/dev/full is not available on this host")
        cases = {
            "small": program('<print value="42"/>'),
            "large": program('<for name="i" from="1" to="20000">'
                             '<print value="i"/></for>'),
        }
        with tempfile.TemporaryDirectory(prefix="htmlk-iobuf-full-") as directory:
            work = Path(directory)
            for name, source in cases.items():
                with self.subTest(case=name):
                    native_binary = build_native(source, work, f"{name}-native")
                    with open("/dev/full", "wb") as sink:
                        native = subprocess.run(
                            [str(native_binary)], stdout=sink, stderr=subprocess.PIPE,
                            timeout=30, check=False)
                    self.assertEqual((native.returncode, native.stderr), (1, b""))
                    if GCC:
                        oracle_binary = build_c(source, work, f"{name}-c")
                        with open("/dev/full", "wb") as sink:
                            oracle = subprocess.run(
                                [str(oracle_binary)], stdout=sink, stderr=subprocess.PIPE,
                                timeout=30, check=False)
                        self.assertEqual((oracle.returncode, oracle.stderr),
                                         (native.returncode, native.stderr))


if __name__ == "__main__":
    unittest.main()
