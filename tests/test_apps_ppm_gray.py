"""``examples/apps/ppm_gray.html``: binary P6 PPM to grey P5 PGM, vs an oracle.

The program is a real HTMLK application: it reads a binary PPM (P6) image
from stdin and writes a grey PGM (P5, one byte per pixel) to stdout, in
4096-pixel (12,288-byte) chunks over static buffers only.

Contract pinned here: header lines end in LF or CRLF and a line starting
with ``#`` is a comment skipped anywhere in the header; the first
non-comment line is exactly ``P6``, the second is ``<width> <height>``
(digits, one or more spaces between, nothing else, leading zeros allowed,
both fitting u64 and above 0), the third is the decimal value 255, and a
header line over 255 bytes is an error unless it is a comment; the raster
after the maxval line is exactly width * height * 3 bytes, each pixel one
grey byte ``y = (77*r + 150*g + 29*b) >> 8``; stdout is ``P5\n<width>
<height>\n255\n`` plus the grey bytes, stderr is one ``ppm_gray: <reason>``
line on failure, and the exit is 0 on success, 1 for a short or long raster
and 2 for a header error. Chunks print as they are converted, so an exit-1
error leaves earlier chunks on stdout.

The oracle below is written from that contract alone, not from the program.
Every case compares stdout, stderr and exit status byte for byte against
the native x86-64 build of the saved file, and against the generated-C
Linux build when gcc is available (skipped otherwise). The CLI cases run
``check``, ``fmt --check`` and ``run --native`` on the same saved file.

Measured on 2027-01-03 on an x86-64 Linux VM with the direct native build (4,166-byte
ELF): each image ran 15 times with stdin redirected from the PPM file and stdout to
/dev/null, timed by ``time.perf_counter`` around ``subprocess.Popen`` and ``wait``,
sampling ``/proc/<pid>/status`` VmHWM while the child ran, page cache warm. Median
wall time and VmHWM: 640x480 (921,615 B input) 0.80 ms and 100 KiB; 1920x1080
(6,220,817 B) 4.83 ms and 100 KiB; 4000x3000 (36,000,017 B) 26.96 ms and 100 KiB
(peak 104 KiB, about 1.3 GB/s on the largest image). Memory is flat because the
program keeps only 256 + 64 + 12,288 bytes of static buffers; these are single-host
observations, not a guarantee. ``htmlk run --native`` refuses a program whose stdout
passes the 16 KiB run-result cap, so images past a tiny one run from the built binary.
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

APP = ROOT / "examples/apps/ppm_gray.html"
HTMLK = ROOT / "scripts/htmlk.py"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK64 = (1 << 64) - 1
LINE_BYTES = 256
CHUNK_PIXELS = 4096
CHUNK_BYTES = CHUNK_PIXELS * 3
EXPECTED_IMPORTS = ("@stdlib/text.html", "@stdlib/fmt.html")

ERR_NOT_P6 = b"ppm_gray: stdin is not a binary P6 PPM\n"
ERR_TRUNCATED_HEADER = b"ppm_gray: truncated header\n"
ERR_LONG_LINE = b"ppm_gray: header line too long\n"
ERR_BAD_DIMS = b"ppm_gray: bad width/height line\n"
ERR_ZERO_DIMS = b"ppm_gray: width and height must be positive\n"
ERR_BAD_MAXVAL = b"ppm_gray: bad maxval line\n"
ERR_MAXVAL = b"ppm_gray: only maxval 255 is supported\n"
ERR_TOO_LARGE = b"ppm_gray: image too large\n"
ERR_TRUNCATED_PIXELS = b"ppm_gray: truncated pixel data\n"
ERR_TOO_MANY = b"ppm_gray: too many pixel bytes\n"
ERR_ENDED_EARLY = b"ppm_gray: pixel data ended early\n"
ALL_ERRORS = (ERR_NOT_P6, ERR_TRUNCATED_HEADER, ERR_LONG_LINE, ERR_BAD_DIMS,
              ERR_ZERO_DIMS, ERR_BAD_MAXVAL, ERR_MAXVAL, ERR_TOO_LARGE,
              ERR_TRUNCATED_PIXELS, ERR_TOO_MANY, ERR_ENDED_EARLY)


# --- independent Python oracle derived from the program's stated contract ---

def read_header_line(data: bytes, pos: int) -> tuple[bytes, int, bool, bool]:
    """One header line read with the 256-byte buffer, starting at pos.

    Returns (line, next_pos, eof, truncated): LF ends a line, CRLF ends a line
    without either byte kept, any other CR is content, EOF ends the line. A
    line of exactly 256 bytes is not truncated; a 257th content byte sets
    truncated, keeps the first 256 bytes and drops the rest through LF/CRLF/EOF.
    """
    if pos >= len(data):
        return b"", pos, True, False
    buf = bytearray()
    cut = False
    i = pos
    while i < len(data):
        c = data[i]
        if c == 10:
            i += 1
            break
        if c == 13 and i + 1 < len(data) and data[i + 1] == 10:
            i += 2
            break
        if not cut:
            if len(buf) >= LINE_BYTES:
                cut = True
            else:
                buf.append(c)
        i += 1
    return bytes(buf), i, False, cut


def parse_u64(field: bytes) -> int | None:
    """One or more ASCII digits, value inside u64; no sign, no space."""
    if not field or any(not 48 <= c <= 57 for c in field):
        return None
    value = int(field)
    return value if value <= MASK64 else None


def parse_dims(line: bytes) -> tuple[int, int] | None:
    """The "<width> <height>" line: digits, spaces between, nothing else."""
    sp = line.find(b" ")
    if sp <= 0:
        return None
    width = parse_u64(line[:sp])
    rest = sp + 1
    while rest < len(line) and line[rest] == 32:
        rest += 1
    height = parse_u64(line[rest:])
    if width is None or height is None:
        return None
    return width, height


def luma(r: int, g: int, b: int) -> int:
    """(77*r + 150*g + 29*b) >> 8: weights sum to 256, so 0 -> 0, 255 -> 255."""
    return (77 * r + 150 * g + 29 * b) >> 8


def grey(rgb: bytes) -> bytes:
    """One grey byte per r, g, b triple, in order."""
    out = bytearray(len(rgb) // 3)
    for i in range(0, len(rgb) - len(rgb) % 3, 3):
        out[i // 3] = luma(rgb[i], rgb[i + 1], rgb[i + 2])
    return bytes(out)


def oracle(data: bytes) -> tuple[int, bytes, bytes]:
    """Return (exit status, stdout, stderr) for ``ppm_gray < data``."""
    pos = 0
    stage = 0
    width = height = 0
    while stage < 3:
        line, pos, eof, trunc = read_header_line(data, pos)
        if eof:
            break
        comment = line[:1] == b"#"
        if trunc:
            if comment:
                continue                     # long comment: rest of line dropped
            return 2, b"", ERR_LONG_LINE
        if comment:
            continue
        if stage == 0:
            if line != b"P6":
                return 2, b"", ERR_NOT_P6
            stage = 1
        elif stage == 1:
            dims = parse_dims(line)
            if dims is None:
                return 2, b"", ERR_BAD_DIMS
            width, height = dims
            if width == 0 or height == 0:
                return 2, b"", ERR_ZERO_DIMS
            stage = 2
        else:
            value = parse_u64(line)
            if value is None:
                return 2, b"", ERR_BAD_MAXVAL
            if value != 255:
                return 2, b"", ERR_MAXVAL
            stage = 3
    if stage != 3:
        return 2, b"", ERR_TRUNCATED_HEADER
    if width > MASK64 // height:
        return 2, b"", ERR_TOO_LARGE
    total = width * height
    out = bytearray(b"P5\n%d %d\n255\n" % (width, height))
    raster = data[pos:]
    offset = 0
    done = 0
    while offset < len(raster):
        chunk = raster[offset:offset + CHUNK_BYTES]
        offset += len(chunk)
        if len(chunk) % 3 != 0:
            return 1, bytes(out), ERR_TRUNCATED_PIXELS
        if done + len(chunk) // 3 > total:
            return 1, bytes(out), ERR_TOO_MANY
        out += grey(chunk)
        done += len(chunk) // 3
    if done != total:
        return 1, bytes(out), ERR_ENDED_EARLY
    return 0, bytes(out), b""


# --- execution helpers -------------------------------------------------------

def app_source() -> str:
    return modules.prepare(APP.read_text(encoding="utf-8"), path=str(APP)).text


def build_native(source: str, work: Path) -> Path:
    binary = work / "ppm_gray"
    native_x86.compile_source(source).write(binary)
    return binary


def build_c(source: str, work: Path) -> Path:
    c_path, binary = work / "program.c", work / "ppm_gray_c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    built = subprocess.run([GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(c_path), "-o", str(binary)],
                           capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return binary


def run_binary(binary: Path, args: list[str], stdin: bytes) -> tuple[int, bytes, bytes]:
    done = subprocess.run([str(binary), *args], input=stdin, capture_output=True,
                          timeout=120, check=False)
    return done.returncode, done.stdout, done.stderr


def cli(*args: str | Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HTMLK), *map(str, args)],
                          cwd=ROOT, input=stdin, capture_output=True,
                          timeout=120, check=False)


def result_of(process: subprocess.CompletedProcess) -> tuple[int, bytes, bytes]:
    return process.returncode, process.stdout, process.stderr


# --- deterministic images ----------------------------------------------------

def ppm(width: int, height: int, raster: bytes) -> bytes:
    """A P6 file with the plain three-line header and the given raster."""
    return b"P6\n%d %d\n255\n" % (width, height) + raster


def pattern(width: int, height: int, seed: int = 0) -> bytes:
    """Deterministic pseudo-random RGB raster of width * height pixels."""
    return random.Random(seed).randbytes(width * height * 3)


def grey_pixels() -> bytes:
    """256 pixels r = g = b = 0..255: every grey level must survive as is."""
    return b"".join(bytes((v, v, v)) for v in range(256))


# --- the saved program itself -----------------------------------------------

class DocumentAndOracleTests(unittest.TestCase):
    """The saved program's shape, and the oracle pinned before it judges it."""

    def test_the_program_imports_only_the_two_shipped_modules_on_linux(self):
        text = APP.read_text(encoding="utf-8")
        scan = modules.scan(text)
        self.assertFalse(scan.fragment)
        self.assertEqual(tuple(decl.path for decl in scan.imports), EXPECTED_IMPORTS)
        report = diagnostics.check(text, target="linux", file=str(APP))
        self.assertTrue(report["ok"], report["diagnostics"])
        self.assertNotEqual(report.get("kind"), "module")
        self.assertEqual([item["file"] for item in report["modules"]],
                         list(EXPECTED_IMPORTS))
        self.assertNotIn(str(ROOT.resolve()), json.dumps(report["modules"]))
        for target in ("kernel", "user"):
            with self.subTest(target=target):
                report = diagnostics.check(text, target=target, file=str(APP))
                self.assertFalse(report["ok"])
                self.assertTrue(report["diagnostics"])
                self.assertNotIn(str(ROOT.resolve()), json.dumps(report["diagnostics"]))

    def test_the_header_comment_states_the_contract_and_only_fixed_buffers_exist(self):
        text = APP.read_text(encoding="utf-8")
        self.assertTrue(text.lstrip().startswith("<!--"))
        for needle in ("ppm_gray < image.ppm > image.pgm", "P6", "P5",
                       "(77*r + 150*g + 29*b) >> 8", "maxval 255",
                       "ppm_gray: <reason>", "exit status", "Measuring:",
                       "Limits:"):
            self.assertIn(needle, text)
        self.assertIn('<let name="line" type="bytes" length="256"/>', text)
        self.assertIn('<let name="hdr" type="bytes" length="64"/>', text)
        self.assertIn('<let name="pix" type="bytes" length="12288"/>', text)
        self.assertEqual(text.count('type="bytes"'), 3)
        self.assertEqual(text.count("<array "), 1)

    def test_header_line_reader_matches_the_documented_rules(self):
        self.assertEqual(read_header_line(b"", 0), (b"", 0, True, False))
        self.assertEqual(read_header_line(b"P6\n", 0), (b"P6", 3, False, False))
        self.assertEqual(read_header_line(b"P6\r\n", 0), (b"P6", 4, False, False))
        self.assertEqual(read_header_line(b"P6", 0), (b"P6", 2, False, False))
        self.assertEqual(read_header_line(b"a\rb\n", 0), (b"a\rb", 4, False, False))
        self.assertEqual(read_header_line(b"2 1\r\n255\n", 5), (b"255", 9, False, False))
        exact = b"x" * LINE_BYTES + b"\nrest"
        self.assertEqual(read_header_line(exact, 0),
                         (b"x" * LINE_BYTES, LINE_BYTES + 1, False, False))
        over = b"x" * (LINE_BYTES + 1) + b"\nrest"
        self.assertEqual(read_header_line(over, 0),
                         (b"x" * LINE_BYTES, LINE_BYTES + 2, False, True))

    def test_number_and_dimension_rules(self):
        self.assertEqual(parse_u64(b"0"), 0)
        self.assertEqual(parse_u64(b"007"), 7)
        self.assertEqual(parse_u64(str(MASK64).encode()), MASK64)
        for bad in (b"", b" 7", b"7 ", b"+7", b"-7", b"7a", b"a7",
                    str(MASK64 + 1).encode(), b"1" * 40):
            self.assertIsNone(parse_u64(bad))
        for good in (b"4 2", b"4   2", b"04 002"):
            self.assertEqual(parse_dims(good), (4, 2))
        for bad in (b"", b"4", b"4 ", b" 4 2", b"4 2 ", b"4\t2", b"4 2 3",
                    b"a 2", b"4 b", b"4,2", b"-4 2"):
            self.assertIsNone(parse_dims(bad))

    def test_luma_weights_sum_to_256_and_pin_the_three_channels(self):
        self.assertEqual(77 + 150 + 29, 256)
        self.assertEqual(luma(0, 0, 0), 0)
        self.assertEqual(luma(255, 255, 255), 255)
        self.assertEqual((luma(255, 0, 0), luma(0, 255, 0), luma(0, 0, 255)),
                         (76, 149, 28))             # floor of 77, 150, 29 * 255/256
        self.assertEqual(luma(1, 1, 1), 1)          # 256 >> 8 == 1
        self.assertEqual(grey(bytes((255, 0, 0, 0, 255, 0, 0, 0, 255))),
                         bytes((76, 149, 28)))

    def test_recorded_error_results_are_one_ppm_gray_line_each(self):
        for message in ALL_ERRORS:
            self.assertTrue(message.startswith(b"ppm_gray: "))
            self.assertEqual(message.count(b"\n"), 1)
        self.assertEqual(oracle(b""), (2, b"", ERR_TRUNCATED_HEADER))
        self.assertEqual(oracle(b"P3\n1 1\n255\n1 2 3\n"), (2, b"", ERR_NOT_P6))
        self.assertEqual(oracle(b"P6\n1 1\n100\n" + bytes(3)), (2, b"", ERR_MAXVAL))
        self.assertEqual(oracle(b"P6\n0 1\n255\n"), (2, b"", ERR_ZERO_DIMS))
        self.assertEqual(oracle(b"P6\n1 1\n255\n" + bytes(2)),
                         (1, b"P5\n1 1\n255\n", ERR_TRUNCATED_PIXELS))
        self.assertEqual(oracle(b"P6\n1 1\n255\n" + bytes(6)),
                         (1, b"P5\n1 1\n255\n", ERR_TOO_MANY))


# --- the program against the oracle -----------------------------------------

class AppCaseMixin:
    """Run cases on the native build, and on the generated-C build if gcc exists."""

    native: Path
    generated_c: Path | None

    def check(self, stdin: bytes, args: list[str] | None = None) -> None:
        args = list(args or [])
        want = oracle(stdin)
        self.assertEqual(run_binary(self.native, args, stdin), want)
        if self.generated_c is not None:
            self.assertEqual(run_binary(self.generated_c, args, stdin), want)


@unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
class AppBehaviorTests(unittest.TestCase, AppCaseMixin):
    """stdout, stderr and exit status match the oracle for every case."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="htmlk-apps-ppm-")
        work, source = Path(cls._tmp.name), app_source()
        cls.native = build_native(source, work)
        cls.generated_c = build_c(source, work) if GCC else None

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_four_by_two_and_odd_shaped_images(self):
        raster = bytes(range(24))
        self.assertEqual(oracle(ppm(4, 2, raster)),
                         (0, b"P5\n4 2\n255\n" + grey(raster), b""))
        self.check(ppm(4, 2, raster))
        for width, height in ((1, 1), (1, 2), (2, 1), (2, 2), (3, 1), (1, 3),
                              (5, 3), (17, 13), (64, 1), (1, 64)):
            data = ppm(width, height, pattern(width, height, width * 100 + height))
            with self.subTest(size=(width, height)):
                self.check(data)

    def test_grey_levels_and_primary_colours_hit_the_weights(self):
        data = ppm(16, 16, grey_pixels())
        self.assertEqual(oracle(data)[1], b"P5\n16 16\n255\n" + bytes(range(256)))
        self.check(data)
        data = ppm(4, 1, bytes((255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255)))
        self.assertEqual(oracle(data)[1],
                         b"P5\n4 1\n255\n" + bytes((76, 149, 28, 255)))
        self.check(data)

    def test_header_variants_comments_crlf_spaces_and_leading_zeros(self):
        raster = pattern(3, 2, 11)
        for header in (b"# leading\nP6\n3 2\n255\n",
                       b"P6\n# after magic\n3 2\n255\n",
                       b"P6\n3 2\n# after size\n255\n",
                       b"P6\n3 2\n255\n",
                       b"#\n#\nP6\n#\n3 2\n#\n255\n#\n",
                       b"P6\r\n3 2\r\n255\r\n", b"P6\n3 2\r\n255\n",
                       b"P6\r\n3 2\n255\r\n", b"P6\r\n# c\r\n3 2\r\n255\r\n",
                       b"P6\n3   2\n255\n", b"P6\n03 002\n255\n",
                       b"P6\n3 2\n0255\n", b"P6\n0003 0002\n00255\n"):
            with self.subTest(header=header):
                self.check(header + raster)
        # The raster starts after the maxval line: a '#' byte there is data.
        self.check(b"P6\n1 1\n255\n#")

    def test_header_errors_exit_two_with_one_stderr_line(self):
        cases = [
            b"", b"P3\n2 1\n255\n1 2 3 4 5 6\n", b"p6\n2 1\n255\n" + bytes(6),
            b"P6 \n2 1\n255\n" + bytes(6), b"P6\n", b"P6\n2 1\n",
            b"# only comments\n# here\n", b"P6\n\n2 1\n255\n" + bytes(6),
            b"P6\n2\t1\n255\n" + bytes(6), b"P6\n 2 1\n255\n" + bytes(6),
            b"P6\n2 1 \n255\n" + bytes(6), b"P6\n2\n255\n" + bytes(6),
            b"P6\n2 1 0\n255\n" + bytes(6), b"P6\na 1\n255\n" + bytes(6),
            b"P6\n0 1\n255\n" + bytes(6), b"P6\n1 0\n255\n" + bytes(6),
            b"P6\n2 1\n\n" + bytes(6), b"P6\n2 1\nabc\n" + bytes(6),
            b"P6\n2 1\n255 \n" + bytes(6), b"P6\n2 1\n100\n" + bytes(6),
            b"P6\n2 1\n256\n" + bytes(6), b"P6\n2 1\n65535\n" + bytes(12),
            b"P6\n2 1\n0\n" + bytes(6), b"P6\n" + b"2" * 300 + b" 1\n255\n" + bytes(6),
        ]
        for data in cases:
            with self.subTest(stdin=data[:48]):
                result = run_binary(self.native, [], data)
                self.assertEqual(result, oracle(data))
                self.assertEqual(result[:2], (2, b""))
                self.assertIn(result[2], ALL_ERRORS)
                if self.generated_c is not None:
                    self.assertEqual(run_binary(self.generated_c, [], data), result)

    def test_long_comment_lines_are_skipped_but_a_long_header_line_is_refused(self):
        raster = pattern(2, 1, 14)
        long_comment = b"#" + b"c" * 300
        self.check(b"P6\n" + long_comment + b"\n2 1\n255\n" + raster)
        self.check(b"P6\n2 1\n" + long_comment + b"\n255\n" + raster)
        for data in (b"P6\n" + b"2" * 300 + b" 1\n255\n" + bytes(6),
                     b"P6\n" + b"9" * (LINE_BYTES + 1) + b"\n2 1\n255\n"):
            self.assertEqual(run_binary(self.native, [], data), (2, b"", ERR_LONG_LINE))
        exact = b"P6\n" + b"0" * LINE_BYTES + b"\n255\n" + bytes(6)
        self.assertEqual(oracle(exact), (2, b"", ERR_BAD_DIMS))
        self.check(exact)

    def test_a_size_whose_product_overflows_u64_is_refused(self):
        for size in (b"18446744073709551615 2", b"4294967296 4294967296",
                     b"9223372036854775808 3"):
            data = b"P6\n" + size + b"\n255\n"
            with self.subTest(size=size):
                self.assertEqual(oracle(data), (2, b"", ERR_TOO_LARGE))
                self.check(data)
        # A product that fits u64 is accepted even when huge: the empty raster
        # then fails on pixel data, after the output header.
        data = b"P6\n4294967295 2\n255\n"
        self.assertEqual(oracle(data), (1, b"P5\n4294967295 2\n255\n", ERR_ENDED_EARLY))
        self.check(data)

    def test_short_and_long_rasters_are_refused(self):
        # 2x2 pixels is 12 bytes: 0..11 is short, 13..14 leaves a leftover
        # byte or two, 15 and up carries a whole extra pixel.
        for tail in (0, 1, 2, 3, 6, 9, 11, 13, 14, 15, 16, 24):
            data = b"P6\n2 2\n255\n" + bytes(tail)
            with self.subTest(raster=tail):
                result = run_binary(self.native, [], data)
                self.assertEqual(result, oracle(data))
                self.assertEqual(result[0], 1)
        # A leftover byte stops the chunk before any pixel of it is printed;
        # a whole short pixel is printed and then the stream ends early.
        for tail, want in ((13, (1, b"P5\n2 2\n255\n", ERR_TRUNCATED_PIXELS)),
                           (3, (1, b"P5\n2 2\n255\n\x00", ERR_ENDED_EARLY)),
                           (15, (1, b"P5\n2 2\n255\n", ERR_TOO_MANY))):
            self.assertEqual(oracle(b"P6\n2 2\n255\n" + bytes(tail)), want)

    def test_the_4096_pixel_chunk_boundary_streams_and_keeps_partial_output(self):
        width, height = 64, 64                       # exactly 4096 pixels
        raster = pattern(width, height, 15)
        self.check(ppm(width, height, raster))       # exactly one full chunk
        self.assertEqual(oracle(ppm(width, height, raster))[0], 0)
        # A second chunk that fails leaves the first chunk's grey bytes out.
        for extra, err in ((b"\x01", ERR_TRUNCATED_PIXELS),
                           (b"\x01\x02", ERR_TRUNCATED_PIXELS),
                           (b"\x01\x02\x03", ERR_TOO_MANY)):
            data = ppm(width, height, raster + extra)
            with self.subTest(extra=len(extra)):
                want = oracle(data)
                self.assertEqual((want[0], want[2]), (1, err))
                self.assertEqual(len(want[1]), len(b"P5\n64 64\n255\n") + CHUNK_PIXELS)
                self.check(data)
        # One pixel short in the only chunk prints the header and the rest.
        short = ppm(width, height, raster[:-3])
        self.assertEqual(oracle(short), (1, b"P5\n64 64\n255\n" + grey(raster[:-3]),
                                         ERR_ENDED_EARLY))
        self.check(short)

    def test_640x480_and_1920x1080_match_the_oracle_byte_for_byte(self):
        for width, height, seed in ((640, 480, 17), (1920, 1080, 18)):
            data = ppm(width, height, pattern(width, height, seed))
            want = oracle(data)
            header = b"P5\n%d %d\n255\n" % (width, height)
            self.assertEqual(want[0], 0)
            self.assertEqual(len(want[1]), len(header) + width * height)
            with self.subTest(size=(width, height)):
                self.assertEqual(run_binary(self.native, [], data), want)
                if self.generated_c is not None:
                    self.assertEqual(run_binary(self.generated_c, [], data), want)

    def test_4000x3000_image_matches_the_oracle_on_a_sample(self):
        width, height = 4000, 3000
        raster = pattern(width, height, 19)
        data = ppm(width, height, raster)
        rc, out, err = run_binary(self.native, [], data)
        self.assertEqual((rc, err), (0, b""))
        header = b"P5\n4000 3000\n255\n"
        self.assertEqual(out[:len(header)], header)
        self.assertEqual(len(out), len(header) + width * height)
        rng = random.Random(4000)
        picks = [0, 1, 4095, 4096, width * height - 1]
        picks += [rng.randrange(width * height) for _ in range(3000)]
        body = out[len(header):]
        for index in picks:
            want = luma(raster[3 * index], raster[3 * index + 1], raster[3 * index + 2])
            if body[index] != want:
                self.fail("pixel %d: %d != %d" % (index, body[index], want))
        if self.generated_c is not None:
            self.assertEqual(run_binary(self.generated_c, [], data), (rc, out, err))

    def test_changing_the_input_changes_the_output(self):
        first = ppm(2, 1, bytes((1, 2, 3, 4, 5, 6)))
        second = ppm(2, 1, bytes((1, 2, 3, 4, 5, 60)))     # 4 -> 10
        third = ppm(1, 2, bytes((1, 2, 3, 4, 5, 6)))
        outputs = [oracle(data) for data in (first, second, third)]
        self.assertEqual(len(set(outputs)), 3)
        for data in (first, second, third):
            self.check(data)
        # Arguments never change the result: the image carries its own size.
        for args in (["--help"], ["-o", "out.pgm"], ["extra"], [""]):
            with self.subTest(args=args):
                self.assertEqual(run_binary(self.native, args, first),
                                 oracle(first))


# --- the repository CLI on the saved file -----------------------------------

class CliTests(unittest.TestCase):
    """check, fmt --check and run all work on the saved program path."""

    SAMPLE = ppm(4, 2, bytes(range(24)))

    def test_check_and_fmt_check_accept_the_program(self):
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
        result = cli("fmt", "--check", APP.relative_to(ROOT))
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertIn(b"already formatted", result.stdout)

    def test_run_native_matches_the_oracle_on_small_images_and_errors(self):
        cases = [self.SAMPLE, ppm(1, 1, bytes((255, 255, 255))),
                 ppm(16, 16, grey_pixels()),
                 b"P6\n# c\r\n3 2\r\n255\r\n" + pattern(3, 2, 21), b"",
                 b"P3\n1 1\n255\n1 2 3\n", b"P6\n1 1\n100\n" + bytes(3),
                 b"P6\n1 1\n255\n" + bytes(2), b"P6\n1 1\n255\n" + bytes(6),
                 b"P6\n2 2\n255\n" + bytes(3)]
        for stdin in cases:
            with self.subTest(stdin=stdin[:40]):
                result = cli("run", APP.relative_to(ROOT), "--native", stdin=stdin)
                self.assertEqual(result_of(result), oracle(stdin))

    @unittest.skipUnless(HOST and GCC, "generated-C run needs gcc on x86-64 Linux")
    def test_run_and_run_native_agree_byte_for_byte(self):
        cases = [self.SAMPLE, ppm(2, 2, pattern(2, 2, 22)), ppm(2, 1, pattern(2, 1, 23)),
                 b"P6\n2 2\n255\n" + bytes(6), b"P6\n1 1\n255\n" + bytes(6),
                 b"P6\n1 1\n100\n" + bytes(3)]
        for stdin in cases:
            with self.subTest(stdin=stdin[:40]):
                native = cli("run", APP.relative_to(ROOT), "--native", stdin=stdin)
                generated = cli("run", APP.relative_to(ROOT), stdin=stdin)
                self.assertEqual(result_of(generated), result_of(native))
                self.assertEqual(result_of(native), oracle(stdin))


if __name__ == "__main__":
    unittest.main()
