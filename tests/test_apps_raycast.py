"""``examples/apps/raycast.html``: a fixed-point ray caster, vs a Python oracle.

The program is a real HTMLK application: it renders one fixed 160x90 scene
(a checkerboard ground plane, three coloured spheres, one directional light
and hard shadow rays) in Q16.16 fixed point with i64 arithmetic and writes a
binary P6 PPM image to stdout.  It imports only ``@stdlib/math.html``
(``isqrt_u64``) and needs no compiler, IR or stdlib change.

Contract pinned here: stdout is ``P6\\n160 90\\n255\\n`` (14 bytes) then
160 * 90 * 3 = 43,200 raster bytes, row-major, one r g b triple per pixel,
43,214 bytes in all; stderr is empty; exit status is 0; arguments are
ignored and stdin is not read.  The camera sits at (0, 91750, -163840)
(looking +z) and casts, for pixel (px, py), the direction
``(sx, sy, 65536)`` with ``sx = (2*px + 1 - 160) * 65536 / 160`` and
``sy = (89 - 2*py) * 65536 / 160``; one directional light points along
``(26149, 55567, -22880)``; intensity is ``16384 + max(n . L, 0) * 49152 /
65536`` and a colour is ``base * intensity / 65536``; the plane is a 1-unit
checkerboard of base 70/220 grey, the sky is ``(30 + up, 45 + up, 70 + 2*up)``
with ``up = 89 - py``, and any sphere hit by the shadow ray (origin offset by
normal / 1024) zeroes the Lambert term.  Division truncates toward zero and
the checkerboard floor adjusts negative coordinates by hand.  The output is
deterministic, so its sha256 and a few pixels are pinned.

The oracle below is written from that contract alone, not from the program.
The saved file is compiled with the direct x86-64 backend and run, and its
stdout, stderr and exit status are compared with the oracle byte for byte;
the generated-C Linux build is compared too when gcc is available (skipped
otherwise).  The CLI cases run ``check``, ``fmt --check``, ``build --native``
and the documented ``run`` refusal.

Measured on 2027-01-03 on an x86-64 Linux VM with the direct native build
(4,029-byte ELF, no C compiler): 30 runs after 3 warmups, stdout to
/dev/null, timed with ``time.perf_counter`` around ``subprocess.Popen`` and
``wait``, sampling ``/proc/<pid>/status`` VmHWM while the child ran.  Median
wall time 1.26 ms (min 1.22, max 1.45), child utime + stime 1.21 ms, VmHWM
56-64 KiB.  ``htmlk run --native`` refuses the 43,214-byte output because it
passes the 16 KiB run-result cap, so the built binary is run directly.  These
are single-host observations, not a guarantee.
"""
from __future__ import annotations

import hashlib
import json
import math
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

APP = ROOT / "examples/apps/raycast.html"
HTMLK = ROOT / "scripts/htmlk.py"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"

Q = 65536
WIDTH, HEIGHT = 160, 90
HEADER = b"P6\n160 90\n255\n"
RASTER_BYTES = WIDTH * HEIGHT * 3
TOTAL_BYTES = len(HEADER) + RASTER_BYTES
EXPECTED_SHA256 = "67e75f43f6571074639071adced62975decdbc8d891da46a5620c76f538b5020"
EXPECTED_IMPORTS = ("@stdlib/math.html",)

# The Q16.16 scene (1.0 = 65536), written from the contract comment.
TMAX = 40 * Q
CAMX, CAMY, CAMZ = 0, 91750, -163840
Lx, Ly, Lz = 26149, 55567, -22880
SPHERES = (
    (-85197, 58982, 144179, 58982, 220, 60, 60),
    (58982, 39322, 104858, 39322, 60, 200, 80),
    (6554, 22938, 58982, 22938, 70, 110, 230),
)
AMBIENT, LAMBERT = 16384, 49152
PIXEL_MIX = {"sky": 7463, "plane": 5462, "sphere": 1475}


# --- the oracle, from the contract alone -------------------------------------

def tdiv(a: int, b: int) -> int:
    """Integer division truncating toward zero, as i64 ``/`` does."""
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def floor_q(x: int) -> int:
    """floor(x / 65536) for a Q16.16 value, without a signed shift."""
    f = tdiv(x, Q)
    if x < 0 and x != f * Q:
        f -= 1
    return f


def hit_sphere(sphere: tuple[int, ...], origin: tuple[int, int, int],
               direction: tuple[int, int, int]) -> int:
    """Smaller positive root in Q16.16, or -1 when the ray misses."""
    ox, oy, oz = origin
    dx, dy, dz = direction
    cx, cy, cz, r = sphere[0], sphere[1], sphere[2], sphere[3]
    ocx, ocy, ocz = ox - cx, oy - cy, oz - cz
    a = dx * dx + dy * dy + dz * dz
    b = 2 * (ocx * dx + ocy * dy + ocz * dz)
    c = ocx * ocx + ocy * ocy + ocz * ocz - r * r
    a16, b16, c16 = tdiv(a, Q), tdiv(b, Q), tdiv(c, Q)
    disc = b16 * b16 - 4 * a16 * c16
    if disc < 0:
        return -1
    sq = math.isqrt(disc)
    num = (0 - b16 - sq) * Q
    return tdiv(num, 2 * a16)


def intensity(lam: int) -> int:
    return AMBIENT + tdiv(lam * LAMBERT, Q)


def render() -> tuple[bytes, dict[str, int]]:
    """The whole image plus how many pixels are sky, plane and sphere."""
    out = bytearray(HEADER)
    mix = {"sky": 0, "plane": 0, "sphere": 0}
    for py in range(HEIGHT):
        sy = tdiv((HEIGHT - 1 - 2 * py) * Q, WIDTH)
        for px in range(WIDTH):
            sx = tdiv((2 * px + 1 - WIDTH) * Q, WIDTH)
            best, kind, idx = TMAX, 0, 0
            if sy < 0:
                tp = tdiv((0 - CAMY) * Q, sy)
                if 0 < tp < best:
                    best, kind = tp, 1
            for i, sphere in enumerate(SPHERES):
                t = hit_sphere(sphere, (CAMX, CAMY, CAMZ), (sx, sy, Q))
                if 0 < t < best:
                    best, kind, idx = t, 2, i
            if kind == 0:
                mix["sky"] += 1
                up = HEIGHT - 1 - py
                rr, gg, bb = 30 + up, 45 + up, 70 + 2 * up
            elif kind == 1:
                mix["plane"] += 1
                pxw = CAMX + tdiv(best * sx, Q)
                pzw = CAMZ + best
                parity = (floor_q(pxw) + floor_q(pzw)) & 1
                lam = Ly
                sray = (pxw, 64, pzw, Lx, Ly, Lz)
                for sphere in SPHERES:
                    if hit_sphere(sphere, sray[:3], sray[3:]) > 0:
                        lam = 0
                base = 220 if parity == 1 else 70
                rr = gg = bb = tdiv(base * intensity(lam), Q)
            else:
                mix["sphere"] += 1
                sphere = SPHERES[idx]
                hx = CAMX + tdiv(best * sx, Q)
                hy = CAMY + tdiv(best * sy, Q)
                hz = CAMZ + best
                nx = tdiv((hx - sphere[0]) * Q, sphere[3])
                ny = tdiv((hy - sphere[1]) * Q, sphere[3])
                nz = tdiv((hz - sphere[2]) * Q, sphere[3])
                dot = tdiv(nx * Lx + ny * Ly + nz * Lz, Q)
                lam = dot if dot > 0 else 0
                if lam > 0:
                    sray = (hx + tdiv(nx, 1024), hy + tdiv(ny, 1024),
                            hz + tdiv(nz, 1024))
                    for other in SPHERES:
                        if hit_sphere(other, sray, (Lx, Ly, Lz)) > 0:
                            lam = 0
                inten = intensity(lam)
                rr = tdiv(sphere[4] * inten, Q)
                gg = tdiv(sphere[5] * inten, Q)
                bb = tdiv(sphere[6] * inten, Q)
            out += bytes((rr, gg, bb))
    return bytes(out), mix


def pixel(image: bytes, x: int, y: int) -> tuple[int, int, int]:
    start = len(HEADER) + (y * WIDTH + x) * 3
    return tuple(image[start:start + 3])


# Hand-checked probes, computed from the contract formulas.
PROBES = {
    (0, 0): (119, 134, 248),       # sky, up = 89: 30+89, 45+89, 70+2*89
    (159, 0): (119, 134, 248),     # the top row is the same sky colour
    (0, 48): (194, 194, 194),      # lit checkerboard square, base 220
    (80, 60): (62, 62, 62),        # lit checkerboard square, base 70
    (41, 65): (55, 55, 55),        # shadowed square, base 220: 220*16384/65536
    (48, 67): (17, 17, 17),        # shadowed square, base 70: 70*16384/65536
    (50, 50): (138, 37, 37),       # red sphere, lit
    (100, 60): (38, 126, 50),      # green sphere, lit
    (82, 61): (62, 98, 205),       # blue sphere, lit
    (159, 89): (62, 62, 62),       # last pixel of the bottom row
}


# --- execution helpers -------------------------------------------------------

def app_source() -> str:
    return modules.prepare(APP.read_text(encoding="utf-8"), path=str(APP)).text


def build_native(source: str, work: Path) -> Path:
    binary = work / "raycast"
    native_x86.compile_source(source).write(binary)
    return binary


def build_c(source: str, work: Path) -> Path:
    c_path, binary = work / "program.c", work / "raycast_c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    built = subprocess.run([GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(c_path), "-o", str(binary)],
                           capture_output=True, text=True, timeout=120, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return binary


def run_binary(binary: Path, args: list[str], stdin: bytes = b"") -> tuple[int, bytes, bytes]:
    done = subprocess.run([str(binary), *args], input=stdin, capture_output=True,
                          timeout=120, check=False)
    return done.returncode, done.stdout, done.stderr


def cli(*args: str | Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HTMLK), *map(str, args)],
                          cwd=ROOT, input=stdin, capture_output=True,
                          timeout=180, check=False)


# --- the saved program and the oracle ---------------------------------------

class DocumentAndOracleTests(unittest.TestCase):
    """The saved program's shape, and the oracle pinned before it judges it."""

    def test_the_program_imports_only_the_shipped_math_module_on_linux(self):
        text = APP.read_text(encoding="utf-8")
        scan = modules.scan(text)
        self.assertFalse(scan.fragment)
        self.assertEqual(tuple(decl.path for decl in scan.imports), EXPECTED_IMPORTS)
        report = diagnostics.check(text, target="linux", file=str(APP))
        self.assertTrue(report["ok"], report["diagnostics"])
        self.assertEqual([item["file"] for item in report["modules"]],
                         list(EXPECTED_IMPORTS))
        self.assertNotIn(str(ROOT.resolve()), json.dumps(report["modules"]))
        for target in ("kernel", "user"):
            with self.subTest(target=target):
                report = diagnostics.check(text, target=target, file=str(APP))
                self.assertFalse(report["ok"])
                codes = {item["code"] for item in report["diagnostics"]}
                self.assertIn("HK211_TARGET", codes)

    def test_the_header_comment_states_the_contract_and_only_fixed_buffers_exist(self):
        text = APP.read_text(encoding="utf-8")
        self.assertTrue(text.lstrip().startswith("<!--"))
        for needle in ("raycast > out.ppm", "P6", "160x90", "Q16.16", "43,214",
                       "exit status", "Limits:", "Measuring:",
                       "(26149, 55567, -22880)", "isqrt_u64", "hard shadow"):
            self.assertIn(needle, text)
        self.assertIn('<let name="hdr" type="bytes" length="16"/>', text)
        self.assertIn('<let name="row" type="bytes" length="480"/>', text)
        self.assertEqual(text.count('type="bytes"'), 2)
        self.assertEqual(text.count("<array "), 1)
        self.assertNotIn("<heap", text)

    def test_scene_constants_are_pinned_to_the_contract(self):
        self.assertEqual(TMAX, 2621440)
        self.assertEqual((CAMX, CAMY, CAMZ), (0, 91750, -163840))
        self.assertEqual((Lx, Ly, Lz), (26149, 55567, -22880))
        length_sq = Lx * Lx + Ly * Ly + Lz * Lz
        self.assertAlmostEqual(length_sq / (Q * Q), 1.0, delta=0.01)
        self.assertEqual(AMBIENT + LAMBERT, Q)
        self.assertEqual((AMBIENT, LAMBERT), (16384, 49152))
        for cx, cy, cz, r, cr, cg, cb in SPHERES:
            self.assertGreater(r, 0)
            self.assertTrue(all(0 <= c <= 255 for c in (cr, cg, cb)))

    def test_the_oracle_matches_the_recorded_image_hash(self):
        image, mix = render()
        self.assertEqual(len(image), TOTAL_BYTES)
        self.assertEqual(image[:len(HEADER)], HEADER)
        self.assertEqual(hashlib.sha256(image).hexdigest(), EXPECTED_SHA256)
        self.assertEqual(mix, PIXEL_MIX)
        self.assertEqual(sum(mix.values()), WIDTH * HEIGHT)
        self.assertEqual(render()[0], image)

    def test_hand_checked_pixels(self):
        image, _ = render()
        for (x, y), expected in PROBES.items():
            with self.subTest(pixel=(x, y)):
                self.assertEqual(pixel(image, x, y), expected)

    def test_shading_weights_hit_the_documented_values(self):
        self.assertEqual(intensity(0), 16384)
        self.assertEqual(tdiv(70 * intensity(0), Q), 17)
        self.assertEqual(tdiv(220 * intensity(0), Q), 55)
        self.assertEqual(tdiv(70 * intensity(Ly), Q), 62)
        self.assertEqual(tdiv(220 * intensity(Ly), Q), 194)
        self.assertEqual(floor_q(-1), -1)
        self.assertEqual(floor_q(-Q), -1)
        self.assertEqual(floor_q(-Q - 1), -2)
        self.assertEqual(floor_q(Q - 1), 0)
        self.assertEqual(tdiv(-3, 2), -1)
        self.assertEqual(tdiv(3, 2), 1)


# --- the program against the oracle -----------------------------------------

@unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
class AppBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.binary = build_native(app_source(), Path(cls.tmp.name))
        cls.oracle_image, cls.mix = render()
        cls.status, cls.stdout, cls.stderr = run_binary(cls.binary, [])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_native_output_matches_the_oracle_byte_for_byte(self):
        self.assertEqual((self.status, self.stderr), (0, b""))
        self.assertEqual(self.stdout, self.oracle_image)
        self.assertEqual(len(self.stdout), TOTAL_BYTES)
        self.assertEqual(hashlib.sha256(self.stdout).hexdigest(), EXPECTED_SHA256)

    def test_header_and_raster_shape(self):
        self.assertEqual(self.stdout[:len(HEADER)], HEADER)
        raster = self.stdout[len(HEADER):]
        self.assertEqual(len(raster), RASTER_BYTES)
        self.assertGreater(len(set(raster)), 32)

    def test_hand_checked_pixels_survive_the_native_build(self):
        for (x, y), expected in PROBES.items():
            with self.subTest(pixel=(x, y)):
                self.assertEqual(pixel(self.stdout, x, y), expected)

    def test_pixel_mix_counts_sky_plane_and_sphere(self):
        sky = plane = sphere = 0
        for y in range(HEIGHT):
            up = HEIGHT - 1 - y
            for x in range(WIDTH):
                r, g, b = pixel(self.stdout, x, y)
                if (r, g, b) == (30 + up, 45 + up, 70 + 2 * up):
                    sky += 1
                elif r == g == b:
                    plane += 1
                else:
                    sphere += 1
        self.assertEqual({"sky": sky, "plane": plane, "sphere": sphere}, PIXEL_MIX)

    def test_arguments_are_ignored_and_stdin_is_not_read(self):
        for args, stdin in ((["--help"], b""), (["1"], b""),
                            (["160", "90"], b"not read at all")):
            with self.subTest(args=args):
                self.assertEqual(run_binary(self.binary, args, stdin),
                                 (0, self.stdout, b""))

    def test_two_runs_produce_identical_bytes(self):
        first = run_binary(self.binary, [])
        second = run_binary(self.binary, [])
        self.assertEqual(first, second)
        self.assertEqual(first, (0, self.oracle_image, b""))

    @unittest.skipUnless(GCC, "generated-C run needs gcc on x86-64 Linux")
    def test_generated_c_matches_the_native_build(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = build_c(app_source(), Path(directory))
            self.assertEqual(run_binary(binary, []), (0, self.oracle_image, b""))


# --- the CLI on the saved path ----------------------------------------------

class CliTests(unittest.TestCase):
    """check, fmt --check, build --native and run on the saved program path."""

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

    def test_non_linux_targets_refuse_the_app(self):
        for target in ("kernel", "user"):
            with self.subTest(target=target):
                result = cli("check", APP.relative_to(ROOT), "--target", target, "--json")
                self.assertNotEqual(result.returncode, 0)
                report = json.loads(result.stdout)
                self.assertFalse(report["ok"])
                codes = {item["code"] for item in report["diagnostics"]}
                self.assertIn("HK211_TARGET", codes)

    def test_run_native_refuses_the_16_kib_output_cap(self):
        result = cli("run", APP.relative_to(ROOT), "--native")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        text = result.stderr.decode("utf-8")
        self.assertIn("16 KiB", text)
        self.assertIn("HK100_COMPILE", text)

    @unittest.skipUnless(HOST, "executes x86-64 Linux machine code")
    def test_documented_build_and_direct_run_command(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "raycast"
            built = cli("build", APP.relative_to(ROOT), "--native", "--out", binary)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            self.assertTrue(binary.is_file())
            self.assertEqual(run_binary(binary, []),
                             (0, render()[0], b""))


if __name__ == "__main__":
    unittest.main()
