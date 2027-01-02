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

    def test_column_argument_rule_matches_the_input_reader(self):
        self.assertEqual(oracle_column([]), 2)
        self.assertEqual(oracle_column(["1"]), 1)
        self.assertEqual(oracle_column([" 1"]), 1)
        self.assertEqual(oracle_column(["1 "]), 1)
        self.assertEqual(oracle_column(["01"]), 1)
        for token in ("abc", "+1", "-1", "1x", "1 2", "", "0x2",
                      str(MASK64 + 1)):
            with self.subTest(token=token):
                self.assertEqual(oracle_column([token]), 2)
        self.assertEqual(oracle_column(["0"]), 0)
        self.assertEqual(oracle_column([str(MASK64)]), MASK64)


# --- the program against the oracle -----------------------------------------

class AppCaseMixin:
    """Run cases on the native build, and on the generated-C build if gcc exists."""

    native: Path
    generated_c: Path | None

    def check(self, args: list[str], stdin: bytes) -> None:
        want = expected(stdin, args)
        self.assertEqual(run_binary(self.native, args, stdin), want)
        if self.generated_c is not None:
            self.assertEqual(run_binary(self.generated_c, args, stdin), want)

    def check_against_oracle(self, data: bytes, args: list[str]) -> None:
        """Assert the oracle agrees with the recorded expectations of one case."""
        with self.subTest(args=args, stdin=data[:60]):
            self.check(args, data)


class AppBehaviorTests(unittest.TestCase, AppCaseMixin):
    """stdout, stderr and exit status match the oracle for every case."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="htmlk-apps-csv-")
        work = Path(cls._tmp.name)
        source = app_source()
        cls.native = build_native(source, work)
        cls.generated_c = build_c(source, work) if GCC else None

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    # -- whole-file shapes ---------------------------------------------------

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_basic_three_row_file_uses_column_two_by_default(self):
        data = b"name,amount\nalice,120\nbob,30\ncarol,50\n"
        self.assertEqual(expected(data),
                         (0, b"rows=3\ngood=3\nbad=0\ncut=0\nsum=200\n"
                             b"min=30\nmax=120\nmean=66\n", b""))
        self.check([], data)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_header_only_and_empty_input_report_zero_rows(self):
        zeros = (0, b"rows=0\ngood=0\nbad=0\ncut=0\nsum=0\nmin=0\nmax=0\n", b"")
        self.assertEqual(expected(b"name,amount\n"), zeros)
        self.assertEqual(expected(b""), zeros)
        self.check([], b"name,amount\n")
        self.check([], b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_crlf_final_unterminated_line_and_lone_cr(self):
        cases = [
            ([], b"a,b\r\n1,7\r\n2,8\r\n"),          # CRLF: 7 and 8
            ([], b"a,b\n1,7"),                      # no final newline
            ([], b"a,b\r\n1,7"),                    # CRLF then no newline
            ([], b"a,b\n1,7\r"),                    # lone CR stays data: bad
            ([], b"a,b\n1,7\rx\n"),                 # CR inside the field: bad
            ([], b"a,b\n1,7\n\r\n2,8\n"),           # blank row from CRLF
        ]
        for args, data in cases:
            self.check_against_oracle(data, args)

    # -- malformed rows ------------------------------------------------------

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_non_numeric_empty_and_short_rows_are_bad(self):
        cases = [
            ([], b"a,b\n1,7\n2,abc\n"),             # not a number
            ([], b"a,b\n1,7\n2,\n"),                # empty field
            ([], b"a,b\n1\n2,8\n"),                 # one field only: missing
            ([], b"a,b\n1,7\n\n3,9\n"),             # blank data line is a row
            ([], b"a,b\n1, 7\n2,8\n"),              # space inside the field
            ([], b"a,b\n1,7 \n2,8\n"),              # trailing space
            ([], b"a,b\n1,+7\n2,8\n"),              # sign
            ([], b"a,b\n1,-7\n2,8\n"),              # negative
            ([], b"a,b\n1,7a\n2,8\n"),              # digits then junk
        ]
        for args, data in cases:
            self.check_against_oracle(data, args)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_a_column_past_the_last_field_is_bad_not_the_last_field_tail(self):
        # Two fields only: column 3 must not read the tail of field 2.
        data = b"a,b\n1,7\n3,4\n"
        self.assertEqual(expected(data, ["3"]),
                         (1, b"rows=2\ngood=0\nbad=2\ncut=0\nsum=0\nmin=0\n"
                             b"max=0\n", b"bad line 2\nbad line 3\n"))
        self.check(["3"], data)
        self.check(["3"], b"a,b\n1,7\n")            # every row bad
        self.check(["9"], b"a,b\n1,7\n3,4\n")       # far past the end

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_a_trailing_comma_makes_that_field_empty(self):
        cases = [
            ([], b"a,b,c\n1,7,\n2,8,x\n"),          # column 2 is still 7, 8
            (["3"], b"a,b,c\n1,7,\n2,8,x\n"),       # column 3: empty, then "x"
            (["3"], b"a,b,c\n1,7,9,\n"),            # 4th empty field ignored
        ]
        for args, data in cases:
            self.check_against_oracle(data, args)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_u64_max_is_good_and_max_plus_one_is_bad(self):
        top = str(MASK64).encode()
        over = str(MASK64 + 1).encode()
        data = b"a,b\n1," + top + b"\n2," + over + b"\n3,007\n4,0\n"
        # MAX + 7 + 0 wraps to 6, so mean is 6 // 3 = 2.
        self.assertEqual(expected(data),
                         (1, b"rows=4\ngood=3\nbad=1\ncut=0\nsum=6\nmin=0\n"
                             b"max=" + top + b"\nmean=2\n",
                          b"bad line 3\n"))
        self.check([], data)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_the_sum_wraps_modulo_two_to_the_64_like_u64_arithmetic(self):
        top = str(MASK64).encode()
        data = b"a,b\n1," + top + b"\n2,1\n"
        self.assertEqual(expected(data),
                         (0, b"rows=2\ngood=2\nbad=0\ncut=0\nsum=0\nmin=1\nmax="
                             + top + b"\nmean=0\n", b""))
        self.check([], data)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_only_the_first_three_bad_rows_are_named_on_stderr(self):
        data = b"a,b\n1,x\n2,y\n3,z\n4,w\n5,v\n6,6\n"
        self.assertEqual(expected(data)[2],
                         b"bad line 2\nbad line 3\nbad line 4\n")
        self.check([], data)

    # -- column argument -----------------------------------------------------

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_column_one_two_and_three_select_different_fields(self):
        data = b"h1,h2,h3\n5,7,9\n10,2,3\n"
        self.assertEqual(expected(data, ["1"])[1].split(b"\n")[4], b"sum=15")
        self.assertEqual(expected(data, ["2"])[1].split(b"\n")[4], b"sum=9")
        self.assertEqual(expected(data, ["3"])[1].split(b"\n")[4], b"sum=12")
        for args in (["1"], ["2"], ["3"], []):
            self.check_against_oracle(data, args)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_column_zero_prints_the_usage_line_and_exits_two(self):
        data = b"h1,h2\n5,7\n"
        self.assertEqual(expected(data, ["0"]), (2, b"", USAGE))
        self.check(["0"], data)
        self.check(["0"], b"")                      # usage wins over empty input
        self.check(["00"], data)                    # leading zeros are still 0

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_a_missing_or_non_numeric_column_argument_keeps_the_default_two(self):
        data = b"h1,h2,h3\n5,7,9\n1,2,3\n"
        for args in (["abc"], ["+2"], ["-1"], ["2x"], ["1 2"], [""],
                     [str(MASK64 + 1)]):
            with self.subTest(args=args):
                self.assertEqual(oracle_column(args), 2)
                self.assertEqual(expected(data, args), expected(data))
                self.check(args, data)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_surrounding_spaces_and_leading_zeros_still_select_the_column(self):
        data = b"h1,h2,h3\n5,7,9\n1,2,3\n"
        for args in ([" 1"], ["1 "], ["01"], [" 03 "]):
            with self.subTest(args=args):
                self.assertEqual(expected(data, args), expected(data, [args[0].strip()]))
                self.check(args, data)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_a_column_within_u64_but_past_every_field_makes_every_row_bad(self):
        data = b"h1,h2,h3\n5,7,9\n"
        args = [str(MASK64)]
        self.assertEqual(expected(data, args),
                         (1, b"rows=1\ngood=0\nbad=1\ncut=0\nsum=0\nmin=0\n"
                             b"max=0\n", b"bad line 2\n"))
        self.check(args, data)

    # -- the 4096-byte line buffer -------------------------------------------

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_a_4096_byte_line_is_parsed_and_a_4097_byte_line_is_cut(self):
        for total in (4095, 4096, 4097, 4098):
            line = b"x,7," + b"p" * (total - 4)
            data = b"a,b,c\n" + line + b"\n" + b"y,5,zz\n"
            with self.subTest(line_bytes=total):
                self.check_against_oracle(data, [])
        exact = b"x,7," + b"p" * (4096 - 4)
        self.assertEqual(expected(b"a,b,c\n" + exact + b"\n")[1],
                         b"rows=1\ngood=1\nbad=0\ncut=0\nsum=7\nmin=7\nmax=7\n"
                         b"mean=7\n")
        cut = b"x,7," + b"p" * (4097 - 4)
        self.assertEqual(expected(b"a,b,c\n" + cut + b"\n")[1],
                         b"rows=1\ngood=0\nbad=1\ncut=1\nsum=0\nmin=0\nmax=0\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_a_long_line_is_cut_with_or_without_a_terminator_and_keeps_going(self):
        long_row = b"x,7," + b"p" * 5000
        cases = [
            ([], b"a,b,c\n" + long_row + b"\n9,10,11\n"),
            ([], b"a,b,c\n" + long_row),            # cut at end of input
            ([], b"a,b,c\r\n" + long_row + b"\r\n9,10,11\r\n"),
            ([], b"h" * 5000 + b"\n1,7\n"),         # a cut header is still skipped
        ]
        for args, data in cases:
            self.check_against_oracle(data, args)

    # -- larger inputs -------------------------------------------------------

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_twenty_thousand_mixed_rows_match_the_oracle(self):
        data = mixed_dataset()
        self.assertEqual(len(input_lines(data)), 20001)
        for args in ([], ["1"], ["3"]):
            with self.subTest(args=args):
                want = expected(data, args)
                self.assertEqual(run_binary(self.native, args, data), want)
                if self.generated_c is not None:
                    self.assertEqual(run_binary(self.generated_c, args, data), want)

    # -- negative control ----------------------------------------------------

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_changing_the_input_changes_the_output(self):
        first = b"a,b\n1,10\n2,20\n"
        second = b"a,b\n1,10\n2,21\n"
        third = b"a,b\n1,10\n2,20\n3,30\n"
        outputs = [expected(data) for data in (first, second, third)]
        self.assertEqual(len(set(outputs)), 3)
        for data in (first, second, third):
            self.check([], data)


# --- the repository CLI on the saved file -----------------------------------

class CliTests(unittest.TestCase):
    """check, fmt --check and run all work on the saved program path."""

    SAMPLE = b"name,amount\nalice,120\nbob,30\ncarol,50\n"

    def test_check_accepts_the_program_with_only_the_text_module(self):
        for extra in ((), ("--native",)):
            with self.subTest(flags=extra):
                result = cli("check", APP.relative_to(ROOT), *extra, "--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertTrue(report["ok"])
                self.assertEqual([item["file"] for item in report["modules"]],
                                 list(EXPECTED_IMPORTS))
                self.assertNotIn(str(ROOT.resolve()),
                                 result.stdout.decode("utf-8"))

    def test_fmt_check_accepts_the_program(self):
        result = cli("fmt", "--check", APP.relative_to(ROOT))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"already formatted", result.stdout)
        self.assertEqual(result.stderr, b"")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_run_native_matches_the_oracle_with_and_without_a_column(self):
        for args, stdin in (([], self.SAMPLE), (["1"], self.SAMPLE),
                            ([], b""), ([], b"a,b\n1,x\n2,3\n")):
            with self.subTest(args=args, stdin=stdin[:40]):
                result = cli("run", APP.relative_to(ROOT), "--native", *args,
                             stdin=stdin)
                self.assertEqual(result_of(result), expected(stdin, args))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_run_native_reports_the_usage_error_and_the_bad_row_exit(self):
        usage = cli("run", APP.relative_to(ROOT), "--native", "0",
                    stdin=self.SAMPLE)
        self.assertEqual(result_of(usage), (2, b"", USAGE))
        bad = cli("run", APP.relative_to(ROOT), "--native",
                  stdin=b"a,b\n1,x\n")
        self.assertEqual(result_of(bad), expected(b"a,b\n1,x\n"))

    @unittest.skipUnless(HOST and GCC, "generated-C run needs gcc on x86-64 Linux")
    def test_run_and_run_native_agree_byte_for_byte(self):
        cases = [
            ([], self.SAMPLE),
            (["1"], self.SAMPLE),
            ([], b"a,b\n1,x\n2,3\n"),
            ([], b""),
            (["0"], self.SAMPLE),
            ([], b"a,b\n1," + str(MASK64).encode() + b"\n2,1\n"),
            ([], b"a,b,c\nx,7," + b"p" * 5000 + b"\n9,10,11\n"),
        ]
        for args, stdin in cases:
            with self.subTest(args=args, stdin=stdin[:40]):
                native = cli("run", APP.relative_to(ROOT), "--native", *args,
                             stdin=stdin)
                generated = cli("run", APP.relative_to(ROOT), *args, stdin=stdin)
                self.assertEqual(result_of(generated), result_of(native))
                self.assertEqual(result_of(native), expected(stdin, args))


if __name__ == "__main__":
    unittest.main()
