"""``examples/apps/csv_stats.html``: streaming CSV column statistics vs an oracle.

The program is a real HTMLK application: it streams stdin once through a
4096-byte line buffer, skips line 1 as a header, reads the requested 1-based
column (default 2) of every later row as an unsigned decimal u64 and prints
one fixed summary, ``rows``, ``good``, ``bad``, ``cut``, ``sum``, ``min``,
``max`` and, when at least one row was good, ``mean``. It names the first
three bad rows on stderr as ``bad line N`` (the header is line 1), exits 1
when any row was bad and 0 when none was, and exits 2 with a usage line when
the column is 0.

The oracle below is written from that contract alone, not from the program:
line splitting (LF, CRLF, a lone CR kept as data, a final unterminated line),
field splitting on ``,`` with no quoting, the number rule (ASCII digits only,
no sign or space, leading zeros allowed, value must fit u64), the wrapped
u64 sum and the exit status. Every case compares stdout, stderr and exit
status byte for byte against the native x86-64 build of the saved file, and
against the generated-C Linux build when gcc is available (skipped
otherwise). The CLI cases run ``check``, ``fmt --check`` and
``run --native`` on the same saved file.
"""
from __future__ import annotations

import json
import platform
import random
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

APP = ROOT / "examples/apps/csv_stats.html"
HTMLK = ROOT / "scripts/htmlk.py"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK64 = (1 << 64) - 1
LINE_BYTES = 4096
EXPECTED_IMPORTS = ("@stdlib/text.html",)
USAGE = b"usage: csv_stats [column] < file.csv\n"
ASCII_SPACE = " \t\n\r\v\f"


# --- independent Python oracle derived from the program's stated contract ---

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


def parse_u64(field: bytes) -> int | None:
    """One or more ASCII digits, value inside u64; no sign, no space."""
    if not field or any(not 48 <= c <= 57 for c in field):
        return None
    value = int(field.decode("ascii"))
    return value if value <= MASK64 else None


def oracle_column(args: list[str]) -> int:
    """The column ``<input type="u64" arg="1" ok="has"/>`` selects.

    No argument, a non-decimal token, a sign, trailing junk or a value past
    u64 keeps the default 2; surrounding ASCII whitespace is skipped and
    leading zeros are accepted, so `` 1``, ``1 `` and ``01`` all mean 1.
    """
    if not args:
        return 2
    token = args[0].strip(ASCII_SPACE)
    if token and token.isascii() and token.isdigit():
        value = int(token)
        if value <= MASK64:
            return value
    return 2


def oracle(data: bytes, column: int = 2) -> tuple[int, bytes, bytes]:
    """Return (exit status, stdout, stderr) for ``csv_stats [column] < data``."""
    if column == 0:
        return 2, b"", USAGE
    rows = good = bad = cut = 0
    total = 0
    lowest = highest = 0
    named: list[int] = []
    for lineno, line in enumerate(input_lines(data), 1):
        if lineno == 1:                      # the header line is skipped
            continue
        rows += 1
        value = None
        if len(line) > LINE_BYTES:
            cut += 1                         # cut line: never parsed
        else:
            fields = line.split(b",")
            if column - 1 < len(fields):
                value = parse_u64(fields[column - 1])
        if value is None:
            bad += 1
            if len(named) < 3:
                named.append(lineno)
            continue
        good += 1
        total = (total + value) & MASK64
        if good == 1:
            lowest = highest = value
        else:
            lowest = min(lowest, value)
            highest = max(highest, value)
    summary = [b"rows=%d" % rows, b"good=%d" % good, b"bad=%d" % bad,
               b"cut=%d" % cut, b"sum=%d" % total, b"min=%d" % lowest,
               b"max=%d" % highest]
    if good > 0:
        summary.append(b"mean=%d" % (total // good))
    stderr = b"".join(b"bad line %d\n" % lineno for lineno in named)
    return (1 if bad else 0), b"\n".join(summary) + b"\n", stderr


def expected(data: bytes, args: list[str] | None = None) -> tuple[int, bytes, bytes]:
    """The oracle result for one command line (argv after the program name)."""
    return oracle(data, oracle_column(list(args or [])))


# --- execution helpers -------------------------------------------------------

def app_source() -> str:
    return modules.prepare(APP.read_text(encoding="utf-8"), path=str(APP)).text


def build_native(source: str, work: Path) -> Path:
    binary = work / "csv_stats"
    native_x86.compile_source(source).write(binary)
    return binary


def build_c(source: str, work: Path) -> Path:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "csv_stats_c"
    built = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return binary


def run_binary(binary: Path, args: list[str], stdin: bytes) -> tuple[int, bytes, bytes]:
    done = subprocess.run([str(binary), *args], input=stdin, capture_output=True,
                          timeout=60, check=False)
    return done.returncode, done.stdout, done.stderr


def cli(*args: str | Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HTMLK), *map(str, args)],
                          cwd=ROOT, input=stdin, capture_output=True,
                          timeout=120, check=False)


def result_of(process: subprocess.CompletedProcess) -> tuple[int, bytes, bytes]:
    return process.returncode, process.stdout, process.stderr


# --- deterministic mixed dataset --------------------------------------------

def mixed_dataset(seed: int = 20270103, rows: int = 20000) -> bytes:
    """A reproducible mixed CSV: valid, wrapped, malformed and cut rows.

    LF and CRLF line endings are mixed, the final line has no terminator, and
    every 997th row is longer than the 4096-byte line buffer.
    """
    rng = random.Random(seed)
    out = bytearray(b"id,value,note\n")
    for index in range(rows):
        ending = b"\r\n" if index % 5 == 0 else b"\n"
        if index == rows - 1:
            ending = b""                     # final unterminated line
        roll = rng.random()
        if index and index % 997 == 0:
            row = b"%d,7,%s" % (index, b"p" * 4100)      # cut and bad
        elif roll < 0.70:
            row = b"%d,%d,ok" % (index, rng.randrange(0, 100001))
        elif roll < 0.78:
            row = b"%d,%d,big" % (index, MASK64 - rng.randrange(0, 1000))
        elif roll < 0.84:
            row = b"%d,00%d,zeros" % (index, rng.randrange(0, 999))
        elif roll < 0.88:
            row = b"%d,notanumber,x" % index
        elif roll < 0.91:
            row = b"%d,,empty" % index
        elif roll < 0.94:
            row = b"%d,%d,over" % (index, MASK64 + 1 + rng.randrange(0, 1000))
        elif roll < 0.96:
            row = b"%d" % index                          # missing column 2
        elif roll < 0.98:
            row = b"%d,7," % index                       # trailing comma
        else:
            row = b"%d, %d,space" % (index, rng.randrange(0, 100))
        out += row + ending
    return bytes(out)


# --- the saved program itself -----------------------------------------------

class AppDocumentTests(unittest.TestCase):
    """The saved program imports exactly the shipped text module, nothing else."""

    def test_the_program_imports_only_the_shipped_text_module(self):
        text = APP.read_text(encoding="utf-8")
        scan = modules.scan(text)
        self.assertFalse(scan.fragment)
        self.assertEqual(tuple(decl.path for decl in scan.imports),
                         EXPECTED_IMPORTS)
        report = diagnostics.check(text, target="linux", file=str(APP))
        self.assertTrue(report["ok"], report["diagnostics"])
        self.assertNotEqual(report.get("kind"), "module")
        self.assertEqual([item["file"] for item in report["modules"]],
                         list(EXPECTED_IMPORTS))
        self.assertNotIn(str(ROOT.resolve()), json.dumps(report["modules"]))

    def test_the_program_is_refused_on_the_non_linux_targets(self):
        text = APP.read_text(encoding="utf-8")
        for target in ("kernel", "user"):
            with self.subTest(target=target):
                report = diagnostics.check(text, target=target, file=str(APP))
                self.assertFalse(report["ok"])
                self.assertTrue(report["diagnostics"])
                self.assertNotIn(str(ROOT.resolve()),
                                 json.dumps(report["diagnostics"]))

    def test_the_header_comment_states_the_usage_line_and_output_names(self):
        text = APP.read_text(encoding="utf-8")
        self.assertTrue(text.lstrip().startswith("<!--"))
        self.assertIn("usage: csv_stats [column] < file.csv", text)
        for name in ("rows=", "good=", "bad=", "cut=", "sum=", "min=",
                     "max=", "mean=", "bad line"):
            self.assertIn(name, text)

    def test_the_program_keeps_no_state_that_grows_with_the_input(self):
        text = APP.read_text(encoding="utf-8")
        self.assertIn('<let name="buf" type="bytes" length="4096"/>', text)
        self.assertIn('<array name="acc" type="u64" length="1"/>', text)
        self.assertEqual(text.count('type="bytes"'), 1)


# --- oracle sanity ----------------------------------------------------------

class OracleTests(unittest.TestCase):
    """The oracle itself is pinned to recorded values before it judges the app."""

    def test_line_splitting_matches_the_documented_rules(self):
        self.assertEqual(input_lines(b""), [])
        self.assertEqual(input_lines(b"\n"), [b""])
        self.assertEqual(input_lines(b"a\nb"), [b"a", b"b"])
        self.assertEqual(input_lines(b"a\r\nb\r\n"), [b"a", b"b"])
        self.assertEqual(input_lines(b"a\rb\n"), [b"a\rb"])
        self.assertEqual(input_lines(b"a\r\n\r\n"), [b"a", b""])
        self.assertEqual(input_lines(b"a\r"), [b"a\r"])

    def test_number_rule_is_ascii_digits_within_u64(self):
        self.assertEqual(parse_u64(b"0"), 0)
        self.assertEqual(parse_u64(b"007"), 7)
        self.assertEqual(parse_u64(str(MASK64).encode()), MASK64)
        for bad in (b"", b" 7", b"7 ", b"+7", b"-7", b"7a", b"a7",
                    str(MASK64 + 1).encode(), b"1" * 40):
            with self.subTest(field=bad):
                self.assertIsNone(parse_u64(bad))

    def test_the_recorded_sample_output_matches_the_contract(self):
        data = b"name,amount\nalice,120\nbob,30\ncarol,50\n"
        self.assertEqual(
            oracle(data),
            (0,
             b"rows=3\ngood=3\nbad=0\ncut=0\nsum=200\nmin=30\nmax=120\nmean=66\n",
             b""))
