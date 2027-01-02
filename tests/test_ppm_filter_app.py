"""HTMLK's second real application: examples/apps/ppm_filter.html.

What this proves
----------------
* The streaming P6 PPM image filter checks, formats and builds from the
  shipped source with **zero compiler or stdlib changes**, drawing on three
  @stdlib modules (text, fmt, numeric) and the Linux-only ``<read
  mode="bytes" want= eof=>`` / ``<input arg ok>`` / ``<halt code>`` /
  ``<print value length newline="false">`` surface.
* Three independent implementations agree byte for byte on stdout, stderr and
  exit status: the direct x86-64 backend (``--native``), the generated-C
  backend compiled by host ``gcc -O2 -Werror``, and a pure-Python streaming
  oracle written from the documented contract alone.
* The contract's hard cases are pinned: ``#`` comments and arbitrary
  whitespace in the header, CRLF and lone-CR terminators (including the
  one-byte pushback when a lone CR is not followed by LF), leading zeros,
  the 4096-byte header cap, every malformed-header shape (exit 65), the
  width/height/pixel size caps (exit 2), row-granular truncation of the pixel
  stream (exit 3 with the already completed rows kept), trailing bytes after
  the last row (ignored), 1x1, single-row and single-column images, odd
  dimensions, the 12288-byte maximum row, and deterministic >64 KiB images
  (512x512 and others) that cross several stdin refills.
* The four filters use exact integer math: BT.601 luma rounded half up,
  inversion, per-row horizontal mirror, and a 3x3 box blur with replicated
  borders and floor division.

What this does NOT prove
------------------------
* No QEMU boot, Ring3/HKEX run, browser ``/live/`` compile or physical
  hardware: ppm_filter is a Linux userspace application and is refused by the
  kernel and Ring3 targets by design (checked statically here; the user target
  names ``HK211_TARGET``).
* No general performance guarantee. One host's timings and max RSS are
  recorded in the PR notes, not asserted as thresholds here.
* The ``--native`` leg needs an x86-64 Linux host and the generated-C leg needs
  ``gcc``; each leg skips with its reason where that tool is absent.
"""
from __future__ import annotations

import hashlib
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

from compiler import modules, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402

APP = ROOT / "examples" / "apps" / "ppm_filter.html"
HTMLK = ROOT / "scripts" / "htmlk.py"
GCC = shutil.which("gcc")
HOST_RUNS_NATIVE = (sys.platform.startswith("linux")
                    and platform.machine() == "x86_64")

MAX_W = 4096
MAX_H = 8192
MAX_PIXELS = 16_777_216
ROW_CAP = 12288
HEADER_MAX = 4096
U64_MAX = (1 << 64) - 1
USAGE = b"usage: ppm_filter <filter: 1=grayscale 2=invert 3=hflip 4=blur>\n"
BAD_HEADER = b"ppm_filter: bad P6 header\n"
TOO_LARGE = b"ppm_filter: image too large\n"
TRUNCATED = b"ppm_filter: truncated pixel data\n"


# ---------------------------------------------------------------------------
# Independent Python streaming oracle (stdlib only, no compiler imports)
# ---------------------------------------------------------------------------

class _BadHeader(Exception):
    """The contract classifies every malformed P6 header as exit 65."""


def _oracle_selector(argv: list[str]) -> int | None:
    """argv[1] through the Linux ``<input type="u64" arg="1" ok="has">`` rule.

    Surrounding ASCII whitespace is ignored, the remaining token must be a
    non-empty unsigned decimal integer that fits in u64 (no sign), and later
    argv entries are not inspected because the language exposes no argc.
    """
    if not argv:
        return None
    token = argv[0].strip(" \t\n\v\f\r")
    if not token or any(c < "0" or c > "9" for c in token):
        return None
    value = int(token)
    if value > U64_MAX or not 1 <= value <= 4:
        return None
    return value


def _oracle_header(data: bytes) -> tuple[int, int, int | None, int]:
    """Mirror the documented P6 header state machine over ``data``.

    Returns (width, height, pending_pixel_byte_or_None, next_data_offset).
    """
    pos = 0
    consumed = 0

    def getb() -> int:
        nonlocal pos, consumed
        if consumed >= HEADER_MAX:
            return -2
        if pos >= len(data):
            return -1
        byte = data[pos]
        pos += 1
        consumed += 1
        return byte

    def is_ws(c: int) -> bool:
        return c == 32 or 9 <= c <= 13

    def skip_sep(c: int) -> int:
        x = c
        while True:
            if x < 0:
                return x
            if x == 35:  # '#': comment through LF
                x = getb()
                while x >= 0 and x != 10:
                    x = getb()
                if x == 10:
                    x = getb()
            elif is_ws(x):
                x = getb()
            else:
                return x

    def read_uint(c: int) -> tuple[int, int | None]:
        if c < 0:
            return c, None
        x, acc, digits, ok = c, 0, 0, True
        while 48 <= x <= 57 and digits < 20 and ok:
            dig = x - 48
            if acc > 1844674407370955161 or (acc == 1844674407370955161 and dig > 5):
                ok = False
            else:
                acc = acc * 10 + dig
                digits += 1
                x = getb()
        if not ok or digits == 0:
            return -3, None
        if 48 <= x <= 57:
            return -3, None
        return x, acc

    c = getb()
    if c != ord("P"):
        raise _BadHeader
    c = getb()
    if c != ord("6"):
        raise _BadHeader
    c = getb()
    if c < 0:
        raise _BadHeader
    if not is_ws(c) and c != 35:
        raise _BadHeader
    c = skip_sep(c)
    c, width = read_uint(c)
    if c < 0:
        raise _BadHeader
    c = skip_sep(c)
    c, height = read_uint(c)
    if c < 0:
        raise _BadHeader
    c = skip_sep(c)
    c, maxval = read_uint(c)
    if c < 0:
        raise _BadHeader
    if maxval != 255:
        raise _BadHeader
    if not is_ws(c):
        raise _BadHeader
    pending: int | None = None
    if c == 13:  # CR: CRLF is one terminator, otherwise the next byte is pixel data
        c = getb()
        if c == 10:
            return width, height, pending, pos
        if c == -2:
            raise _BadHeader
        if c >= 0:
            pending = c
    return width, height, pending, pos


def _blur_row(prev: bytes, cur: bytes, nxt: bytes, width: int) -> bytes:
    out = bytearray(width * 3)
    for x in range(width):
        xl = max(x - 1, 0) * 3
        xm = x * 3
        xr = min(x + 1, width - 1) * 3
        for c in range(3):
            total = (prev[xl + c] + prev[xm + c] + prev[xr + c]
                     + cur[xl + c] + cur[xm + c] + cur[xr + c]
                     + nxt[xl + c] + nxt[xm + c] + nxt[xr + c])
            out[xm + c] = total // 9
    return bytes(out)


def _oracle_rows(sel: int, stream: bytes, width: int, height: int,
                 complete: int) -> bytes:
    """Apply ``sel`` and return output rows for the ``complete`` input rows."""
    rb = width * 3
    out = bytearray()
    if sel == 1:
        for i in range(0, complete * rb, 3):
            y = (299 * stream[i] + 587 * stream[i + 1]
                 + 114 * stream[i + 2] + 500) // 1000
            out += bytes((y, y, y))
    elif sel == 2:
        out += bytes(255 - v for v in stream[:complete * rb])
    elif sel == 3:
        for row in range(complete):
            base = row * rb
            for x in range(width - 1, -1, -1):
                out += stream[base + x * 3:base + x * 3 + 3]
    elif sel == 4:
        if height == 1:
            if complete >= 1:
                row0 = stream[:rb]
                out += _blur_row(row0, row0, row0, width)
            return bytes(out)
        if complete < 2:
            return b""
        emitted = height if complete == height else complete - 1
        for y in range(emitted):
            cur = stream[y * rb:(y + 1) * rb]
            prev = stream[(y - 1) * rb:y * rb] if y > 0 else cur
            nxt = (stream[(y + 1) * rb:(y + 2) * rb]
                   if y + 1 < complete else cur)
            out += _blur_row(prev, cur, nxt, width)
    else:  # pragma: no cover - selector is validated first
        raise AssertionError(sel)
    return bytes(out)


def oracle(data: bytes, argv: list[str]) -> tuple[int, bytes, bytes]:
    """Contract oracle returning (exit code, stdout bytes, stderr bytes)."""
    sel = _oracle_selector(argv)
    if sel is None:
        return 64, b"", USAGE
    try:
        width, height, pending, offset = _oracle_header(data)
    except _BadHeader:
        return 65, b"", BAD_HEADER
    if width == 0 or height == 0:
        return 65, b"", BAD_HEADER
    if width > MAX_W or height > MAX_H or width * height > MAX_PIXELS:
        return 2, b"", TOO_LARGE
    rb = width * 3
    header = b"P6\n%d %d\n255\n" % (width, height)
    if pending is not None:
        stream = bytes([pending]) + data[offset:]
    else:
        stream = data[offset:]
    total = width * height * 3
    complete = min(height, len(stream) // rb)
    truncated = len(stream) < total
    out = bytearray(header)
    out += _oracle_rows(sel, stream, width, height, complete)
    if truncated:
        return 3, bytes(out), TRUNCATED
    return 0, bytes(out), b""


# ---------------------------------------------------------------------------
# Deterministic image generator (also the benchmark workload source)
# ---------------------------------------------------------------------------

def make_pixels(width: int, height: int, seed: int) -> bytes:
    """Deterministic RGB bytes: a smooth gradient XOR pseudo-random noise.

    The gradient gives the blur and grayscale filters structured neighbours,
    while the seeded noise covers the full 0..255 range in every channel.
    ``random.Random(seed)`` is fixed across CPython releases for this call.
    """
    rng = random.Random(seed)
    noise = rng.randbytes(width * height * 3)
    out = bytearray(width * height * 3)
    for y in range(height):
        for x in range(width):
            base = (y * width + x) * 3
            out[base] = ((x * 255) // max(width - 1, 1)) ^ noise[base]
            out[base + 1] = ((y * 255) // max(height - 1, 1)) ^ noise[base + 1]
            out[base + 2] = (((x + y) * 127) // max(width + height - 2, 1)) ^ noise[base + 2]
    return bytes(out)


def make_ppm(width: int, height: int, seed: int) -> bytes:
    pixels = make_pixels(width, height, seed)
    return b"P6\n%d %d\n255\n" % (width, height) + pixels


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def run_program(binary: Path, data: bytes, argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([str(binary), *argv], input=data,
                          capture_output=True, timeout=60, check=False)


def cli(*args: str | Path, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HTMLK), *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=timeout)


def _observed(done: subprocess.CompletedProcess) -> tuple[int, bytes, bytes]:
    return done.returncode, done.stdout, done.stderr


def parse_p6(data: bytes) -> tuple[int, int, bytes]:
    """Split a canonical output PPM into (width, height, raster bytes)."""
    parts = data.split(b"\n", 3)
    if len(parts) != 4 or parts[0] != b"P6":
        raise AssertionError("not a canonical P6 output: %r" % data[:40])
    width, height = (int(v) for v in parts[1].split(b" "))
    if parts[2] != b"255":
        raise AssertionError("maxval must be 255: %r" % parts[2])
    return width, height, parts[3]


# ---------------------------------------------------------------------------
# Static checks: source, formatting, modules and CLI build
# ---------------------------------------------------------------------------

class PpmFilterStaticTests(unittest.TestCase):
    def test_check_succeeds_with_the_three_resolved_stdlib_modules(self) -> None:
        done = cli("check", APP, "--json")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual([item["file"] for item in report["modules"]],
                         ["@stdlib/text.html", "@stdlib/fmt.html",
                          "@stdlib/numeric.html"])
        for item in report["modules"]:
            self.assertTrue(item["file"].startswith("@stdlib/"))

    def test_shipped_app_is_canonically_formatted(self) -> None:
        done = cli("fmt", "--check", APP)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("already formatted", done.stdout)

    def test_non_linux_targets_refuse_the_app(self) -> None:
        for target in ("user", "kernel"):
            with self.subTest(target=target):
                done = cli("check", APP, "--target", target, "--json")
                self.assertNotEqual(done.returncode, 0)
                report = json.loads(done.stdout)
                self.assertFalse(report["ok"])
                self.assertTrue(report["diagnostics"])
                if target == "user":
                    codes = {d["code"] for d in report["diagnostics"]}
                    self.assertIn("HK211_TARGET", codes)

    @unittest.skipUnless(HOST_RUNS_NATIVE, "executes x86-64 Linux machine code")
    def test_documented_cli_native_build_and_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "ppm_filter"
            built = cli("build", APP, "--native", "--out", binary)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            self.assertTrue(binary.is_file())
            data = make_ppm(4, 3, 7)
            expected = oracle(data, ["2"])
            observed = _observed(run_program(binary, data, ["2"]))
            self.assertEqual(observed, expected)


# ---------------------------------------------------------------------------
# Three-way differential contract: native == generated C == Python oracle
# ---------------------------------------------------------------------------

@unittest.skipUnless(HOST_RUNS_NATIVE, "executes x86-64 Linux machine code")
class PpmFilterDifferentialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        work = Path(cls.tmp.name)
        source = APP.read_text(encoding="utf-8")
        composed = modules.prepare(source, path=str(APP)).text
        cls.native_bin = work / "ppm_filter_n"
        native_x86.compile_source(composed).write(cls.native_bin)
        cls.c_bin: Path | None = None
        if GCC is not None:
            c_source = work / "ppm_filter.c"
            c_source.write_text(compile_html(composed, target="linux"), encoding="utf-8")
            cls.c_bin = work / "ppm_filter_c"
            built = subprocess.run(
                [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 str(c_source), "-o", str(cls.c_bin)],
                capture_output=True, text=True, timeout=180, check=False)
            if built.returncode != 0:
                raise AssertionError("gcc rejected the generated C:\n" + built.stderr)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def assert_three_way(self, data: bytes, argv: list[str],
                         *, c_required: bool = True) -> tuple[int, bytes, bytes]:
        expected = oracle(data, argv)
        observed = _observed(run_program(self.native_bin, data, argv))
        self.assertEqual(observed, expected)
        if self.c_bin is not None:
            c_observed = _observed(run_program(self.c_bin, data, argv))
            self.assertEqual(c_observed, expected)
        elif c_required:
            self.skipTest("gcc is not installed: generated-C differential leg unavailable")
        return expected

    # -- hand-checked outputs ------------------------------------------------

    def test_hand_checked_2x2_image_all_four_filters(self) -> None:
        pixels = bytes([
            10, 20, 30, 40, 50, 60,
            70, 80, 90, 100, 110, 120,
        ])
        data = b"P6\n2 2\n255\n" + pixels
        header = b"P6\n2 2\n255\n"
        expected = {
            "1": bytes([
                18, 18, 18, 48, 48, 48,
                78, 78, 78, 108, 108, 108,
            ]),
            "2": bytes([
                245, 235, 225, 215, 205, 195,
                185, 175, 165, 155, 145, 135,
            ]),
            "3": bytes([
                40, 50, 60, 10, 20, 30,
                100, 110, 120, 70, 80, 90,
            ]),
            "4": bytes([
                40, 50, 60, 50, 60, 70,
                60, 70, 80, 70, 80, 90,
            ]),
        }
        for sel, raster in expected.items():
            with self.subTest(sel=sel):
                result = self.assert_three_way(data, [sel])
                self.assertEqual(result, (0, header + raster, b""))
                width, height, out_raster = parse_p6(result[1])
                self.assertEqual((width, height), (2, 2))
                self.assertEqual(out_raster, raster)

    # -- small geometries and every filter -----------------------------------

    def test_one_pixel_single_row_single_column_and_odd_dimensions(self) -> None:
        geometries = [
            (1, 1, 11),
            (5, 1, 12),
            (1, 4, 13),
            (7, 5, 14),
            (3, 3, 15),
        ]
        for width, height, seed in geometries:
            data = make_ppm(width, height, seed)
            for sel in ("1", "2", "3", "4"):
                with self.subTest(width=width, height=height, sel=sel):
                    result = self.assert_three_way(data, [sel])
                    self.assertEqual(result[0], 0)
                    self.assertEqual(result[2], b"")
                    out_w, out_h, raster = parse_p6(result[1])
                    self.assertEqual((out_w, out_h), (width, height))
                    self.assertEqual(len(raster), width * height * 3)

    def test_filters_compose_and_conserve_shape(self) -> None:
        # Independent identities of the contract, checked through the oracle.
        pixels = make_pixels(6, 4, 21)
        data = b"P6\n6 4\n255\n" + pixels
        inverted = self.assert_three_way(data, ["2"])[1]
        self.assertEqual(parse_p6(inverted)[2], bytes(255 - v for v in pixels))
        # Invert twice: feed the inverted image back as an input PPM.
        twice = self.assert_three_way(inverted, ["2"])[1]
        self.assertEqual(parse_p6(twice)[2], pixels)
        # Horizontal flip twice restores every row.
        flipped = self.assert_three_way(data, ["3"])[1]
        restored = self.assert_three_way(flipped, ["3"])[1]
        self.assertEqual(parse_p6(restored)[2], pixels)
        # Grayscale output has r == g == b in every pixel.
        gray = parse_p6(self.assert_three_way(data, ["1"])[1])[2]
        for i in range(0, len(gray), 3):
            self.assertEqual(gray[i], gray[i + 1])
            self.assertEqual(gray[i], gray[i + 2])

    # -- header acceptance -----------------------------------------------------

    def test_header_comments_whitespace_crlf_and_leading_zeros(self) -> None:
        width, height = 3, 2
        pixels = make_pixels(width, height, 31)
        variants = [
            b"P6\n3 2\n255\n",
            b"P6 3 2 255 ",
            b"P6\t3\t2\t255\t",
            b"P6\v3\f2\r255\r",
            b"P6\r\n3 2\r\n255\r\n",
            b"P6\n# full line comment\n3 2\n255\n",
            b"P6 # magic comment\n3#width comment\n2\n255\n",
            b"P6\n3 2\n# before maxval\n255\n",
            b"P6\n# comment with CR\r inside\n#\n3 2 255\n",
            b"P6\n03 002 0255\n",
            b"P6\n0000000000000000003 2 255\n",
        ]
        canonical = b"P6\n3 2\n255\n"
        for index, header in enumerate(variants):
            data = header + pixels
            for sel in ("1", "2", "3", "4"):
                with self.subTest(case=index, header=header, sel=sel):
                    result = self.assert_three_way(data, [sel])
                    self.assertEqual(result[0], 0, (header, result))
                    self.assertEqual(result[2], b"")
                    self.assertTrue(result[1].startswith(canonical))

    def test_crlf_terminator_body_and_mixed_line_endings(self) -> None:
        pixels = make_pixels(4, 3, 41)
        cases = [
            b"P6\r\n4 3\r\n255\r\n" + pixels,
            b"P6 4 3 255\r\n" + pixels,
            b"P6\r4\r3\r255\r\n" + pixels,
        ]
        for index, data in enumerate(cases):
            for sel in ("1", "2", "3", "4"):
                with self.subTest(case=index, sel=sel):
                    result = self.assert_three_way(data, [sel])
                    self.assertEqual(result[0], 0)
                    self.assertEqual(result[2], b"")

    def test_lone_cr_terminator_pushes_back_or_consumes_lf(self) -> None:
        width, height = 2, 2
        pixels = make_pixels(width, height, 51)
        # The first pixel byte must not be LF for the pushback path.
        self.assertNotEqual(pixels[0], 10)
        pushed = b"P6 2 2 255\r" + pixels
        plain = b"P6\n2 2\n255\n" + pixels
        for sel in ("1", "2", "3", "4"):
            with self.subTest(path="pushback", sel=sel):
                result = self.assert_three_way(pushed, [sel])
                self.assertEqual(result[0], 0)
                self.assertEqual(result[1][:11], b"P6\n2 2\n255\n")
                self.assertEqual(len(parse_p6(result[1])[2]), width * height * 3)
                # The pushed-back byte is pixel data, so the image matches the
                # same raster after an ordinary newline-terminated header.
                self.assertEqual(result, oracle(plain, [sel]))
        # CR immediately followed by LF is one CRLF terminator: the LF is
        # consumed with the CR and is not pixel data, so the image is intact.
        crlf = b"P6 2 2 255\r\n" + pixels
        for sel in ("1", "2", "3", "4"):
            with self.subTest(path="crlf", sel=sel):
                result = self.assert_three_way(crlf, [sel])
                pushed_result = oracle(pushed, [sel])
                self.assertEqual(result, pushed_result)
                self.assertEqual(result[0], 0)
        # One byte short after that CRLF terminator truncates the stream.
        short = b"P6 2 2 255\r\n" + pixels[:len(pixels) - 1]
        for sel in ("1", "2", "3", "4"):
            with self.subTest(path="crlf-short", sel=sel):
                result = self.assert_three_way(short, [sel])
                self.assertEqual(result[0], 3)
                self.assertEqual(result[2], TRUNCATED)

    def test_header_at_the_4096_byte_limit_is_accepted_and_4097_rejected(self) -> None:
        pixels = make_pixels(2, 2, 61)
        fixed = b"P6\n#\n2 2\n255\n"
        ok_comment = b"x" * (HEADER_MAX - len(fixed))
        ok_header = b"P6\n#" + ok_comment + b"\n2 2\n255\n"
        self.assertEqual(len(ok_header), HEADER_MAX)
        result = self.assert_three_way(ok_header + pixels, ["1"])
        self.assertEqual(result[0], 0)
        self.assertEqual(parse_p6(result[1])[2], oracle(b"P6\n2 2\n255\n" + pixels, ["1"])[1][11:])

        long_header = b"P6\n#" + ok_comment + b"x\n2 2\n255\n"
        self.assertEqual(len(long_header), HEADER_MAX + 1)
        rejected = self.assert_three_way(long_header + pixels, ["1"])
        self.assertEqual(rejected, (65, b"", BAD_HEADER))

        # A header of exactly 4096 bytes ending in CR at the cap: peeking the
        # byte after CR would be byte 4097, so it is a bad header.
        cr_header = b"P6\n#" + b"y" * (HEADER_MAX - len(fixed)) + b"\n2 2\n255\r"
        self.assertEqual(len(cr_header), HEADER_MAX)
        rejected_cr = self.assert_three_way(cr_header + pixels, ["1"])
        self.assertEqual(rejected_cr, (65, b"", BAD_HEADER))

    # -- header rejection (exit 65) -------------------------------------------

    def test_bad_headers_exit_65_with_empty_stdout(self) -> None:
        pixels = make_pixels(2, 2, 71)
        bad = [
            b"",
            b"P",
            b"P6",
            b"P6\n",
            b"P5\n2 2\n255\n" + pixels,
            b"P3\n2 2\n255\n" + pixels,
            b"p6\n2 2\n255\n" + pixels,
            b"P62 2\n255\n" + pixels,
            b"P6\nx 2\n255\n" + pixels,
            b"P6\n2 x\n255\n" + pixels,
            b"P6\n2 2 x\n" + pixels,
            b"P6\n2 2 254\n" + pixels,
            b"P6\n2 2 256\n" + pixels,
            b"P6\n2 2 65535\n" + pixels,
            b"P6\n2 2 0\n" + pixels,
            b"P6\n-2 2 255\n" + pixels,
            b"P6\n2 -2 255\n" + pixels,
            b"P6\n2 2 -255\n" + pixels,
            b"P6\n2 2 255",                       # missing terminator (EOF)
            b"P6\n2 2 255#c\n" + pixels,          # '#' cannot terminate maxval
            b"P6\n2 2 255x" + pixels,             # 'x' cannot terminate maxval
            b"P6\n2 2 255\x00" + pixels,          # NUL is not whitespace
            b"P6\n0 2\n255\n" + pixels,
            b"P6\n2 0\n255\n" + pixels,
            b"P6\n0 0\n255\n" + pixels,
            b"P6\n2 2 255 "[:9],                 # truncated mid-header
            b"P6\n18446744073709551616 2\n255\n" + pixels,
            b"P6\n2 2 18446744073709551616\n" + pixels,
            b"P6\n000000000000000000001 2\n255\n" + pixels,
            b"P6\n2 2 0000000000000000000255\n" + pixels,
            b"P6\n# unterminated comment",
            b"P6\n#" + b"z" * 5000 + b"\n2 2\n255\n" + pixels,
        ]
        for index, data in enumerate(bad):
            with self.subTest(case=index, data=data[:40]):
                result = self.assert_three_way(data, ["1"])
                self.assertEqual(result, (65, b"", BAD_HEADER))
        # Header only (no pixel bytes) is a valid header then a truncated stream.
        for sel in ("1", "2", "3", "4"):
            with self.subTest(sel=sel):
                result = self.assert_three_way(b"P6\n2 2 255 \n", [sel])
                self.assertEqual(result, (3, b"P6\n2 2\n255\n", TRUNCATED))

    # -- size caps (exit 2) ----------------------------------------------------

    def test_image_too_large_exits_2_before_pixels(self) -> None:
        cases = [
            b"P6\n4097 1\n255\n",
            b"P6\n1 8193\n255\n",
            b"P6\n4097 8193\n255\n",
            b"P6\n4096 4097\n255\n",
            b"P6\n5000 5000\n255\n",
        ]
        for index, data in enumerate(cases):
            with self.subTest(case=index):
                result = self.assert_three_way(data, ["1"])
                self.assertEqual(result, (2, b"", TOO_LARGE))
        # A 20-digit token that fits u64 is a valid header number, not a syntax
        # error: the dimension caps then reject it with exit 2.
        for token in (b"18446744073709551615", b"9999999999999999999"):
            with self.subTest(token=token):
                result = self.assert_three_way(b"P6\n" + token + b" 1\n255\n", ["1"])
                self.assertEqual(result, (2, b"", TOO_LARGE))
        # Exactly at both bounds is a valid size; the absent pixels then truncate.
        for header, width, height in (
                (b"P6\n4096 1\n255\n", 4096, 1),
                (b"P6\n1 8192\n255\n", 1, 8192),
                (b"P6\n4096 4096\n255\n", 4096, 4096),
                (b"P6\n8192 2048\n255\n", 8192, 2048)):
            with self.subTest(width=width, height=height):
                result = self.assert_three_way(header, ["1"])
                if width > MAX_W or width * height > MAX_PIXELS:
                    self.assertEqual(result, (2, b"", TOO_LARGE))
                else:
                    self.assertEqual(result, (3, b"P6\n%d %d\n255\n" % (width, height), TRUNCATED))

    # -- selector errors (exit 64) ---------------------------------------------

    def test_cli_argument_errors_exit_64_and_valid_forms_exit_0(self) -> None:
        data = make_ppm(2, 2, 81)
        invalid = [[], [""], ["0"], ["5"], ["-1"], ["+1"], ["1x"], ["0x1"],
                   ["1 2"], ["999999999999999999999999"], ["18446744073709551616"]]
        for argv in invalid:
            with self.subTest(argv=argv):
                self.assertEqual(self.assert_three_way(data, argv),
                                 (64, b"", USAGE))
        for argv in (["1"], [" 2"], ["3 "], ["\t4\r"], ["0001"],
                     ["2", "ignored-extra-argument"]):
            with self.subTest(argv=argv):
                result = self.assert_three_way(data, argv)
                self.assertEqual(result[0], 0)
                self.assertEqual(result[2], b"")

    # -- truncation and trailing data ------------------------------------------

    def test_truncated_pixel_stream_keeps_complete_rows_and_exits_3(self) -> None:
        width, height = 3, 3
        rb = width * 3
        pixels = make_pixels(width, height, 91)
        header = b"P6\n3 3\n255\n"
        for present in (0, 1, rb, rb + 1, 2 * rb, 2 * rb + rb - 1):
            for sel in ("1", "2", "3", "4"):
                with self.subTest(present=present, sel=sel):
                    result = self.assert_three_way(header + pixels[:present], [sel])
                    self.assertEqual(result[0], 3)
                    self.assertEqual(result[2], TRUNCATED)
                    out_w, out_h, raster = parse_p6(result[1])
                    self.assertEqual((out_w, out_h), (width, height))
                    self.assertEqual(len(raster) % rb, 0)
        # Row count kept before the failure: pointwise filters keep every
        # complete row, blur needs one row of lookahead so keeps complete-1.
        for sel in ("1", "2", "3"):
            result = self.assert_three_way(header + pixels[:2 * rb + 1], [sel])
            self.assertEqual(len(parse_p6(result[1])[2]), 2 * rb)
        result = self.assert_three_way(header + pixels[:2 * rb + 1], ["4"])
        self.assertEqual(len(parse_p6(result[1])[2]), 1 * rb)
        # Blur with only one row of a 3-row image cannot emit any row yet.
        result = self.assert_three_way(header + pixels[:rb], ["4"])
        self.assertEqual(result[1], header)
        # 1x1 blur with no raster byte is truncated before any output.
        result = self.assert_three_way(b"P6\n1 1\n255\n", ["4"])
        self.assertEqual(result, (3, b"P6\n1 1\n255\n", TRUNCATED))
        # 1x1 with exactly one pixel succeeds.
        result = self.assert_three_way(b"P6\n1 1\n255\n\x01\x02\x03", ["4"])
        self.assertEqual(result, (0, b"P6\n1 1\n255\n\x01\x02\x03", b""))

    def test_trailing_bytes_after_complete_image_are_ignored(self) -> None:
        width, height = 4, 3
        data = make_ppm(width, height, 101)
        for sel in ("1", "2", "3", "4"):
            with self.subTest(sel=sel):
                baseline = self.assert_three_way(data, [sel])
                self.assertEqual(baseline[0], 0)
                for tail in (b"\x00", b"extra junk\n", bytes(range(256)) * 300):
                    result = self.assert_three_way(data + tail, [sel])
                    self.assertEqual(result, baseline)

    # -- boundaries and realistic multi-chunk images ---------------------------

    def test_max_width_row_12288_and_tall_narrow_images(self) -> None:
        wide = make_ppm(MAX_W, 2, 111)
        self.assertEqual(len(wide), len(b"P6\n4096 2\n255\n") + 2 * ROW_CAP)
        for sel in ("1", "2", "3", "4"):
            with self.subTest(image="4096x2", sel=sel):
                result = self.assert_three_way(wide, [sel])
                self.assertEqual(result[0], 0)
                self.assertEqual(len(parse_p6(result[1])[2]), 2 * ROW_CAP)
        tall = make_ppm(1, 130, 112)   # 130 rows: crosses the blur rotation cycle
        for sel in ("1", "2", "3", "4"):
            with self.subTest(image="1x130", sel=sel):
                result = self.assert_three_way(tall, [sel])
                self.assertEqual(result[0], 0)
                self.assertEqual(len(parse_p6(result[1])[2]), 130 * 3)

    def test_blur_rotation_cycles_across_heights(self) -> None:
        # Heights 1..9 pin the a/b/c rotation and the final duplicated row.
        for height in range(1, 10):
            data = make_ppm(5, height, 120 + height)
            with self.subTest(height=height):
                result = self.assert_three_way(data, ["4"])
                self.assertEqual(result[0], 0)
                out_w, out_h, raster = parse_p6(result[1])
                self.assertEqual((out_w, out_h), (5, height))
                self.assertEqual(len(raster), 5 * height * 3)

    def test_realistic_512x512_image_three_ways_for_every_filter(self) -> None:
        data = make_ppm(512, 512, 20270103)
        self.assertEqual(len(data), len(b"P6\n512 512\n255\n") + 512 * 1536)
        self.assertGreater(len(data), 64 * 1024 * 11)
        for sel in ("1", "2", "3", "4"):
            with self.subTest(sel=sel):
                result = self.assert_three_way(data, [sel])
                self.assertEqual(result[0], 0)
                self.assertEqual(result[2], b"")
                out_w, out_h, raster = parse_p6(result[1])
                self.assertEqual((out_w, out_h), (512, 512))
                self.assertEqual(len(raster), 512 * 512 * 3)

    def test_odd_width_multi_refill_image_three_ways(self) -> None:
        data = make_ppm(137, 500, 777)
        self.assertGreater(len(data), 64 * 1024 * 3)
        for sel in ("1", "2", "3", "4"):
            with self.subTest(sel=sel):
                result = self.assert_three_way(data, [sel])
                self.assertEqual(result[0], 0)
                self.assertEqual(result[2], b"")
                self.assertEqual(len(parse_p6(result[1])[2]), 137 * 500 * 3)

    def test_deterministic_golden_image_three_ways(self) -> None:
        data = make_ppm(64, 48, 31337)
        self.assertEqual(len(data), 13 + 64 * 48 * 3)
        self.assertEqual(hashlib.sha256(data).hexdigest()[:16], "ef4293fdd24113a9")
        for sel in ("1", "2", "3", "4"):
            with self.subTest(sel=sel):
                result = self.assert_three_way(data, [sel])
                self.assertEqual(result[0], 0)
                self.assertEqual(hashlib.sha256(result[1]).hexdigest()[:16],
                                 hashlib.sha256(oracle(data, [sel])[1]).hexdigest()[:16])


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--emit":
        # Reproduce the benchmark workload without committing a large fixture:
        #   python3 tests/test_ppm_filter_app.py --emit 1024 768 20270103 > img.ppm
        sys.stdout.buffer.write(make_ppm(int(sys.argv[2]), int(sys.argv[3]),
                                         int(sys.argv[4])))
    else:
        unittest.main()
