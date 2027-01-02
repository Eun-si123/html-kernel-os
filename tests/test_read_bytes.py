"""Linux target: <read mode="bytes"> raw chunks and opt-in truncated="cut" lines.

``<read into="buf" count="n" mode="bytes" want="limit" eof="done"/>`` copies up
to ``want`` raw stdin bytes unchanged (0x00, LF, CR and 0x80..0xFF included);
without ``want`` the limit is the buffer capacity. ``want`` greater than the
runtime capacity exits 67 with ``HTMLK_INPUT_ERROR: OUT_OF_RANGE`` before
consuming stdin; ``want = 0`` reads nothing and reports eof=false; EOF before
any byte is done=true with ``eof=`` or the exit-67 EOF failure; a partial read
returns count < want with eof=false and the next read starts at EOF.

``<read into="buf" count="n" mode="line" truncated="cut"/>`` is opt-in: a line
longer than the capacity fills the buffer to capacity, sets ``cut=true`` and
discards the rest of the line through its LF/CRLF/EOF so the next read starts
on the next line. A line of exactly capacity bytes followed by LF/CRLF/EOF is
not truncated. Without ``truncated=`` an over-capacity line still exits 67
with ``HTMLK_INPUT_ERROR: OUT_OF_RANGE``.

Every outcome must be byte-identical between generated C (GCC) and the direct
x86-64 backend (N2). GCC-dependent differential cases skip honestly when no
host gcc exists; the direct N2 execution cases run on any x86-64 Linux host.
"""
from __future__ import annotations

import hashlib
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
from compiler.ir import ReadIR, lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402

EXAMPLES = ROOT / "examples"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
EOF_MARKER = b"HTMLK_INPUT_ERROR: EOF\n"
RANGE_MARKER = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
# Pinned from f3a2b5f before the bytes/truncated helpers existed: a legacy
# mode="line" program must still emit the identical native image.
LEGACY_LINE_HASH = "708f6ed93620960f7a9556200f226bd2e440925ab31fe388c8d0a212326eee96"


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=30, check=False)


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
                          timeout=30, check=False)


def assert_same(test: unittest.TestCase, observed: subprocess.CompletedProcess,
                expected_code: int, expected_stdout: bytes, expected_stderr: bytes) -> None:
    test.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                     (expected_code, expected_stdout, expected_stderr))


def assert_parity(test: unittest.TestCase, source: str, work: Path,
                  stdin: bytes = b"") -> None:
    native = run_native(source, work, stdin)
    oracle = run_c(source, work, stdin)
    test.assertEqual((native.returncode, native.stdout, native.stderr),
                     (oracle.returncode, oracle.stdout, oracle.stderr))


def bytes_program(capacity: int, *, want: int | None = None,
                  with_eof: bool = True, reads: int = 1) -> str:
    """``reads`` sequential mode="bytes" reads, each printing n, eof flag, raw."""
    declarations = (f'<let name="buf" type="bytes" length="{capacity}"/>'
                    '<let name="n" type="u64" value="0"/>'
                    '<let name="eof" type="bool" value="false"/>')
    if want is not None:
        declarations += f'<let name="want" type="u64" value="{want}"/>'
    want_attr = ' want="want"' if want is not None else ""
    eof_attr = ' eof="eof"' if with_eof else ""
    body = declarations
    for _ in range(reads):
        body += (f'<read into="buf" count="n" mode="bytes"{want_attr}{eof_attr}/>'
                 '<print value="n"/>'
                 '<if test="eof"><print value="1"/><else><print value="0"/></else></if>'
                 '<print value="buf" length="n" newline="false"/>'
                 '<print>|</print>')
    return program(body + "<halt/>")


def bytes_expected(read_results: list[tuple[int, bool, bytes]]) -> bytes:
    out = b""
    for count, eof, raw in read_results:
        out += f"{count}\n{1 if eof else 0}\n".encode() + raw + b"|\n"
    return out


def trunc_loop_program(capacity: int) -> str:
    """Read lines with truncated="cut" until EOF; print n, cut, raw per line."""
    return program(
        f'<let name="buf" type="bytes" length="{capacity}"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="eof" type="bool" value="false"/>'
        '<let name="cut" type="bool" value="false"/>'
        '<while test="eof == false">'
        '<read into="buf" count="n" mode="line" eof="eof" truncated="cut"/>'
        '<if test="eof == false">'
        '<print value="n"/>'
        '<if test="cut"><print value="1"/><else><print value="0"/></else></if>'
        '<print value="buf" length="n" newline="false"/><print>|</print>'
        '</if></while>'
        "<print>END</print><halt/>")


def trunc_expected(lines: list[tuple[int, bool, bytes]]) -> bytes:
    out = b""
    for count, cut, raw in lines:
        out += f"{count}\n{1 if cut else 0}\n".encode() + raw + b"|\n"
    return out + b"END\n"


class ParserAndTypeTests(unittest.TestCase):
    """Accepts the new combinations and fails closed on every illegal one."""

    def accepts(self, body: str) -> None:
        source = program(body + '<print value="n"/><halt/>')
        report = diagnostics.check(source, target="linux", file="read.html")
        self.assertTrue(report["ok"], report)
        compile_html(source, target="linux")
        lower(source, target="linux")

    def test_bytes_and_truncated_combinations_are_accepted(self):
        base = ('<let name="buf" type="bytes" length="8"/>'
                '<let name="n" type="u64" value="0"/>')
        cases = [
            '<read into="buf" count="n" mode="bytes"/>',
            '<let name="w" type="u64" value="4"/>'
            '<read into="buf" count="n" mode="bytes" want="w"/>',
            '<let name="d" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="bytes" eof="d"/>',
            '<let name="w" type="u64" value="4"/>'
            '<let name="d" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="bytes" want="w" eof="d"/>',
            '<let name="cut" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="line" truncated="cut"/>',
            '<let name="d" type="bool" value="false"/>'
            '<let name="cut" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="line" eof="d" truncated="cut"/>',
        ]
        for element in cases:
            with self.subTest(element=element):
                self.accepts(base + element)

    def test_ir_carries_want_and_truncated_bindings(self):
        source = program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="w" type="u64" value="3"/>'
            '<let name="d" type="bool" value="false"/>'
            '<let name="cut" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="bytes" want="w" eof="d"/>'
            '<read into="buf" count="n" mode="line" eof="d" truncated="cut"/>'
            '<print value="n"/><halt/>')
        ir = lower(source, target="linux")
        reads = [node for node in ir.statements() if isinstance(node, ReadIR)]
        self.assertEqual(len(reads), 2)
        first, second = reads
        self.assertEqual(first.mode, "bytes")
        self.assertIsNotNone(first.want)
        self.assertEqual(first.want.name, "w")
        self.assertEqual(first.eof.name, "d")
        self.assertIsNone(first.truncated)
        self.assertEqual(second.mode, "line")
        self.assertIsNone(second.want)
        self.assertIsNotNone(second.truncated)
        self.assertEqual(second.truncated.name, "cut")
        self.assertEqual(second.eof.name, "d")

    def test_illegal_combinations_are_rejected(self):
        prelude = ('<let name="buf" type="bytes" length="8"/>'
                   '<let name="n" type="u64" value="0"/>'
                   '<let name="w" type="u64" value="4"/>'
                   '<let name="d" type="bool" value="false"/>'
                   '<let name="cut" type="bool" value="false"/>')
        cases = [
            ("bytes-truncated",
             '<read into="buf" count="n" mode="bytes" truncated="cut"/>'
             '<print value="n"/>',
             '<read> truncated= is only valid with mode="line"', "HK102_ATTRS"),
            ("word-truncated",
             '<read into="buf" count="n" mode="word" truncated="cut"/>'
             '<print value="n"/>',
             '<read> truncated= is only valid with mode="line"', "HK102_ATTRS"),
            ("line-want",
             '<read into="buf" count="n" mode="line" want="w"/>'
             '<print value="n"/>',
             '<read> want= is only valid with mode="bytes"', "HK102_ATTRS"),
            ("word-want",
             '<read into="buf" count="n" mode="word" want="w"/>'
             '<print value="n"/>',
             '<read> want= is only valid with mode="bytes"', "HK102_ATTRS"),
            ("arg-want",
             '<read into="buf" count="n" arg="1" want="w"/>'
             '<print value="n"/>',
             '<read> arg= reads argv[k] directly and cannot be combined with want=',
             "HK102_ATTRS"),
            ("arg-truncated",
             '<read into="buf" count="n" arg="1" truncated="cut"/>'
             '<print value="n"/>',
             '<read> arg= reads argv[k] directly and cannot be combined with truncated=',
             "HK102_ATTRS"),
            ("mode-raw",
             '<read into="buf" count="n" mode="raw"/><print value="n"/>',
             '<read> mode must be "line", "word" or "bytes" (got \'raw\')',
             "HK202_TYPE"),
            ("want-expression",
             '<read into="buf" count="n" mode="bytes" want="w + 1"/>'
             '<print value="n"/>',
             "<read> want= must be the plain name of a declared variable (got 'w + 1')",
             "HK202_TYPE"),
            ("want-bool-literal",
             '<read into="buf" count="n" mode="bytes" want="true"/>'
             '<print value="n"/>',
             "<read> want= must be the plain name of a declared variable (got 'true')",
             "HK202_TYPE"),
            ("want-keyword",
             '<read into="buf" count="n" mode="bytes" want="for"/>'
             '<print value="n"/>',
             "<read> want= must be the plain name of a declared variable (got 'for')",
             "HK202_TYPE"),
            ("want-undeclared",
             '<read into="buf" count="n" mode="bytes" want="missing"/>'
             '<print value="n"/>',
             "<read> want= names 'missing', which is not declared here",
             "HK202_TYPE"),
            ("want-u32",
             '<let name="small" type="u32" value="0"/>'
             '<read into="buf" count="n" mode="bytes" want="small"/>'
             '<print value="n"/>',
             "<read> want= must name a declared u64 variable; 'small' is u32, not u64",
             "HK202_TYPE"),
            ("want-bool",
             '<read into="buf" count="n" mode="bytes" want="d"/>'
             '<print value="n"/>',
             "<read> want= must name a declared u64 variable; 'd' is bool, not u64",
             "HK202_TYPE"),
            ("truncated-undeclared",
             '<read into="buf" count="n" mode="line" truncated="missing"/>'
             '<print value="n"/>',
             "<read> truncated= names 'missing', which is not declared here",
             "HK202_TYPE"),
            ("truncated-u64",
             '<let name="num" type="u64" value="0"/>'
             '<read into="buf" count="n" mode="line" truncated="num"/>'
             '<print value="n"/>',
             "<read> truncated= must name a declared bool variable; 'num' is u64, not bool",
             "HK202_TYPE"),
            ("truncated-expression",
             '<read into="buf" count="n" mode="line" truncated="cut or d"/>'
             '<print value="n"/>',
             "<read> truncated= must be the plain name of a declared variable "
             "(got 'cut or d')",
             "HK202_TYPE"),
            ("want-count-alias",
             '<read into="buf" count="w" mode="bytes" want="w"/>'
             '<print value="n"/>',
             "<read> want= and count= cannot name the same variable 'w'",
             "HK102_ATTRS"),
            ("eof-truncated-alias",
             '<read into="buf" count="n" mode="line" eof="cut" truncated="cut"/>'
             '<print value="n"/>',
             "<read> eof= and truncated= cannot name the same variable 'cut'",
             "HK102_ATTRS"),
            ("mode-missing",
             '<read into="buf" count="n" want="w"/><print value="n"/>',
             '<read> needs mode="line|word|bytes" or arg="k"', "HK102_ATTRS"),
        ]
        for name, element, fragment, code in cases:
            source = program(prelude + element + "<halt/>")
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

    def test_user_and_kernel_targets_refuse_bytes_and_truncated_by_name(self):
        elements = (
            '<read into="buf" count="n" mode="bytes" want="w"/>',
            '<read into="buf" count="n" mode="line" truncated="cut"/>',
        )
        for element in elements:
            body = (element
                    + '<let name="buf" type="bytes" length="4"/>'
                    '<let name="n" type="u64" value="0"/>'
                    '<let name="w" type="u64" value="2"/>'
                    '<let name="cut" type="bool" value="false"/>'
                    '<print value="n"/>')
            for target in ("kernel", "user"):
                with self.subTest(element=element, target=target):
                    if target == "kernel":
                        source = f"<kernel><onboot>{body}<halt/></onboot></kernel>"
                    else:
                        source = f"<program><main>{body}<halt/></main></program>"
                    report = diagnostics.check(source, target=target, file="read.html")
                    self.assertFalse(report["ok"])
                    diagnostic = report["diagnostics"][0]
                    self.assertEqual(diagnostic["code"], "HK211_TARGET")
                    self.assertIn("<read> is only supported on the Linux target",
                                  diagnostic["message"])
                    with self.assertRaisesRegex(
                            CompileError, "<read> is only supported on the Linux target"):
                        compile_html(source, target=target)


class BytesModeTests(unittest.TestCase):
    """mode="bytes": raw bytes, want limits, EOF rules, dynamic capacity."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_raw_binary_bytes_and_eof_sequence_on_direct_backend(self):
        source = bytes_program(8, reads=2)
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-") as directory:
            work = Path(directory)
            cases = (
                (b"\x00\x0a\x0d\x80\xff\x01", bytes_expected(
                    [(6, False, b"\x00\x0a\x0d\x80\xff\x01"), (0, True, b"")])),
                (b"\x00\x0a\x0d\x80\xff", bytes_expected(
                    [(5, False, b"\x00\x0a\x0d\x80\xff"), (0, True, b"")])),
                (b"", bytes_expected([(0, True, b""), (0, True, b"")])),
                (b"abcdefghij", bytes_expected(
                    [(8, False, b"abcdefgh"), (2, False, b"ij")])),
            )
            for stdin, expected in cases:
                with self.subTest(stdin=stdin):
                    assert_same(self, run_native(source, work, stdin), 0, expected, b"")

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_c_and_native_agree_on_raw_and_capacity_limit_bytes(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-diff-") as directory:
            work = Path(directory)
            for capacity, reads in ((6, 2), (8, 2)):
                source = bytes_program(capacity, reads=reads)
                for stdin in (b"\x00\x0a\x0d\x80\xff\x01\x02\x03", b"\x00\x0a",
                              b"", b"abcdefghij"):
                    with self.subTest(capacity=capacity, stdin=stdin):
                        assert_parity(self, source, work, stdin)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_want_limits_and_partial_eof(self):
        source = bytes_program(16, want=3, reads=4)
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-want-") as directory:
            work = Path(directory)
            stdin = b"\x00\x0a\x0d\x80\xff"
            expected = bytes_expected([
                (3, False, b"\x00\x0a\x0d"),
                (2, False, b"\x80\xff"),
                (0, True, b""),
                (0, True, b""),
            ])
            assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC:
                oracle = run_c(source, work, stdin)
                assert_same(self, oracle, 0, expected, b"")
                native = run_native(source, work, stdin)
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_want_reads_do_not_consume_beyond_the_limit(self):
        source = bytes_program(16, want=3, reads=4)
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-want-diff-") as directory:
            work = Path(directory)
            for stdin in (b"\x00\x0a\x0d\x80\xff", b"abcdef", b"ab"):
                with self.subTest(stdin=stdin):
                    assert_parity(self, source, work, stdin)

    def test_want_zero_reads_nothing_and_keeps_eof_false(self):
        source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="9"/>'
            '<let name="eof" type="bool" value="true"/>'
            '<let name="zero" type="u64" value="0"/>'
            '<read into="buf" count="n" mode="bytes" want="zero" eof="eof"/>'
            '<print value="n"/>'
            '<if test="eof"><print value="1"/><else><print value="0"/></else></if>'
            '<let name="one" type="u64" value="1"/>'
            '<read into="buf" count="n" mode="bytes" want="one" eof="eof"/>'
            '<print value="n"/><print value="buf" length="n" newline="false"/>'
            '<halt/>')
        expected = b"0\n0\n1\nZ"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-zero-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, b"Z"), 0, expected, b"")
            if GCC and HOST:
                oracle = run_c(source, work, b"Z")
                assert_same(self, oracle, 0, expected, b"")
                native = run_native(source, work, b"Z")
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_want_greater_than_capacity_fails_before_consuming_stdin(self):
        source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="want" type="u64" value="5"/>'
            '<let name="d" type="bool" value="false"/>'
            '<print value="7"/>'
            '<read into="buf" count="n" mode="bytes" want="want" eof="d"/>'
            '<print value="n"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-over-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, b"hello"), 67, b"7\n", RANGE_MARKER)
            if GCC and HOST:
                oracle = run_c(source, work, b"hello")
                assert_same(self, oracle, 67, b"7\n", RANGE_MARKER)
                native = run_native(source, work, b"hello")
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_want_equal_to_capacity_succeeds(self):
        source = bytes_program(4, want=4, reads=1)
        expected = bytes_expected([(4, False, b"abcd")])
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-eq-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, b"abcd"), 0, expected, b"")
            if GCC and HOST:
                assert_same(self, run_c(source, work, b"abcd"), 0, expected, b"")
                assert_parity(self, source, work, b"abcd")

    def test_immediate_eof_without_eof_flag_is_exit_67(self):
        source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="0"/>'
            '<read into="buf" count="n" mode="bytes"/>'
            '<print value="n"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-eof-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, b""), 67, b"", EOF_MARKER)
                assert_same(self, run_native(source, work, b"ab"), 0, b"2\n", b"")
            if GCC and HOST:
                assert_same(self, run_c(source, work, b""), 67, b"", EOF_MARKER)
                assert_same(self, run_c(source, work, b"ab"), 0, b"2\n", b"")
                assert_parity(self, source, work, b"")

    def test_bytes_left_after_count_are_untouched(self):
        source = program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="w" type="u64" value="3"/>'
            '<read into="buf" count="n" mode="bytes" want="w"/>'
            '<print value="buf[3]"/><print value="buf[7]"/>'
            '<let name="one" type="u64" value="1"/>'
            '<read into="buf" count="n" mode="bytes" want="one"/>'
            '<print value="n"/><print value="buf[0]"/><print value="buf[1]"/><print value="buf[3]"/>'
            '<halt/>')
        expected = b"0\n0\n1\n90\n66\n0\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-tail-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, b"ABCZ"), 0, expected, b"")
            if GCC and HOST:
                assert_same(self, run_c(source, work, b"ABCZ"), 0, expected, b"")
                assert_parity(self, source, work, b"ABCZ")

    def test_bytes_ref_parameter_uses_the_runtime_capacity(self):
        functions = (
            '<function name="take" params="buf:bytes,want:u64" returns="u64">'
            '<let name="n" type="u64" value="0"/>'
            '<read into="buf" count="n" mode="bytes" want="want"/>'
            '<return value="n"/>'
            '</function>')
        source = program(
            '<let name="b" type="bytes" length="3"/>'
            '<let name="w" type="u64" value="2"/>'
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take(b, w)"/>'
            '<print value="r"/><print value="b" length="r" newline="false"/>'
            '<halt/>', functions)
        expected = b"2\nAB"
        over_source = program(
            '<let name="b" type="bytes" length="3"/>'
            '<let name="w" type="u64" value="4"/>'
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take(b, w)"/>'
            '<print value="r"/><halt/>', functions)
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-ref-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, b"ABCDEF"), 0, expected, b"")
                assert_same(self, run_native(over_source, work, b"ABCDEF"),
                            67, b"", RANGE_MARKER)
            if GCC and HOST:
                assert_same(self, run_c(source, work, b"ABCDEF"), 0, expected, b"")
                assert_same(self, run_c(over_source, work, b"ABCDEF"),
                            67, b"", RANGE_MARKER)
                assert_parity(self, source, work, b"ABCDEF")
                assert_parity(self, over_source, work, b"ABCDEF")

    def test_loop_and_branch_scopes_reuse_count_and_eof(self):
        source = program(
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<let name="want" type="u64" value="5"/>'
            '<while test="eof == false">'
            '<read into="buf" count="n" mode="bytes" want="want" eof="eof"/>'
            '<if test="eof == false">'
            '<print value="n"/><print value="buf" length="n" newline="false"/><print>|</print>'
            '</if></while>'
            '<print>END</print><halt/>')
        stdin = bytes(range(0, 12))
        expected = (b"5\n" + bytes(range(0, 5)) + b"|\n"
                    + b"5\n" + bytes(range(5, 10)) + b"|\n"
                    + b"2\n" + bytes(range(10, 12)) + b"|\n"
                    + b"END\n")
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-loop-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                assert_same(self, run_c(source, work, stdin), 0, expected, b"")
                assert_parity(self, source, work, stdin)

    def test_large_input_across_the_64kib_refill_boundary(self):
        source = program(
            '<let name="buf" type="bytes" length="65536"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="want" type="u64" value="65536"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<while test="eof == false">'
            '<read into="buf" count="n" mode="bytes" want="want" eof="eof"/>'
            '<print value="n"/>'
            '</while><halt/>')
        stdin = bytes(range(256)) * 600  # 153,600 bytes: two full buffers + rest
        expected = b"65536\n65536\n22528\n0\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-bytes-big-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                assert_same(self, run_c(source, work, stdin), 0, expected, b"")
                assert_parity(self, source, work, stdin)


class CoalescedWantTests(unittest.TestCase):
    """<read want="..."> reads a Binding, so parameter coalescing must count it.

    A function whose first statement copies a parameter (``<let name="v"
    value="w"/>``) is coalesced only when the parameter is read exactly once.
    A ``want="w"`` read is not an ExprIR, so ``_variable_reads`` used to miss
    it and the parameter's home was never loaded with its argument register:
    an uninitialised register then became the want limit.
    """

    LOCALBUF_FUNCTION = (
        '<function name="take" params="w:u64" returns="u64">'
        '<let name="v" value="w"/>'
        '<let name="buf" type="bytes" length="8"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="eof" type="bool" value="false"/>'
        '<read into="buf" count="n" mode="bytes" want="w"/>'
        '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
        '<return value="v + n"/>'
        '</function>')

    REF_FUNCTION = (
        '<function name="take" params="buff:bytes,w:u64" returns="u64">'
        '<let name="v" value="w"/>'
        '<let name="n" type="u64" value="0"/>'
        '<let name="eof" type="bool" value="false"/>'
        '<read into="buff" count="n" mode="bytes" want="w" eof="eof"/>'
        '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
        '<return value="v + n"/>'
        '</function>')

    def assert_cases(self, source: str, cases) -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-read-want-coalesce-") as directory:
            work = Path(directory)
            for stdin, code, stdout, stderr in cases:
                with self.subTest(stdin=stdin):
                    if HOST:
                        assert_same(self, run_native(source, work, stdin),
                                    code, stdout, stderr)
                    if GCC and HOST:
                        assert_same(self, run_c(source, work, stdin),
                                    code, stdout, stderr)
                        assert_parity(self, source, work, stdin)

    def test_local_buffer_reproducer_matches_c(self):
        source = program(
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take(4)"/>'
            '<print value="r"/><halt/>', self.LOCALBUF_FUNCTION)
        self.assert_cases(source, (
            (b"ABCD", 0, b"16\n", b""),
            (b"AB", 0, b"14\n", b""),
            (b"", 67, b"", EOF_MARKER),
        ))

    def test_bytes_ref_parameter_reproducer_matches_c(self):
        source = program(
            '<let name="b" type="bytes" length="8"/>'
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take(b, 4)"/>'
            '<print value="r"/><halt/>', self.REF_FUNCTION)
        over_capacity = program(
            '<let name="b" type="bytes" length="8"/>'
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take(b, 9)"/>'
            '<print value="r"/><halt/>', self.REF_FUNCTION)
        self.assert_cases(source, (
            (b"ABCD", 0, b"16\n", b""),
            (b"", 0, b"12\n", b""),
        ))
        # want= 9 > capacity 8 must fail before consuming stdin, not read 0.
        self.assert_cases(over_capacity, (
            (b"ABCDEFGHI", 67, b"", RANGE_MARKER),
        ))

    def test_want_parameter_in_other_argument_slots_matches_c(self):
        third_argument = program(
            '<let name="b" type="bytes" length="8"/>'
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take(b, 1, 4)"/>'
            '<print value="r"/><halt/>',
            '<function name="take" params="buff:bytes,a:u64,w:u64" returns="u64">'
            '<let name="v" value="w"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<read into="buff" count="n" mode="bytes" want="w" eof="eof"/>'
            '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
            '<return value="v + n + a"/>'
            '</function>')
        second_scalar = program(
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take(9, 4)"/>'
            '<print value="r"/><halt/>',
            '<function name="take" params="a:u64,w:u64" returns="u64">'
            '<let name="v" value="w"/>'
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="bytes" want="w" eof="eof"/>'
            '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
            '<return value="v + n + a"/>'
            '</function>')
        self.assert_cases(third_argument, ((b"ABCD", 0, b"17\n", b""),))
        self.assert_cases(second_scalar, ((b"ABCD", 0, b"25\n", b""),))

    def test_let_before_or_after_the_read_matches_c(self):
        let_not_leading = program(
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take(4)"/>'
            '<print value="r"/><halt/>',
            '<function name="take" params="w:u64" returns="u64">'
            '<let name="lim" type="u64" value="4"/>'
            '<let name="v" value="w"/>'
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="bytes" want="w" eof="eof"/>'
            '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
            '<return value="v + n + lim"/>'
            '</function>')
        let_after_read = program(
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take(4)"/>'
            '<print value="r"/><halt/>',
            '<function name="take" params="w:u64" returns="u64">'
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="bytes" want="w" eof="eof"/>'
            '<let name="v" value="w"/>'
            '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
            '<return value="v + n"/>'
            '</function>')
        self.assert_cases(let_not_leading, ((b"ABCD", 0, b"20\n", b""),))
        self.assert_cases(let_after_read, ((b"ABCD", 0, b"16\n", b""),))

    def test_valid_coalescing_with_want_of_another_binding_still_matches_c(self):
        source = program(
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take(7)"/>'
            '<print value="r"/><halt/>',
            '<function name="take" params="w:u64" returns="u64">'
            '<let name="v" value="w"/>'
            '<let name="lim" type="u64" value="4"/>'
            '<let name="buf" type="bytes" length="8"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="bytes" want="lim" eof="eof"/>'
            '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
            '<return value="v + n"/>'
            '</function>')
        self.assert_cases(source, ((b"ABCD", 0, b"19\n", b""),))

    def test_want_read_inside_a_loop_is_counted(self):
        source = program(
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="take_loop(3)"/>'
            '<print value="r"/><halt/>',
            '<function name="take_loop" params="w:u64" returns="u64">'
            '<let name="v" value="w"/>'
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<while test="eof == false">'
            '<read into="buf" count="n" mode="bytes" want="w" eof="eof"/>'
            '<set name="v" value="v + n"/>'
            '</while>'
            '<return value="v"/>'
            '</function>')
        self.assert_cases(source, (
            (b"ABCD", 0, b"7\n", b""),
            (b"ABCDEFGH", 0, b"11\n", b""),
            (b"", 0, b"3\n", b""),
        ))


class ReadBindingBookkeepingTests(unittest.TestCase):
    """ReadIR count/eof/truncated writes stay visible to loop analyses.

    ``<read count="p">`` overwrites p with a runtime byte count. Loop-step
    and halving-search proofs may only assume a binding still holds its
    ``<let>`` expression while nothing else writes it; missing that write let
    the optimizer drop a ``max=`` guard and disagree with the C oracle.
    """

    assert_cases = CoalescedWantTests.assert_cases

    def test_read_count_write_does_not_become_a_loop_counter_step(self):
        # <let p = i + 1> must not be resolved into the loop's advance as if it
        # were never overwritten: <read count="p"> writes p at runtime, so i
        # jumps to the read count. Counting that write keeps the loop's max=
        # guard, matching the C oracle; missing it dropped the guard.
        source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="one" type="u64" value="1"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="10">'
            '<let name="p" type="u64" value="i + 1"/>'
            '<read into="buf" count="p" mode="bytes" want="one" eof="eof"/>'
            '<set name="i" value="p"/>'
            '</while>'
            '<print value="i"/><halt/>')
        self.assert_cases(source, (
            (b"X" * 32, 0, b"1\n", b""),
            (b"", 0, b"0\n", b""),
        ))

    def test_read_count_write_to_midpoint_keeps_the_max_guard(self):
        # A binary-search-shaped loop whose mid is overwritten by <read
        # count="mid"> is not a halving search any more. The read returns 1
        # while input remains, so lo stays 0 and hi stays 1; without the max=
        # guard the loop drains all input before reporting, while the C oracle
        # stops after max=10. Counting the ReadIR write restores parity.
        source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="one" type="u64" value="1"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<let name="lo" type="u64" value="0"/>'
            '<let name="hi" type="u64" value="100"/>'
            '<while test="lo &lt; hi" max="10">'
            '<let name="mid" type="u64" value="lo + (hi - lo) / 2"/>'
            '<read into="buf" count="mid" mode="bytes" want="one" eof="eof"/>'
            '<if test="eof"><set name="lo" value="mid + 1"/>'
            '<else><set name="hi" value="mid"/></else></if>'
            '</while>'
            '<print value="lo"/><print value="hi"/><halt/>')
        self.assert_cases(source, (
            (b"X" * 100, 0, b"0\n1\n", b""),
        ))


class TruncatedLineTests(unittest.TestCase):
    """mode="line" truncated="cut": cut over-capacity lines, keep line sync."""

    def test_exact_capacity_over_capacity_crlf_and_continuity(self):
        source = trunc_loop_program(4)
        cases = (
            (b"abcd\nefghij\nkl\n",
             trunc_expected([(4, False, b"abcd"), (4, True, b"efgh"), (2, False, b"kl")])),
            (b"abcd\r\nefghij\r\nkl\r\n",
             trunc_expected([(4, False, b"abcd"), (4, True, b"efgh"), (2, False, b"kl")])),
            (b"abcd\rX\nnext\n",
             trunc_expected([(4, True, b"abcd"), (4, False, b"next")])),
            (b"abc\rX\nY\n",
             trunc_expected([(4, True, b"abc\r"), (1, False, b"Y")])),
            (b"abcd", trunc_expected([(4, False, b"abcd")])),
            (b"abcd\n", trunc_expected([(4, False, b"abcd")])),
            (b"abcde", trunc_expected([(4, True, b"abcd")])),
            (b"abcd\r", trunc_expected([(4, True, b"abcd")])),
            (b"abcd\r\n", trunc_expected([(4, False, b"abcd")])),
            (b"\n\n", trunc_expected([(0, False, b""), (0, False, b"")])),
            (b"", b"END\n"),
            # 0x80..0xFF and NUL are ordinary content bytes, stored unchanged.
            (b"ab\x00\xff\nefghij\n",
             trunc_expected([(4, False, b"ab\x00\xff"), (4, True, b"efgh")])),
            # A cut line resets its flag on the following normal and empty lines.
            (b"abcdefgh\nxy\n\n",
             trunc_expected([(4, True, b"abcd"), (2, False, b"xy"), (0, False, b"")])),
        )
        with tempfile.TemporaryDirectory(prefix="htmlk-read-trunc-") as directory:
            work = Path(directory)
            for stdin, expected in cases:
                with self.subTest(stdin=stdin):
                    if HOST:
                        assert_same(self, run_native(source, work, stdin), 0, expected, b"")
                    if GCC and HOST:
                        oracle = run_c(source, work, stdin)
                        assert_same(self, oracle, 0, expected, b"")
                        native = run_native(source, work, stdin)
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_truncated_flag_is_updated_on_every_read(self):
        source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<let name="cut" type="bool" value="true"/>'
            '<read into="buf" count="n" mode="line" eof="eof" truncated="cut"/>'
            '<print value="n"/>'
            '<if test="cut"><print value="1"/><else><print value="0"/></else></if>'
            '<read into="buf" count="n" mode="line" eof="eof" truncated="cut"/>'
            '<print value="n"/>'
            '<if test="cut"><print value="1"/><else><print value="0"/></else></if>'
            '<read into="buf" count="n" mode="line" eof="eof" truncated="cut"/>'
            '<print value="n"/>'
            '<if test="cut"><print value="1"/><else><print value="0"/></else></if>'
            '<if test="eof"><print>EOF1</print><else><print>EOF0</print></else></if>'
            '<halt/>')
        expected = b"4\n1\n2\n0\n0\n0\nEOF1\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-trunc-flag-") as directory:
            work = Path(directory)
            stdin = b"abcdef\nxy\n"
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                assert_same(self, run_c(source, work, stdin), 0, expected, b"")
                assert_parity(self, source, work, stdin)

    def test_immediate_eof_with_truncated_reports_done_or_exits_67(self):
        with_eof = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="9"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<let name="cut" type="bool" value="true"/>'
            '<read into="buf" count="n" mode="line" eof="eof" truncated="cut"/>'
            '<print value="n"/>'
            '<if test="eof"><print value="1"/><else><print value="0"/></else></if>'
            '<if test="cut"><print value="1"/><else><print value="0"/></else></if>'
            '<halt/>')
        without_eof = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="9"/>'
            '<let name="cut" type="bool" value="true"/>'
            '<read into="buf" count="n" mode="line" truncated="cut"/>'
            '<print value="n"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-read-trunc-eof-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(with_eof, work, b""), 0, b"0\n1\n0\n", b"")
                assert_same(self, run_native(without_eof, work, b""), 67, b"", EOF_MARKER)
            if GCC and HOST:
                assert_same(self, run_c(with_eof, work, b""), 0, b"0\n1\n0\n", b"")
                assert_same(self, run_c(without_eof, work, b""), 67, b"", EOF_MARKER)
                assert_parity(self, without_eof, work, b"")

    def test_line_without_truncated_still_fails_on_over_capacity(self):
        source = program(
            '<let name="buf" type="bytes" length="4"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="line" eof="eof"/>'
            '<print value="n"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-read-trunc-legacy-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, b"abcde\n"), 67, b"", RANGE_MARKER)
                assert_same(self, run_native(source, work, b"abcd\n"), 0, b"4\n", b"")
            if GCC and HOST:
                assert_same(self, run_c(source, work, b"abcde\n"), 67, b"", RANGE_MARKER)
                assert_same(self, run_c(source, work, b"abcd\n"), 0, b"4\n", b"")

    def test_truncated_line_in_a_bytes_ref_function(self):
        functions = (
            '<function name="read_cut" params="buf:bytes" returns="u64">'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<let name="cut" type="bool" value="false"/>'
            '<read into="buf" count="n" mode="line" eof="eof" truncated="cut"/>'
            '<if test="cut"><return value="n + 1000"/></if>'
            '<return value="n"/>'
            '</function>')
        source = program(
            '<let name="b" type="bytes" length="4"/>'
            '<let name="r" type="u64" value="0"/>'
            '<set name="r" value="read_cut(b)"/>'
            '<print value="r"/><print value="b" length="4" newline="false"/>'
            '<set name="r" value="read_cut(b)"/>'
            '<print value="r"/><print value="b" length="4" newline="false"/>'
            '<halt/>', functions)
        expected = b"1004\nabcd4\nnext"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-trunc-ref-") as directory:
            work = Path(directory)
            stdin = b"abcdef\nnext\n"
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                assert_same(self, run_c(source, work, stdin), 0, expected, b"")
                assert_parity(self, source, work, stdin)

    def test_truncation_across_the_64kib_refill_boundary(self):
        source = program(
            '<let name="buf" type="bytes" length="65536"/>'
            '<let name="n" type="u64" value="0"/>'
            '<let name="eof" type="bool" value="false"/>'
            '<let name="cut" type="bool" value="false"/>'
            '<while test="eof == false">'
            '<read into="buf" count="n" mode="line" eof="eof" truncated="cut"/>'
            '<if test="eof == false">'
            '<print value="n"/>'
            '<if test="cut"><print value="1"/><else><print value="0"/></else></if>'
            '<print value="buf[0]"/><print value="buf[n - 1]"/>'
            '</if></while><halt/>')
        stdin = b"A" * 70000 + b"\n" + b"B" * 3 + b"\n"
        expected = b"65536\n1\n65\n65\n3\n0\n66\n66\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-read-trunc-big-") as directory:
            work = Path(directory)
            if HOST:
                assert_same(self, run_native(source, work, stdin), 0, expected, b"")
            if GCC and HOST:
                assert_same(self, run_c(source, work, stdin), 0, expected, b"")
                assert_parity(self, source, work, stdin)


class CompatibilityTests(unittest.TestCase):
    """Legacy programs keep byte-identical C and native output."""

    def test_legacy_read_program_native_image_is_byte_identical(self):
        source = (EXAMPLES / "read-line-words-upper.html").read_text(encoding="utf-8")
        image = native_x86.compile_source(source)
        self.assertEqual(hashlib.sha256(image.elf).hexdigest(), LEGACY_LINE_HASH)

    def test_legacy_line_word_and_arg_c_has_no_new_helpers(self):
        for name, forbidden_absent in (
                ("read-line-words-upper.html", ("htmlk_read_bytes", "htmlk_read_line_trunc")),
                ("read-lines-count.html", ("htmlk_read_bytes", "htmlk_read_line_trunc")),
                ("read-arg-upper.html", ("htmlk_read_bytes", "htmlk_read_line_trunc"))):
            source = (EXAMPLES / name).read_text(encoding="utf-8")
            generated = compile_html(source, target="linux")
            with self.subTest(example=name):
                for forbidden in forbidden_absent:
                    self.assertNotIn(forbidden, generated)
                self.assertIn("htmlk_read_", generated)

    def test_capabilities_publish_the_three_read_modes(self):
        caps = diagnostics.describe()["capabilities"]["read"]
        self.assertEqual(caps["modes"], ["line", "word", "bytes"])
        self.assertIn("want", caps["attributes"])
        self.assertIn("truncated", caps["attributes"])
        self.assertNotIn("want", caps["required_attributes"])
        self.assertNotIn("truncated", caps["required_attributes"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
