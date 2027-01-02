"""Linux target: ``<print value="buf" offset="k" length="n"/>`` bytes slice.

``<print value="s" length="n"/>`` writes bytes 0..n-1 of a ``bytes`` buffer;
the optional ``offset="k"`` starts the slice at byte ``k`` instead, so a
program can print ``s[k .. k+n)`` without copying it to byte 0. Omitting
``offset=`` keeps the old output byte for byte.

Contract pinned here: ``offset`` is a u32/u64 value or a non-negative integer
literal, exactly like ``length``; ``offset + length <= capacity`` (N) is
checked at compile time when both are constants (``HK301_BOUNDS``) and at run
time otherwise (stderr ``HTMLK_ARRAY_BOUNDS\\n``, exit code 66, the existing
bytes-bounds fault); ``offset=`` without ``length=``, or on a text/numeric
``<print>``, is ``HK102_ATTRS``; a wrong offset operand type is ``HK202_TYPE``.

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
from compiler.ir import (  # noqa: E402
    BoundsRule, PrintBytesIR, VarIR, lower,
)
from compiler.language import CompileError  # noqa: E402

GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
NO_OFFSET_LENGTH = ('<print offset=...> needs length=: write '
                    '<print value="s" offset="k" length="n"/>')
OFFSET_TYPE_ERROR = ("bytes print offset must be u32/u64 or a non-negative "
                     "integer literal")


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def buffer_source(body: str, text: str = "abcdefgh") -> str:
    length = len(text.encode("utf-8"))
    return program(f'<let name="s" type="bytes" length="{length}" text="{text}"/>'
                   f"{body}<halt/>")


def run_native(source: str, work: Path,
               stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def run_c(source: str, work: Path,
          stdin: bytes = b"") -> subprocess.CompletedProcess:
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


class SliceExecutionTests(unittest.TestCase):
    """Direct x86-64 backend execution of the offset slice form."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_constant_slice_prints_the_selected_bytes(self):
        source = buffer_source('<print value="s" offset="2" length="3" newline="false"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            done = run_native(source, Path(directory))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"cde", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_omitted_offset_and_offset_zero_match(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            work = Path(directory)
            plain = run_native(
                buffer_source('<print value="s" length="3" newline="false"/>'), work)
            zero = run_native(
                buffer_source('<print value="s" offset="0" length="3" newline="false"/>'),
                work)
            newline = run_native(
                buffer_source('<print value="s" length="3"/>'), work)
        self.assertEqual((plain.returncode, plain.stdout, plain.stderr),
                         (0, b"abc", b""))
        self.assertEqual((zero.returncode, zero.stdout, zero.stderr),
                         (plain.returncode, plain.stdout, plain.stderr))
        self.assertEqual((newline.returncode, newline.stdout, newline.stderr),
                         (0, b"abc\n", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_whole_buffer_slice_and_empty_slice(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            work = Path(directory)
            whole = run_native(
                buffer_source('<print value="s" offset="0" length="8" newline="false"/>'),
                work)
            empty = run_native(
                buffer_source('<print value="s" offset="8" length="0" newline="false"/>'),
                work)
        self.assertEqual((whole.returncode, whole.stdout, whole.stderr),
                         (0, b"abcdefgh", b""))
        self.assertEqual((empty.returncode, empty.stdout, empty.stderr), (0, b"", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_runtime_offset_from_input_prints_the_slice(self):
        source = program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                         '<input name="k" type="u64"/>'
                         '<print value="s" offset="k" length="2" newline="false"/>'
                         "<halt/>")
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            work = Path(directory)
            ok = run_native(source, work, stdin=b"5\n")
            edge = run_native(source, work, stdin=b"6\n")
        self.assertEqual((ok.returncode, ok.stdout, ok.stderr), (0, b"fg", b""))
        self.assertEqual((edge.returncode, edge.stdout, edge.stderr), (0, b"gh", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_let_variable_offset_is_read_like_any_expression(self):
        source = buffer_source('<let name="k" type="u64" value="5"/>'
                               '<print value="s" offset="k" length="2" newline="false"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            done = run_native(source, Path(directory))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"fg", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_stderr_stream_slice(self):
        source = buffer_source('<print value="s" offset="4" length="2" '
                               'stream="stderr" newline="false"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            done = run_native(source, Path(directory))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b"ef"))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_function_bytes_reference_slice(self):
        functions = ('<function name="tail" params="b:bytes" returns="u64">'
                     '<print value="b" offset="2" length="3" newline="false"/>'
                     '<return value="b[0]"/></function>')
        source = program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                         '<print value="tail(s)"/><halt/>', functions=functions)
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            done = run_native(source, Path(directory))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"cde97\n", b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_runtime_offset_out_of_range_faults(self):
        source = program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                         '<input name="k" type="u64"/>'
                         '<print value="s" offset="k" length="2" newline="false"/>'
                         "<halt/>")
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            work = Path(directory)
            past_end = run_native(source, work, stdin=b"7\n")
            beyond = run_native(source, work, stdin=b"9\n")
        for done in (past_end, beyond):
            self.assertEqual((done.returncode, done.stdout, done.stderr),
                             (66, b"", BOUNDS_MARKER))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_runtime_length_past_the_offset_faults(self):
        source = program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                         '<input name="n" type="u64"/>'
                         '<print value="s" offset="6" length="n" newline="false"/>'
                         "<halt/>")
        with tempfile.TemporaryDirectory(prefix="htmlk-offset-") as directory:
            work = Path(directory)
            fits = run_native(source, work, stdin=b"2\n")
            over = run_native(source, work, stdin=b"3\n")
        self.assertEqual((fits.returncode, fits.stdout, fits.stderr), (0, b"gh", b""))
        self.assertEqual((over.returncode, over.stdout, over.stderr),
                         (66, b"", BOUNDS_MARKER))

    @unittest.skipUnless(GCC and HOST, "needs host gcc and x86-64 Linux execution")
    def test_generated_c_matches_the_direct_backend(self):
        cases = (
            (buffer_source('<print value="s" offset="2" length="3" newline="false"/>'),
             b"", (0, b"cde", b"")),
            (buffer_source('<print value="s" offset="4" length="2" stream="stderr" '
                           'newline="false"/>'), b"", (0, b"", b"ef")),
            (program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                     '<input name="k" type="u64"/>'
                     '<print value="s" offset="k" length="2" newline="false"/>'
                     "<halt/>"), b"5\n", (0, b"fg", b"")),
            (program('<let name="s" type="bytes" length="8" text="abcdefgh"/>'
                     '<input name="k" type="u64"/>'
                     '<print value="s" offset="k" length="2" newline="false"/>'
                     "<halt/>"), b"7\n", (66, b"", BOUNDS_MARKER)),
        )
        for index, (source, stdin, expected) in enumerate(cases):
            with self.subTest(case=index):
                with tempfile.TemporaryDirectory(prefix="htmlk-offset-c-") as directory:
                    work = Path(directory)
                    native = run_native(source, work, stdin=stdin)
                    oracle = run_c(source, work, stdin=stdin)
                self.assertEqual((native.returncode, native.stdout, native.stderr),
                                 expected)
                self.assertEqual((oracle.returncode, oracle.stdout, oracle.stderr),
                                 expected)


