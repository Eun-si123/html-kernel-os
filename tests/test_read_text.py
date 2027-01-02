"""Linux target: the <read> text-input statement and bytes literal range check.

``<read into="buf" count="n" mode="line|word" eof="done"/>`` reads one line or
one whitespace-separated word from stdin into a pre-declared ``bytes`` buffer,
writes the stored byte count into a pre-declared ``u64`` variable and, when
``eof=`` is given, sets a pre-declared ``bool`` variable true on EOF before any
content byte. Every outcome -- success, the EOF sentinel, the exit-67
``HTMLK_INPUT_ERROR: EOF`` failure and the exit-67 ``HTMLK_INPUT_ERROR:
OUT_OF_RANGE`` capacity failure -- must be byte-identical between generated C
(GCC) and the direct x86-64 backend (N2).

GCC-dependent differential cases skip honestly when no host gcc exists; the
direct N2 execution cases run on any x86-64 Linux host.
"""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import BytesType, ReadIR, Type, lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402

EXAMPLES = ROOT / "examples"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
LINE_EXAMPLE = EXAMPLES / "read-line-words-upper.html"
LINES_EXAMPLE = EXAMPLES / "read-lines-count.html"
EOF_MARKER = b"HTMLK_INPUT_ERROR: EOF\n"
RANGE_MARKER = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def run_c(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def assert_same(test: unittest.TestCase, observed: subprocess.CompletedProcess,
                expected_code: int, expected_stdout: bytes, expected_stderr: bytes) -> None:
    test.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                     (expected_code, expected_stdout, expected_stderr))


def line_program(capacity: int, *, with_eof: bool = True) -> str:
    """One mode="line" read reporting done flag, count and raw bytes."""
    eof = ' eof="done"' if with_eof else ""
    return program(
        f'<let name="buf" type="bytes" length="{capacity}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>'
        f'<read into="buf" count="n" mode="line"{eof}/>'
        '<if test="done"><print value="1"/><else><print value="0"/></else></if>'
        '<print value="n"/>'
        '<print value="buf" length="n" newline="false"/>'
        "<halt/>")


def word_program(capacity: int, *, with_eof: bool = True) -> str:
    """One mode="word" read reporting done flag, count and raw bytes."""
    eof = ' eof="done"' if with_eof else ""
    return program(
        f'<let name="buf" type="bytes" length="{capacity}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>'
        f'<read into="buf" count="n" mode="word"{eof}/>'
        '<if test="done"><print value="1"/><else><print value="0"/></else></if>'
        '<print value="n"/>'
        '<print value="buf" length="n" newline="false"/>'
        "<halt/>")


def line_loop_program(capacity: int) -> str:
    """Read every line until EOF, printing each line as count + raw + '|'."""
    return program(
        f'<let name="buf" type="bytes" length="{capacity}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>'
        '<while test="done == false">'
        '<read into="buf" count="n" mode="line" eof="done"/>'
        '<if test="done == false">'
        '<print value="n"/><print value="buf" length="n" newline="false"/><print>|</print>'
        '</if></while>'
        "<print>END</print><halt/>")


def word_loop_program(capacity: int) -> str:
    """Read every word until EOF, printing each word as count + raw + '|'."""
    return program(
        f'<let name="buf" type="bytes" length="{capacity}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="done" type="bool" value="false"/>'
        '<while test="done == false">'
        '<read into="buf" count="n" mode="word" eof="done"/>'
        '<if test="done == false">'
        '<print value="n"/><print value="buf" length="n" newline="false"/><print>|</print>'
        '</if></while>'
        "<print>END</print><halt/>")


class ExampleTests(unittest.TestCase):
    """Both required examples are byte-identical between GCC C and N2."""

    LINE_CASES = (
        (b"Hello World\n", b"words: 2\nHELLO WORLD\n"),
        (b"  leading and trailing  \n", b"words: 3\n  LEADING AND TRAILING  \n"),
        (b"multiple   spaces\tand\ttabs\n", b"words: 4\nMULTIPLE   SPACES\tAND\tTABS\n"),
        (b"\n", b"words: 0\n\n"),
        (b"abc123 punctuation! ok\n", b"words: 3\nABC123 PUNCTUATION! OK\n"),
        (b"no trailing newline", b"words: 3\nNO TRAILING NEWLINE\n"),
        (b"UPPER already\n", b"words: 2\nUPPER ALREADY\n"),
        (b"", b"words: 0\n\n"),
        (b"a b\r\n", b"words: 2\nA B\n"),
    )
    LINES_CASES = (
        (b"one\ntwo\nthree\n", b"3\n11\n"),
        (b"a\r\nbb\r\nccc\r\n", b"3\n6\n"),
        (b"", b"0\n0\n"),
        (b"single line no newline", b"1\n22\n"),
        (b"a\n\nb\n", b"3\n2\n"),
        (b"\n", b"1\n0\n"),
        (b"x\n" * 5 + b"last", b"6\n9\n"),
    )

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_direct_backend_runs_both_examples(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-read-examples-") as directory:
            work = Path(directory)
            line_source = LINE_EXAMPLE.read_text(encoding="utf-8")
            lines_source = LINES_EXAMPLE.read_text(encoding="utf-8")
            for stdin, expected in self.LINE_CASES:
                with self.subTest(example="line-words-upper", stdin=stdin):
                    assert_same(self, run_native(line_source, work, stdin),
                                0, expected, b"")
            for stdin, expected in self.LINES_CASES:
                with self.subTest(example="lines-count", stdin=stdin):
                    assert_same(self, run_native(lines_source, work, stdin),
                                0, expected, b"")

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_generated_c_matches_the_direct_backend_on_both_examples(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-read-examples-diff-") as directory:
            work = Path(directory)
            line_source = LINE_EXAMPLE.read_text(encoding="utf-8")
            lines_source = LINES_EXAMPLE.read_text(encoding="utf-8")
            for name, source, cases in (
                    ("line-words-upper", line_source, self.LINE_CASES),
                    ("lines-count", lines_source, self.LINES_CASES)):
                for stdin, expected in cases:
                    with self.subTest(example=name, stdin=stdin):
                        native = run_native(source, work, stdin)
                        oracle = run_c(source, work, stdin)
                        assert_same(self, oracle, 0, expected, b"")
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))


class LineModeTests(unittest.TestCase):
    """mode="line": LF/CRLF, empty lines, last line without LF, exact capacity."""

    CAPACITY_4 = (
        # stdin, expected (exit, stdout, stderr)
        (b"", (0, b"1\n0\n", b"")),
        (b"\n", (0, b"0\n0\n", b"")),
        (b"\r\n", (0, b"0\n0\n", b"")),
        (b"abc\n", (0, b"0\n3\nabc", b"")),
        (b"abc\r\n", (0, b"0\n3\nabc", b"")),
        (b"abc", (0, b"0\n3\nabc", b"")),
        (b"abcd\n", (0, b"0\n4\nabcd", b"")),
        (b"abcd\r\n", (0, b"0\n4\nabcd", b"")),
        (b"abcd", (0, b"0\n4\nabcd", b"")),
        (b"ab\r\r\n", (0, b"0\n3\nab\r", b"")),
        (b"abcde\n", (67, b"", RANGE_MARKER)),
        (b"abcd\rX\n", (67, b"", RANGE_MARKER)),
        (b"abcd\r", (67, b"", RANGE_MARKER)),
    )
    CAPACITY_8 = (
        (b"ab\rcd\n", (0, b"0\n5\nab\rcd", b"")),
        (b"\r", (0, b"0\n1\n\r", b"")),
    )

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_line_cases_on_the_direct_backend(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-read-line-") as directory:
            work = Path(directory)
            for capacity, cases in ((4, self.CAPACITY_4), (8, self.CAPACITY_8)):
                source = line_program(capacity)
                for stdin, (code, stdout, stderr) in cases:
                    with self.subTest(capacity=capacity, stdin=stdin):
                        assert_same(self, run_native(source, work, stdin),
                                    code, stdout, stderr)

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_every_line_case(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-read-line-diff-") as directory:
            work = Path(directory)
            for capacity, cases in ((4, self.CAPACITY_4), (8, self.CAPACITY_8)):
                source = line_program(capacity)
                for stdin, (code, stdout, stderr) in cases:
                    with self.subTest(capacity=capacity, stdin=stdin):
                        native = run_native(source, work, stdin)
                        oracle = run_c(source, work, stdin)
                        assert_same(self, oracle, code, stdout, stderr)
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_last_line_without_newline_and_the_following_eof_read(self):
        source = line_loop_program(8)
        stdin = b"ab\ncd"
        expected = b"2\nab|\n2\ncd|\nEND\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-line-loop-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                oracle = run_c(source, work, stdin)
                assert_same(self, oracle, 0, expected, b"")
                native = run_native(source, work, stdin)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_multi_line_crlf_blank_and_empty_input(self):
        source = line_loop_program(8)
        cases = (
            (b"a\r\nbb\r\n\r\nccc\r\n", b"1\na|\n2\nbb|\n0\n|\n3\nccc|\nEND\n"),
            (b"", b"END\n"),
            (b"\n\n", b"0\n|\n0\n|\nEND\n"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-read-line-multi-") as directory:
            work = Path(directory)
            for stdin, expected in cases:
                with self.subTest(stdin=stdin):
                    if HOST:
                        assert_same(self, run_native(source, work, stdin),
                                    0, expected, b"")
                    if GCC and HOST:
                        oracle = run_c(source, work, stdin)
                        assert_same(self, oracle, 0, expected, b"")
                        native = run_native(source, work, stdin)
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))


class WordModeTests(unittest.TestCase):
    """mode="word": leading whitespace skipped, exact capacity, terminator rules."""

    CAPACITY_8 = (
        (b"", (0, b"1\n0\n", b"")),
        (b"   \t\n\r\n", (0, b"1\n0\n", b"")),
        (b"hello world", (0, b"0\n5\nhello", b"")),
        (b"  hi  ", (0, b"0\n2\nhi", b"")),
        (b"abcdefgh", (0, b"0\n8\nabcdefgh", b"")),
        (b"abcdefgh z", (0, b"0\n8\nabcdefgh", b"")),
        (b"   abcde", (0, b"0\n5\nabcde", b"")),
        (b"\x0b\x0cword", (0, b"0\n4\nword", b"")),
        (b"word\n", (0, b"0\n4\nword", b"")),
        (b"abcdefghi", (67, b"", RANGE_MARKER)),
        (b"abcdefghi ", (67, b"", RANGE_MARKER)),
    )

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_word_cases_on_the_direct_backend(self):
        source = word_program(8)
        with tempfile.TemporaryDirectory(prefix="htmlk-read-word-") as directory:
            work = Path(directory)
            for stdin, (code, stdout, stderr) in self.CAPACITY_8:
                with self.subTest(stdin=stdin):
                    assert_same(self, run_native(source, work, stdin),
                                code, stdout, stderr)

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_every_word_case(self):
        source = word_program(8)
        with tempfile.TemporaryDirectory(prefix="htmlk-read-word-diff-") as directory:
            work = Path(directory)
            for stdin, (code, stdout, stderr) in self.CAPACITY_8:
                with self.subTest(stdin=stdin):
                    native = run_native(source, work, stdin)
                    oracle = run_c(source, work, stdin)
                    assert_same(self, oracle, code, stdout, stderr)
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_multiple_words_in_a_loop(self):
        source = word_loop_program(8)
        stdin = b"  alpha   beta\tgamma\ndelta "
        expected = b"5\nalpha|\n4\nbeta|\n5\ngamma|\n5\ndelta|\nEND\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-word-loop-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                oracle = run_c(source, work, stdin)
                assert_same(self, oracle, 0, expected, b"")
                native = run_native(source, work, stdin)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_exact_length_word_followed_by_each_terminator(self):
        source = word_loop_program(4)
        cases = (
            (b"abcd", b"4\nabcd|\nEND\n"),
            (b"abcd ", b"4\nabcd|\nEND\n"),
            (b"abcd\tnext", b"4\nabcd|\n4\nnext|\nEND\n"),
            (b"abcd\n", b"4\nabcd|\nEND\n"),
            (b"abcde ", None),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-read-word-exact-") as directory:
            work = Path(directory)
            for stdin, expected in cases:
                with self.subTest(stdin=stdin):
                    if expected is None:
                        expected_result = (67, b"", RANGE_MARKER)
                    else:
                        expected_result = (0, expected, b"")
                    if HOST:
                        assert_same(self, run_native(source, work, stdin), *expected_result)
                    if GCC and HOST:
                        oracle = run_c(source, work, stdin)
                        assert_same(self, oracle, *expected_result)
                        native = run_native(source, work, stdin)
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))


class EofAndOverflowTests(unittest.TestCase):
    """eof= present vs omitted, and the shared exit-67 OUT_OF_RANGE contract."""

    def test_eof_attribute_present_sets_done_and_count_zero(self):
        source = word_program(4)
        with tempfile.TemporaryDirectory(prefix="htmlk-read-eof-") as directory:
            work = Path(directory)
            for stdin, mode in ((b"", "word"), (b"  \n\t", "word"), (b"", "line"),
                                (b"\n", "line"), (b"\r\n", "line")):
                program_source = source if mode == "word" else line_program(4)
                with self.subTest(mode=mode, stdin=stdin):
                    expected = b"1\n0\n" if (mode == "word" or stdin == b"") else b"0\n0\n"
                    if HOST:
                        assert_same(self, run_native(program_source, work, stdin),
                                    0, expected, b"")
                    if GCC and HOST:
                        native = run_native(program_source, work, stdin)
                        oracle = run_c(program_source, work, stdin)
                        assert_same(self, oracle, 0, expected, b"")
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_eof_attribute_omitted_fails_with_exit_67_and_eof_marker(self):
        cases = (
            (line_program(4, with_eof=False), b""),
            (word_program(4, with_eof=False), b""),
            (word_program(4, with_eof=False), b"   \t\r\n"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-read-noeof-") as directory:
            work = Path(directory)
            for source, stdin in cases:
                with self.subTest(stdin=stdin, mode="word" if "word" in source else "line"):
                    if HOST:
                        assert_same(self, run_native(source, work, stdin),
                                    67, b"", EOF_MARKER)
                    if GCC and HOST:
                        oracle = run_c(source, work, stdin)
                        assert_same(self, oracle, 67, b"", EOF_MARKER)
                        native = run_native(source, work, stdin)
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_overflow_is_out_of_range_in_both_modes(self):
        cases = (
            (line_program(4), b"abcde\n"),
            (line_program(4), b"abcd\rX\n"),
            (line_program(4), b"abcd\r"),
            (line_program(4, with_eof=False), b"abcde\n"),
            (word_program(4), b"abcde"),
            (word_program(4), b"abcde "),
            (word_program(4, with_eof=False), b"  abcde"),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-read-range-") as directory:
            work = Path(directory)
            for source, stdin in cases:
                with self.subTest(stdin=stdin, mode="word" if "word" in source else "line"):
                    if HOST:
                        assert_same(self, run_native(source, work, stdin),
                                    67, b"", RANGE_MARKER)
                    if GCC and HOST:
                        oracle = run_c(source, work, stdin)
                        assert_same(self, oracle, 67, b"", RANGE_MARKER)
                        native = run_native(source, work, stdin)
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))


class ScopeTests(unittest.TestCase):
    """<read> works in entry code, branches, loops and functions."""

    def test_branch_repeat_for_while_and_function_scopes(self):
        source = program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<if test="1 == 1">'
            '<read into="buf" count="n" mode="word"/>'
            '<print value="n"/><print value="buf" length="n" newline="false"/>'
            '</if>'
            '<repeat times="2">'
            '<read into="buf" count="n" mode="word"/>'
            '<print value="n"/><print value="buf" length="n" newline="false"/>'
            '</repeat>'
            '<for name="i" from="0" to="1">'
            '<read into="buf" count="n" mode="word"/>'
            '<print value="n"/><print value="buf" length="n" newline="false"/>'
            '</for>'
            '<print value="take()"/>'
            '<halt/>',
            functions=(
                '<function name="take" params="" returns="u64">'
                '<let name="fbuf" type="bytes" length="8"/>'
                '<let name="fn" type="u64" value="0"/>'
                '<read into="fbuf" count="fn" mode="line"/>'
                '<return value="fn * 10 + fbuf[0]"/>'
                '</function>'))
        stdin = b"a bb ccc dd ee\nXY\n"
        expected = b"1\na2\nbb3\nccc2\ndd2\nee108\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-scope-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                oracle = run_c(source, work, stdin)
                assert_same(self, oracle, 0, expected, b"")
                native = run_native(source, work, stdin)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_elseif_and_else_branches_also_read(self):
        source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="flag" type="u64" value="2"/>'
            '<if test="flag == 1"><print value="0"/></if>'
            '<elseif test="flag == 2">'
            '<read into="buf" count="n" mode="word"/>'
            '<print value="n"/><print value="buf" length="n" newline="false"/>'
            '</elseif>'
            '<else>'
            '<read into="buf" count="n" mode="word"/>'
            '<print value="9"/>'
            '</else>'
            '<halt/>')
        stdin = b"hi"
        expected = b"2\nhi"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-chain-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                oracle = run_c(source, work, stdin)
                assert_same(self, oracle, 0, expected, b"")
                native = run_native(source, work, stdin)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_kernel_form_onboot_accepts_read_on_the_linux_target(self):
        source = ('<kernel><onboot>'
                  '<let name="buf" type="bytes" length="4"/>'
                  '<let name="n" type="u64" value="0"/>'
                  '<read into="buf" count="n" mode="line"/>'
                  '<print value="n"/><print value="buf" length="n" newline="false"/>'
                  '<halt/></onboot></kernel>')
        stdin = b"ok\n"
        expected = b"2\nok"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-onboot-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                oracle = run_c(source, work, stdin)
                assert_same(self, oracle, 0, expected, b"")
                native = run_native(source, work, stdin)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_read_writes_repeatedly_used_count_and_eof_variables(self):
        """Count/eof may become register homes in the direct backend."""
        source = program(
            '<let name="buf" type="bytes" length="6"/>'
            '<let name="n" type="u64" value="7"/>'
            '<let name="done" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="line" eof="done"/>'
            '<if test="done == false"><print value="n"/></if>'
            '<if test="done"><print value="11"/><else><print value="n + 1"/></else></if>'
            '<print value="n + 2"/>'
            '<print value="buf" length="n" newline="false"/>'
            '<halt/>')
        stdin = b"abc\n"
        expected = b"3\n4\n5\nabc"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-home-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                oracle = run_c(source, work, stdin)
                assert_same(self, oracle, 0, expected, b"")
                native = run_native(source, work, stdin)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))


class RefusalTests(unittest.TestCase):
    """Compile-time diagnostics and the HK211_TARGET kernel/Ring3 refusal."""

    def test_kernel_and_user_refuse_read_with_hk211_target(self):
        # <read> comes first: on kernel/Ring3 a bytes <let> would be refused
        # first, and this test pins that <read> itself is refused by name.
        body = ('<read into="buf" count="n" mode="line"/>'
                '<let name="buf" type="bytes" length="4"/>'
                '<let name="n" type="u64" value="0"/>'
                '<print value="n"/>')
        for target in ("kernel", "user"):
            with self.subTest(target=target):
                if target == "kernel":
                    source = f"<kernel><onboot>{body}<halt/></onboot></kernel>"
                else:
                    source = f"<program><main>{body}<print>ok</print><halt/></main></program>"
                report = diagnostics.check(source, target=target, file="read.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK211_TARGET")
                self.assertIn("<read> is only supported on the Linux target",
                              diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                with self.assertRaisesRegex(CompileError,
                                            "<read> is only supported on the Linux target"):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            "<read> is only supported on the Linux target"):
                    if target == "kernel":
                        native_x86.compile_kernel_source(source)
                    else:
                        native_x86.compile_user_source(source)

    def test_input_bytes_type_points_to_read(self):
        source = program('<input name="x" type="bytes"/><print>ok</print><halt/>')
        report = diagnostics.check(source, target="linux", file="read.html")
        self.assertFalse(report["ok"])
        diagnostic = report["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK202_TYPE")
        self.assertIn("<input> reads one numeric token and cannot read a bytes buffer",
                      diagnostic["message"])
        self.assertIn("<read into=", diagnostic["hint"])
        self.assertIn('mode="line|word|bytes"', diagnostic["hint"])
        for build in (lambda: compile_html(source, target="linux"),
                      lambda: lower(source, target="linux")):
            with self.assertRaisesRegex(CompileError, "cannot read a bytes buffer"):
                build()

    def test_read_declaration_and_mode_refusals(self):
        cases = [
            ("into-undeclared",
             '<let name="n" type="u64" value="0"/>'
             '<read into="buf" count="n" mode="line"/><print value="n"/>',
             "<read> into= names 'buf', which is not declared here",
             "HK202_TYPE"),
            ("into-not-bytes",
             '<let name="n" type="u64" value="0"/>'
             '<read into="n" count="n" mode="line"/><print value="n"/>',
             "<read> into= must name a declared bytes buffer; 'n' is u64, not a bytes buffer",
             "HK202_TYPE"),
            ("count-undeclared",
             '<let name="buf" type="bytes" length="4"/>'
             '<read into="buf" count="n" mode="line"/><print value="buf[0]"/>',
             "<read> count= names 'n', which is not declared here",
             "HK202_TYPE"),
            ("count-not-u64",
             '<let name="buf" type="bytes" length="4"/>'
             '<let name="n" type="u32" value="0"/>'
             '<read into="buf" count="n" mode="line"/><print value="n"/>',
             "<read> count= must name a declared u64 variable; 'n' is u32, not u64",
             "HK202_TYPE"),
            ("count-bool",
             '<let name="buf" type="bytes" length="4"/>'
             '<let name="flag" type="bool" value="false"/>'
             '<read into="buf" count="flag" mode="line"/><print value="buf[0]"/>',
             "<read> count= must name a declared u64 variable; 'flag' is bool, not u64",
             "HK202_TYPE"),
            ("eof-undeclared",
             '<let name="buf" type="bytes" length="4"/>'
             '<let name="n" type="u64" value="0"/>'
             '<read into="buf" count="n" mode="line" eof="done"/>'
             '<print value="n"/>',
             "<read> eof= names 'done', which is not declared here",
             "HK202_TYPE"),
            ("eof-not-bool",
             '<let name="buf" type="bytes" length="4"/>'
             '<let name="n" type="u64" value="0"/>'
             '<read into="buf" count="n" mode="line" eof="n"/>'
             '<print value="n"/>',
             "<read> eof= must name a declared bool variable; 'n' is u64, not bool",
             "HK202_TYPE"),
            ("mode-invalid",
             '<let name="buf" type="bytes" length="4"/>'
             '<let name="n" type="u64" value="0"/>'
             '<read into="buf" count="n" mode="token"/><print value="n"/>',
             '<read> mode must be "line", "word" or "bytes" (got \'token\')',
             "HK202_TYPE"),
            ("mode-missing",
             '<let name="buf" type="bytes" length="4"/>'
             '<let name="n" type="u64" value="0"/>'
             '<read into="buf" count="n"/><print value="n"/>',
             '<read> needs mode="line|word|bytes" or arg="k"',
             "HK102_ATTRS"),
            ("into-expression",
             '<let name="buf" type="bytes" length="4"/>'
             '<let name="n" type="u64" value="0"/>'
             '<read into="buf[0]" count="n" mode="line"/><print value="n"/>',
             "<read> into= must be the plain name of a declared variable (got 'buf[0]')",
             "HK202_TYPE"),
            ("unknown-attribute",
             '<let name="buf" type="bytes" length="4"/>'
             '<let name="n" type="u64" value="0"/>'
             '<read into="buf" count="n" mode="line" limit="4"/>'
             '<print value="n"/>',
             "invalid attributes on <read>; unknown=['limit'], missing=[]",
             "HK102_ATTRS"),
        ]
        for name, body, fragment, code in cases:
            source = program(body + "<halt/>")
            with self.subTest(case=name):
                report = diagnostics.check(source, target="linux", file="read.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], code, diagnostic)
                self.assertIn(fragment, diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                for build in (lambda: lower(source, target="linux"),
                              lambda: compile_html(source, target="linux")):
                    with self.assertRaisesRegex(CompileError, re.escape(fragment)):
                        build()


class BytesLiteralTests(unittest.TestCase):
    """A literal bytes store is 0..255; runtime values keep low-8-bit wrapping."""

    def test_literal_300_and_256_are_compile_errors(self):
        for literal in ("300", "256", "-1"):
            source = program('<let name="b" type="bytes" length="4"/>'
                             f'<store name="b" index="0" value="{literal}"/>'
                             "<print>ok</print><halt/>")
            with self.subTest(literal=literal):
                report = diagnostics.check(source, target="linux", file="bytes.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
                self.assertIn("bytes store literal value must be in 0..255",
                              diagnostic["message"])
                self.assertTrue(diagnostic["hint"])
                for build in (lambda: compile_html(source, target="linux"),
                              lambda: lower(source, target="linux")):
                    with self.assertRaisesRegex(
                            CompileError, "bytes store literal value must be in 0..255"):
                        build()

    def test_runtime_computed_values_wrap_mod_256_identically(self):
        source = program(
            '<let name="b" type="bytes" length="4"/>'
            '<let name="v" type="u64" value="256"/>'
            '<store name="b" index="0" value="v"/>'
            '<let name="w" type="u64" value="511"/>'
            '<store name="b" index="1" value="w"/>'
            '<store name="b" index="2" value="v + 300"/>'
            '<store name="b" index="3" value="255"/>'
            '<print value="b[0]"/><print value="b[1]"/>'
            '<print value="b[2]"/><print value="b[3]"/>'
            '<print value="b" length="4" newline="false"/>'
            "<halt/>")
        expected = b"0\n255\n44\n255\n\x00\xff\x2c\xff"
        with tempfile.TemporaryDirectory(prefix="htmlk-bytes-wrap-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work), 0, expected, b"")
            if GCC and HOST:
                oracle = run_c(source, work)
                assert_same(self, oracle, 0, expected, b"")
                native = run_native(source, work)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_ir_carries_read_with_typed_targets(self):
        source = program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="done" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="line" eof="done"/>'
            '<print value="n"/><halt/>')
        ir = lower(source, target="linux")
        reads = [statement for statement in ir.statements()
                 if isinstance(statement, ReadIR)]
        self.assertEqual(len(reads), 1)
        read = reads[0]
        self.assertIsInstance(read.buffer.type, BytesType)
        self.assertEqual(read.buffer.type.length, 8)
        self.assertEqual(read.count.type, Type.U64)
        self.assertEqual(read.mode, "line")
        self.assertIsNotNone(read.eof)
        self.assertEqual(read.eof.type, Type.BOOL)
        self.assertTrue(diagnostics.check(source, target="linux", file="r.html")["ok"])


if __name__ == "__main__":
    unittest.main()
