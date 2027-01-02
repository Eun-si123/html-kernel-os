"""``examples/stdlib/fmt-app.html``: the @stdlib fmt/text demo on both backends.

The demo is a small record decoder that imports the two Linux-only modules by
their shipped names (``@stdlib/fmt.html`` and ``@stdlib/text.html``). It reads
``id=hex`` records from stdin one per line, parses the decimal record id with
``parse_u64_range`` after locating ``=`` with ``find_byte_from``, decodes the
hex value with ``hex_decode``, prints the byte count and every decoded byte in
decimal through ``fmt_u64``, and assembles each output line with
``append_slice``. Blank lines are skipped, a malformed line prints
``line N: <reason>`` (missing ``=``, bad id, odd hex, bad hex, too long) and
the run continues, and a final summary prints the record, byte and error
counts. A value longer than 64 hex digits is refused before ``hex_decode`` so
the 32-byte output buffer never faults, while a line longer than the 128-byte
input buffer stops at ``HTMLK_INPUT_ERROR: OUT_OF_RANGE`` (exit 67).

Every case is compared with an independent Python oracle, and the direct
x86-64 backend (N2) is compared byte-for-byte (stdout, stderr, exit status)
with output built by host gcc from the generated C when gcc is available.
The CLI tests run ``check``, ``run`` and ``run --native`` on the saved demo.
"""
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, modules, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402

STDLIB = ROOT / "examples/stdlib"
DEMO = STDLIB / "fmt-app.html"
HTMLK = ROOT / "scripts/htmlk.py"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
RANGE_MARKER = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
MASK64 = (1 << 64) - 1
EXPECTED_IMPORTS = ("@stdlib/fmt.html", "@stdlib/text.html")
LINE_CAPACITY = 128
MAX_HEX_DIGITS = 64

#: ASCII byte -> hex value, both cases, matching hex_decode's contract.
HEX_VALUES = {c: int(chr(c), 16)
              for c in (*range(48, 58), *range(97, 103), *range(65, 71))}


# --- independent Python oracle derived from the demo's stated contract -------

def input_lines(data: bytes) -> list[bytes]:
    """Split stdin the way ``<read mode="line">`` delivers lines.

    LF ends a line and CRLF ends a line without either byte kept; a lone CR
    stays a content byte; a final unterminated line is still a line; empty
    input has no lines.
    """
    lines: list[bytes] = []
    current = bytearray()
    i = 0
    while i < len(data):
        c = data[i]
        i += 1
        if c == 10:
            lines.append(bytes(current))
            current.clear()
        elif c == 13 and i < len(data) and data[i] == 10:
            i += 1
            lines.append(bytes(current))
            current.clear()
        else:
            current.append(c)
    if current:
        lines.append(bytes(current))
    return lines


def oracle_parse_id(key: bytes) -> int | None:
    if not key or any(not 48 <= c <= 57 for c in key):
        return None
    value = int(key.decode("ascii"))
    return value if value <= MASK64 else None


def oracle_hex_decode(value: bytes) -> bytes | None:
    if len(value) % 2 == 1 or any(c not in HEX_VALUES for c in value):
        return None
    return bytes(HEX_VALUES[value[i]] * 16 + HEX_VALUES[value[i + 1]]
                 for i in range(0, len(value), 2))


def oracle_record(lineno: int, line: bytes) -> tuple[bytes, bool, int]:
    """Return (output line, is_error, decoded byte count) for one input line."""
    def error(reason: str) -> tuple[bytes, bool, int]:
        return f"line {lineno}: {reason}".encode(), True, 0

    if not line:
        raise ValueError("blank lines are skipped before oracle_record")
    eq = line.find(b"=")
    if eq < 0:
        return error("missing =")
    record_id = oracle_parse_id(line[:eq])
    if record_id is None:
        return error("bad id")
    value = line[eq + 1:]
    if len(value) > MAX_HEX_DIGITS:
        return error("too long")
    if len(value) % 2 == 1:
        return error("odd hex")
    decoded = oracle_hex_decode(value)
    if decoded is None:
        return error("bad hex")
    text = f"record #{record_id}: {len(decoded)} bytes".encode()
    if decoded:
        text += b" " + b" ".join(str(byte).encode() for byte in decoded)
    return text, False, len(decoded)


def expected_output(data: bytes) -> bytes:
    lines: list[bytes] = []
    records = total = errors = 0
    for lineno, line in enumerate(input_lines(data), 1):
        if not line:
            continue
        text, is_error, count = oracle_record(lineno, line)
        lines.append(text)
        if is_error:
            errors += 1
        else:
            records += 1
            total += count
    lines.append(f"records {records} bytes {total} errors {errors}".encode())
    return b"\n".join(lines) + b"\n"


# --- execution helpers -------------------------------------------------------

def demo_source() -> str:
    return modules.prepare(DEMO.read_text(encoding="utf-8"),
                           path=str(DEMO)).text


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
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def result_of(process: subprocess.CompletedProcess) -> tuple[int, bytes, bytes]:
    return process.returncode, process.stdout, process.stderr


def cli(*args: str | Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HTMLK), *map(str, args)],
                          cwd=ROOT, input=stdin, capture_output=True,
                          timeout=120, check=False)


class PairMixin:
    """Run one source on N2 and, when gcc exists, on the generated-C oracle."""

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-fmtapp-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            self.assertEqual(result_of(native), (code, stdout, stderr))
            if GCC:
                oracle = run_c(source, work, stdin)
                self.assertEqual(result_of(oracle), result_of(native))


class DemoDocumentTests(unittest.TestCase):
    """The saved demo is a program that imports exactly the two shipped modules."""

    def test_the_demo_imports_the_shipped_fmt_and_text_modules(self):
        text = DEMO.read_text(encoding="utf-8")
        scan = modules.scan(text)
        self.assertFalse(scan.fragment)
        self.assertEqual(tuple(decl.path for decl in scan.imports),
                         EXPECTED_IMPORTS)
        report = diagnostics.check(text, target="linux", file=str(DEMO))
        self.assertTrue(report["ok"], report["diagnostics"])
        self.assertNotEqual(report.get("kind"), "module")
        self.assertEqual([item["file"] for item in report["modules"]],
                         list(EXPECTED_IMPORTS))
        self.assertNotIn(str(ROOT.resolve()), json.dumps(report["modules"]))

    def test_the_demo_is_refused_on_the_non_linux_targets(self):
        text = DEMO.read_text(encoding="utf-8")
        for target in ("kernel", "user"):
            with self.subTest(target=target):
                report = diagnostics.check(text, target=target, file=str(DEMO))
                self.assertFalse(report["ok"])
                self.assertTrue(report["diagnostics"])
                self.assertNotIn(str(ROOT.resolve()),
                                 json.dumps(report["diagnostics"]))


class DemoAppTests(unittest.TestCase, PairMixin):
    """examples/stdlib/fmt-app.html is deterministic for a given stdin."""

    CASES = [
        b"",                                          # immediate EOF
        b"7=4a6bFF\nbad=00\n1=abc\n2=zz\n",           # documented sample
        b"0=00\n",                                    # id 0, zero byte
        b"007=4A6b\n",                                # leading zeros, mixed case
        b"5=\n",                                      # empty value: 0 bytes
        b"=4a\n",                                     # empty id
        b"1=4a",                                      # no trailing newline
        b"1=4a\r\n2=4b\r\n",                          # CRLF line endings
        b"1=4a\r2=4b\n",                              # lone CR stays content
        b"\n\n1=4a\n",                                # blank lines skipped
        b"1=4a=4b\n",                                 # '=' inside the value
        b"18446744073709551615=ff\n",                 # u64 max record id
        b"18446744073709551616=ff\n",                 # id overflow
        b"12 =4a\n",                                  # space in the id
        b"1=4g\n2=4a0\n3=zz\n",                       # bad hex and odd length
        b"1=" + b"00" * 32 + b"\n",                   # 32 decoded bytes (max)
        b"1=" + b"00" * 33 + b"\n",                   # 66 hex digits: too long
        b"1=" + b"g" * 64 + b"\n",                    # max length, bad digit
        b"1=aa bb\n",                                 # space inside hex
        b"1=20140a00\n",                              # choice bytes stay decimal
        b"12345678901234567890123456789012=4a\n",     # 32-digit id overflows
        b"2=" + b"a" * 126 + b"\n",                   # 128-byte line: too long
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_prints_the_oracle_result_for_valid_and_malformed_records(self):
        source = demo_source()
        for data in self.CASES:
            with self.subTest(stdin=data[:48]):
                self.check_both(source, stdin=data,
                                stdout=expected_output(data))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_the_documented_sample_prints_the_recorded_output(self):
        source = demo_source()
        data = b"7=4a6bFF\nbad=00\n1=abc\n2=zz\n"
        recorded = (b"record #7: 3 bytes 74 107 255\n"
                    b"line 2: bad id\n"
                    b"line 3: odd hex\n"
                    b"line 4: bad hex\n"
                    b"records 1 bytes 3 errors 3\n")
        self.assertEqual(expected_output(data), recorded)
        self.check_both(source, stdin=data, stdout=recorded)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_skips_blank_lines_and_keeps_line_numbers(self):
        source = demo_source()
        data = b"\n1=4a\n\nnoequals\n"
        self.check_both(
            source, stdin=data,
            stdout=b"record #1: 1 bytes 74\n"
                   b"line 4: missing =\n"
                   b"records 1 bytes 1 errors 1\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_a_line_longer_than_the_128_byte_buffer_faults_with_out_of_range(self):
        source = demo_source()
        too_long = b"2=" + b"a" * 127 + b"\n"   # 129 content bytes
        self.check_both(source, stdin=too_long, code=67, stdout=b"",
                        stderr=RANGE_MARKER)


class CliDemoTests(unittest.TestCase):
    """The saved demo passes check, fmt and run from the repository CLI."""

    SAMPLE = b"7=4a6bFF\nbad=00\n1=abc\n2=zz\n"

    def test_check_and_check_native_accept_the_demo_with_both_modules(self):
        for extra in ((), ("--native",)):
            with self.subTest(flags=extra):
                result = cli("check", DEMO.relative_to(ROOT), *extra, "--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertTrue(report["ok"])
                self.assertEqual([item["file"] for item in report["modules"]],
                                 list(EXPECTED_IMPORTS))
                self.assertNotIn(str(ROOT.resolve()),
                                 result.stdout.decode("utf-8"))

    def test_fmt_check_accepts_the_demo(self):
        result = cli("fmt", "--check", DEMO.relative_to(ROOT))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"already formatted", result.stdout)
        self.assertEqual(result.stderr, b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_run_native_prints_the_oracle_output(self):
        result = cli("run", DEMO.relative_to(ROOT), "--native",
                     stdin=self.SAMPLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, expected_output(self.SAMPLE))
        self.assertEqual(result.stderr, b"")

    @unittest.skipUnless(HOST and GCC, "generated-C run needs gcc on x86-64 Linux")
    def test_run_and_run_native_agree_byte_for_byte(self):
        cases = [
            (self.SAMPLE, False),
            (b"", False),
            (b"\n1=4a\r\n18446744073709551616=ff\n2=zz\n", False),
            (b"1=" + b"00" * 32 + b"\n1=" + b"00" * 33 + b"\n", False),
            (b"2=" + b"a" * 127 + b"\n", True),
        ]
        for data, fault in cases:
            with self.subTest(stdin=data[:48]):
                native = cli("run", DEMO.relative_to(ROOT), "--native",
                             stdin=data)
                generated = cli("run", DEMO.relative_to(ROOT), stdin=data)
                self.assertEqual(result_of(generated), result_of(native))
                if fault:
                    self.assertEqual(native.returncode, 67)
                    self.assertEqual(native.stdout, b"")
                    self.assertEqual(native.stderr, RANGE_MARKER)
                else:
                    self.assertEqual(native.returncode, 0, native.stderr)
                    self.assertEqual(native.stdout, expected_output(data))


if __name__ == "__main__":
    unittest.main()
