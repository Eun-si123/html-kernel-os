"""HTMLK's first real application: examples/apps/logstats.html.

What this proves
----------------
* The streaming CSV/log analyzer checks, formats and builds from the shipped
  source with **zero compiler or stdlib changes**, drawing on three @stdlib
  modules (text, fmt, numeric) and the Linux-only ``<read mode="line"
  truncated="cut" eof>``/``<input arg ok>``/``<halt code="expr">`` surface.
* Three independent implementations agree byte for byte on stdout, stderr and
  exit status: the direct x86-64 backend (``--native``), the generated-C
  backend compiled by host ``gcc -O2 -Werror``, and a pure-Python streaming
  oracle written from the documented contract alone.
* The contract's hard cases are pinned: valid boundary values (latency
  0..86400000, status 100..599, levels, 20-digit timestamps, 32-byte service
  names), blank/CRLF/lone-CR handling, malformed rows, the 4096-byte line cap
  and its exact-capacity edge, >4096-byte lines straddling the 64 KiB stdin
  refill, the ``limit=`` exit-2 threshold, the 64/65 distinct-service cap with
  exit 3, missing/invalid argv exit 64, and empty stdin.
* The deterministic mixed dataset is fixed by SHA-256, so a Python ``random``
  drift cannot silently change a fixture. ``--emit`` reproduces the larger
  benchmark inputs documented in examples/apps/README.md.

What this does NOT prove
------------------------
* No QEMU boot, Ring3/HKEX run, browser ``/live/`` compile or physical hardware:
  logstats is a Linux userspace application and is refused by the kernel and
  Ring3 targets by design (checked statically here; the user target names
  ``HK211_TARGET``).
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

APP = ROOT / "examples" / "apps" / "logstats.html"
HTMLK = ROOT / "scripts" / "htmlk.py"
GCC = shutil.which("gcc")
HOST_RUNS_NATIVE = (sys.platform.startswith("linux")
                    and platform.machine() == "x86_64")

LINE_CAP = 4096
MAX_SERVICES = 64
SERVICE_MAX = 32
LAT_MAX = 86_400_000
U64_MAX = (1 << 64) - 1
HEADER = b"timestamp,level,service,latency_ms,status"
LEVELS = (b"DEBUG", b"INFO", b"WARN", b"ERROR")
SVC_OK = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-")
USAGE = b"usage: logstats <max_bad>\n"
TOO_MANY = b"logstats: too many distinct services (max 64)\n"


# ---------------------------------------------------------------------------
# Independent Python streaming oracle (stdlib only, no compiler imports)
# ---------------------------------------------------------------------------

def _sat_add(a: int, b: int) -> int:
    total = a + b
    return U64_MAX if total > U64_MAX else total


def _bucket_index(lat: int) -> int:
    if lat < 1000:
        return lat // 10
    if lat < 10_000:
        return 100 + (lat - 1000) // 100
    if lat < 100_000:
        return 190 + (lat - 10_000) // 1000
    if lat < 1_000_000:
        return 280 + (lat - 100_000) // 10_000
    return 370


def _bucket_upper(bk: int) -> int:
    if bk < 100:
        return (bk + 1) * 10 - 1
    if bk < 190:
        return 1099 + (bk - 100) * 100
    if bk < 280:
        return 10999 + (bk - 190) * 1000
    if bk < 370:
        return 109999 + (bk - 280) * 10_000
    return LAT_MAX


def _oracle_u64_digits(field: bytes) -> int | None:
    if not field or len(field) > 20 or any(c < 48 or c > 57 for c in field):
        return None
    value = int(field)
    return value if value <= U64_MAX else None


def _oracle_lines(data: bytes):
    """LF-only line split: drop one CR right before LF; a lone CR stays."""
    start = 0
    length = len(data)
    while True:
        nl = data.find(b"\n", start)
        if nl < 0:
            if start < length:
                yield data[start:]
            return
        raw = data[start:nl]
        start = nl + 1
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        yield raw


def oracle(data: bytes, argv: list[str]) -> tuple[int, bytes, bytes]:
    """Contract oracle: (exit code, stdout bytes, stderr bytes).

    argv[0] follows the Linux ``<input type="u64" arg="1" ok="has">`` parser:
    leading/trailing ASCII whitespace is ignored, the remaining token must be
    a non-empty unsigned decimal integer that fits in u64. Later argv entries
    are not inspected because the language exposes no argc count.
    """
    if not argv:
        return 64, b"", USAGE
    token = argv[0].strip(" \t\n\v\f\r")
    if not token or any(c < "0" or c > "9" for c in token):
        return 64, b"", USAGE
    limit = int(token)
    if limit > U64_MAX:
        return 64, b"", USAGE

    header = 0
    rows = valid = blank = malformed = truncated = 0
    level_cnt = [0, 0, 0, 0]
    stcnt = [0, 0, 0, 0, 0, 0]
    lat_min = lat_max = lat_sum = 0
    hist = [0] * 371
    services: dict[bytes, list[int]] = {}
    order: list[bytes] = []

    for lineno, line in enumerate(_oracle_lines(data)):
        if lineno == 0 and len(line) <= LINE_CAP and line == HEADER:
            header = 1
            continue
        if len(line) > LINE_CAP:
            rows += 1
            truncated += 1
            continue
        rows += 1
        if len(line) == 0 or all(c in (32, 9) for c in line):
            blank += 1
            continue
        parts = line.split(b",")
        if len(parts) != 5:
            malformed += 1
            continue
        ts_b, lvl_b, svc_b, lat_b, st_b = parts
        ts = _oracle_u64_digits(ts_b)
        lvl = LEVELS.index(lvl_b) if lvl_b in LEVELS else -1
        svc_ok = 1 <= len(svc_b) <= SERVICE_MAX and all(c in SVC_OK for c in svc_b)
        lat = _oracle_u64_digits(lat_b)
        st_ok = len(st_b) == 3 and all(48 <= c <= 57 for c in st_b)
        st = int(st_b) if st_ok else -1
        if (ts is None or lvl < 0 or not svc_ok or lat is None or lat > LAT_MAX
                or not st_ok or st < 100 or st > 599):
            malformed += 1
            continue
        valid += 1
        level_cnt[lvl] += 1
        stcnt[st // 100] += 1
        if valid == 1 or lat < lat_min:
            lat_min = lat
        if valid == 1 or lat > lat_max:
            lat_max = lat
        lat_sum = _sat_add(lat_sum, lat)
        hist[_bucket_index(lat)] += 1
        if svc_b not in services:
            if len(services) >= MAX_SERVICES:
                return 3, b"", TOO_MANY
            services[svc_b] = [0, 0, 0, 0]
            order.append(svc_b)
        rec = services[svc_b]
        rec[0] += 1
        if st >= 500:
            rec[1] += 1
        if 400 <= st < 500:
            rec[2] += 1
        rec[3] = _sat_add(rec[3], lat)

    bad = malformed + truncated
    lat_avg = 0
    p50 = p90 = p99 = 0
    if valid > 0:
        lat_avg = (lat_sum // valid) * 1000 + ((lat_sum % valid) * 1000) // valid
        r50 = (valid + 1) // 2
        r90 = valid - valid // 10
        r99 = valid - valid // 100
        cum = 0
        for k in range(371):
            cum += hist[k]
            if p50 == 0 and cum >= r50:
                p50 = _bucket_upper(k)
            if p90 == 0 and cum >= r90:
                p90 = _bucket_upper(k)
            if p99 == 0 and cum >= r99:
                p99 = _bucket_upper(k)

    lines = ["logstats v1"]
    for key, val in (
        ("header", header), ("rows", rows), ("valid", valid), ("blank", blank),
        ("malformed", malformed), ("truncated", truncated), ("bad", bad),
        ("level_DEBUG", level_cnt[0]), ("level_INFO", level_cnt[1]),
        ("level_WARN", level_cnt[2]), ("level_ERROR", level_cnt[3]),
        ("status_1xx", stcnt[1]), ("status_2xx", stcnt[2]),
        ("status_3xx", stcnt[3]), ("status_4xx", stcnt[4]),
        ("status_5xx", stcnt[5]),
        ("lat_min_ms", lat_min), ("lat_max_ms", lat_max),
        ("lat_sum_ms", lat_sum), ("lat_avg_us", lat_avg),
        ("lat_p50_bucket_ms", p50), ("lat_p90_bucket_ms", p90),
        ("lat_p99_bucket_ms", p99), ("services", len(order)),
    ):
        lines.append(f"{key}={val}")
    for name in order:
        req, e5, e4, ssum = services[name]
        lines.append(f"svc={name.decode('ascii')} req={req} err5xx={e5} "
                     f"err4xx={e4} sum_ms={ssum}")
    stdout = ("\n".join(lines) + "\n").encode("ascii")
    if bad > limit:
        return 2, stdout, f"logstats: bad={bad} limit={limit}\n".encode("ascii")
    return 0, stdout, b""


# ---------------------------------------------------------------------------
# Deterministic mixed dataset generator (also the benchmark workload source)
# ---------------------------------------------------------------------------

LEVEL_W = [5, 60, 25, 10]
SERVICES = [
    b"billing-api", b"auth", b"search", b"web-front", b"orders",
    b"payments", b"inventory", b"notifications", b"gateway", b"recommend",
    b"user-profile", b"analytics", b"media", b"chat", b"shipping",
    b"cart", b"catalog", b"checkout", b"sessions", b"admin",
    b"metrics", b"logging", b"cdn-edge", b"mobile-sync", b"export",
    b"import", b"report", b"worker-1", b"worker-2", b"cron",
    b"pubsub", b"queue", b"cache", b"db-proxy", b"rate-limit",
    b"ab-test", b"feature-flags", b"geo", b"currency", b"tax",
]
STATUSES = [200, 200, 200, 200, 201, 204, 301, 302, 304, 400, 401, 403, 404,
            409, 429, 500, 502, 503, 504]
LAT_BOUNDARY = [0, 1, 9, 10, 999, 1000, 1001, 9999, 10000, 99999, 100000,
                999999, 1000000, 86400000]


def _weighted(rng: random.Random, items, weights):
    r = rng.randrange(sum(weights))
    acc = 0
    for item, weight in zip(items, weights):
        acc += weight
        if r < acc:
            return item
    return items[-1]


def _random_latency(rng: random.Random) -> int:
    x = rng.random()
    if x < 0.70:
        return rng.randrange(1, 50)
    if x < 0.93:
        return rng.randrange(50, 400)
    if x < 0.995:
        return rng.randrange(400, 3000)
    if x < 0.9995:
        return rng.randrange(3000, 120000)
    return rng.choice(LAT_BOUNDARY)


def _valid_row(rng: random.Random, ts: int) -> bytes:
    lvl = _weighted(rng, LEVELS, LEVEL_W)
    svc = rng.choice(SERVICES)
    lat = _random_latency(rng)
    st = rng.choice(STATUSES)
    return b"%d,%s,%s,%d,%d" % (ts, lvl, svc, lat, st)


def extreme_rows() -> list[bytes]:
    rows: list[bytes] = []
    for lat in LAT_BOUNDARY:
        rows.append(b"1735891200,INFO,edge-boundary,%d,200" % lat)
    for st in (100, 199, 200, 399, 400, 499, 500, 599):
        rows.append(b"1735891201,WARN,status-boundary,7,%d" % st)
    rows.append(b"00000000000000000001,ERROR,leading-zero,00000000000000000007,503")
    rows.append(b"18446744073709551615,DEBUG,ts-max,0,100")
    rows.append(b"1735891202,INFO,svc_" + b"x" * 28 + b",12,200")
    rows.append(b"1735891203,INFO,svc-" + b"y" * 28 + b",12,200")
    rows.append(b"1735891204,INFO,.dot_service-9,12,200")
    rows.extend([
        b"",
        b"   ",
        b"\t\t",
        b"1735891200,INFO,billing-api,12",
        b"1735891200,INFO,billing-api,12,200,extra",
        b"1735891200,info,billing-api,12,200",
        b"1735891200,FATAL,billing-api,12,200",
        b"1735891200,INFO,billing/api,12,200",
        b"1735891200,INFO, billing,12,200",
        b"1735891200,INFO," + b"s" * 33 + b",12,200",
        b"1735891200,INFO,billing-api,-1,200",
        b"1735891200,INFO,billing-api,86400001,200",
        b"1735891200,INFO,billing-api,abc,200",
        b"1735891200,INFO,billing-api,12,99",
        b"1735891200,INFO,billing-api,12,600",
        b"1735891200,INFO,billing-api,12,20x",
        b"1735891200,INFO,\"quoted\",12,200",
        b" 1735891200,INFO,billing-api,12,200",
        b"1735891200,INFO,billing-api,12,200 ",
        b"1735891200;INFO;billing-api;12;200",
        b"18446744073709551616,INFO,billing-api,12,200",
        b"1735891200,INFO,billing-api,12\r,200",
        HEADER,
    ])
    rows.append(b"1735891200,INFO," + b"p" * 5000 + b",12,200")
    rows.append(b"1735891200,INFO,billing-api,12,200" + b" " * 5000)
    rows.append(b"x" * 4097)
    return rows


def mixed_dataset(seed: int, rows: int, *, header: bool = False,
                  mixed: bool = True) -> bytes:
    """Exact byte-for-byte port of the design-spec dataset generator."""
    out = bytearray()
    rng = random.Random(seed)
    if header:
        out += HEADER + b"\n"
    ts = 1735891200
    emitted = 0
    edge = extreme_rows()
    edge_at = [max(1, rows * i // 8) for i in range(1, len(edge) + 1)]
    for i in range(rows):
        if (mixed and emitted < len(edge)
                and i >= min(rows - 1, edge_at[emitted] if emitted < len(edge_at) else rows)):
            out += edge[emitted] + (b"\r\n" if emitted % 5 == 4 else b"\n")
            emitted += 1
            continue
        ts += rng.randrange(0, 3)
        if not mixed:
            out += _valid_row(rng, ts) + b"\n"
            continue
        r = rng.random()
        if r < 0.965:
            eol = b"\r\n" if rng.random() < 0.05 else b"\n"
            out += _valid_row(rng, ts) + eol
        elif r < 0.975:
            out += b"\n" if rng.random() < 0.7 else b"   \n"
        elif r < 0.980:
            out += b" " * rng.randrange(4100, 9000) + b"\n"
        elif r < 0.985:
            out += _valid_row(rng, ts) + b" extra\n"
        elif r < 0.990:
            out += (b"1735891200,INFO,bad service,"
                    + str(rng.randrange(100)).encode() + b",200\n")
        elif r < 0.995:
            out += b"1735891200,NOPE,billing-api,12,200\n"
        else:
            pad = b"q" * rng.randrange(5000, 70000)
            out += b"1735891200,INFO," + pad + b",12,200\n"
    if mixed:
        while emitted < len(edge):
            out += edge[emitted] + b"\n"
            emitted += 1
    return bytes(out)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def summary_fields(stdout: bytes) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in stdout.decode("ascii").splitlines():
        if line.startswith("svc="):
            break
        key, _, value = line.partition("=")
        fields[key] = value
    return fields


def service_lines(stdout: bytes) -> list[str]:
    return [line for line in stdout.decode("ascii").splitlines()
            if line.startswith("svc=")]


def run_program(binary: Path, data: bytes, argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([str(binary), *argv], input=data,
                          capture_output=True, timeout=30, check=False)


def cli(*args: str | Path, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HTMLK), *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=timeout)


def _observed(done: subprocess.CompletedProcess) -> tuple[int, bytes, bytes]:
    return done.returncode, done.stdout, done.stderr


# ---------------------------------------------------------------------------
# Static checks: source, formatting, modules and CLI build
# ---------------------------------------------------------------------------

class LogstatsStaticTests(unittest.TestCase):
    def test_check_succeeds_with_the_three_resolved_stdlib_modules(self) -> None:
        done = cli("check", APP, "--json")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual([item["file"] for item in report["modules"]],
                         ["@stdlib/text.html", "@stdlib/fmt.html",
                          "@stdlib/numeric.html"])
        # Module paths stay the portable @stdlib token, never an absolute path.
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
            binary = Path(directory) / "logstats"
            built = cli("build", APP, "--native", "--out", binary)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            self.assertTrue(binary.is_file())
            expected = oracle(b"", ["0"])
            observed = _observed(run_program(binary, b"", ["0"]))
            self.assertEqual(observed, expected)


# ---------------------------------------------------------------------------
# Three-way differential contract: native == generated C == Python oracle
# ---------------------------------------------------------------------------

@unittest.skipUnless(HOST_RUNS_NATIVE, "executes x86-64 Linux machine code")
class LogstatsDifferentialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        work = Path(cls.tmp.name)
        source = APP.read_text(encoding="utf-8")
        composed = modules.prepare(source, path=str(APP)).text
        cls.native_bin = work / "logstats_n"
        native_x86.compile_source(composed).write(cls.native_bin)
        cls.c_bin: Path | None = None
        if GCC is not None:
            c_source = work / "logstats.c"
            c_source.write_text(compile_html(composed, target="linux"), encoding="utf-8")
            cls.c_bin = work / "logstats_c"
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

    def test_hand_checked_small_example_three_ways(self) -> None:
        data = (HEADER + b"\n"
                b"1735891200,INFO,a,12,200\n"
                b"1735891201,ERROR,a,5000,503\n"
                b"1735891202,WARN,b,0,404\n"
                b"   \n"
                b"bad\n")
        expected_stdout = ("\n".join([
            "logstats v1",
            "header=1", "rows=5", "valid=3", "blank=1", "malformed=1",
            "truncated=0", "bad=1",
            "level_DEBUG=0", "level_INFO=1", "level_WARN=1", "level_ERROR=1",
            "status_1xx=0", "status_2xx=1", "status_3xx=0", "status_4xx=1",
            "status_5xx=1",
            "lat_min_ms=0", "lat_max_ms=5000", "lat_sum_ms=5012",
            "lat_avg_us=1670666",
            "lat_p50_bucket_ms=19", "lat_p90_bucket_ms=5099",
            "lat_p99_bucket_ms=5099",
            "services=2",
            "svc=a req=2 err5xx=1 err4xx=0 sum_ms=5012",
            "svc=b req=1 err5xx=0 err4xx=1 sum_ms=0",
        ]) + "\n").encode("ascii")
        self.assertEqual(self.assert_three_way(data, ["1"]),
                         (0, expected_stdout, b""))

    def test_empty_stdin_is_a_zero_summary(self) -> None:
        expected_stdout = ("\n".join([
            "logstats v1",
            "header=0", "rows=0", "valid=0", "blank=0", "malformed=0",
            "truncated=0", "bad=0",
            "level_DEBUG=0", "level_INFO=0", "level_WARN=0", "level_ERROR=0",
            "status_1xx=0", "status_2xx=0", "status_3xx=0", "status_4xx=0",
            "status_5xx=0",
            "lat_min_ms=0", "lat_max_ms=0", "lat_sum_ms=0", "lat_avg_us=0",
            "lat_p50_bucket_ms=0", "lat_p90_bucket_ms=0",
            "lat_p99_bucket_ms=0",
            "services=0",
        ]) + "\n").encode("ascii")
        self.assertEqual(self.assert_three_way(b"", ["0"]),
                         (0, expected_stdout, b""))

    def test_valid_rows_and_value_boundaries(self) -> None:
        rows = [HEADER]
        for lat in LAT_BOUNDARY:
            rows.append(b"1735891200,INFO,lat-edge,%d,200" % lat)
        for status in (100, 199, 200, 399, 400, 499, 500, 599):
            rows.append(b"1735891201,WARN,status-edge,7,%d" % status)
        rows.extend([
            b"1735891202,DEBUG,levels,1,200",
            b"1735891203,ERROR,levels,2,200",
            b"00000000000000000001,INFO,leading-zero,00000000000000000007,503",
            b"18446744073709551615,DEBUG,ts-max,0,100",
            b"1735891204,INFO,s,0,200",
            b"1735891205,INFO," + b"a" * 32 + b",0,200",
            b"1735891206,INFO,.dot_service-9,86400000,599",
            b"1735891207,INFO,crlf-row,12,200\r",
        ])
        data = b"\n".join(rows) + b"\n"
        result = self.assert_three_way(data, ["0"])
        self.assertEqual(result[0], 0)
        fields = summary_fields(result[1])
        self.assertEqual(fields["header"], "1")
        self.assertEqual(fields["valid"], str(len(rows) - 1))
        self.assertEqual(fields["malformed"], "0")
        self.assertEqual(fields["blank"], "0")
        self.assertEqual(fields["truncated"], "0")
        self.assertEqual(fields["bad"], "0")
        self.assertEqual(fields["lat_min_ms"], "0")
        self.assertEqual(fields["lat_max_ms"], "86400000")
        names = [line.split()[0] for line in service_lines(result[1])]
        self.assertEqual(names[:3], ["svc=lat-edge", "svc=status-edge",
                                     "svc=levels"])

    def test_blank_crlf_lone_cr_and_header_edges(self) -> None:
        cases = [
            (b"\n", {"blank": 1}),
            (b"\r\n", {"blank": 1}),
            (b"   \n", {"blank": 1}),
            (b"\t\t \n", {"blank": 1}),
            (b" \t\r\n", {"blank": 1}),
            (b"   ", {"blank": 1}),                  # blank at EOF without LF
            (b" \t\n\t\n   \r\n", {"rows": 3, "blank": 3}),
            (HEADER + b"\r\n", {"header": 1, "rows": 0}),
            (HEADER + b"\r\n1735891200,INFO,a,1,200\r\n",
             {"header": 1, "rows": 1, "valid": 1, "services": 1}),
            (HEADER + b"\n\n", {"header": 1, "rows": 1, "blank": 1}),
            # Only the very first physical line can be the header.
            (HEADER + b"\n" + HEADER + b"\n",
             {"header": 1, "rows": 1, "malformed": 1, "services": 0}),
            (b"\r", {"rows": 1, "malformed": 1}),   # lone CR is content, not blank
            (b"1735891200,INFO,a,12\r,200\n", {"malformed": 1}),
            (b"1735891200,INFO,a,12,200\r", {"malformed": 1}),
            (b"1735891200,INFO,a,12,200\n\r\n",
             {"rows": 2, "valid": 1, "blank": 1}),
        ]
        for index, (data, expected) in enumerate(cases):
            with self.subTest(case=index):
                result = self.assert_three_way(data, ["1000"])
                self.assertEqual(result[0], 0)
                fields = summary_fields(result[1])
                for key, value in expected.items():
                    self.assertEqual(fields[key], str(value))

    def test_malformed_rows_never_enter_the_service_table(self) -> None:
        malformed = [
            b"1735891200,INFO,a,12",                # too few fields
            b"1735891200,INFO,a,12,200,extra",      # too many fields
            b"1735891200,info,a,12,200",            # lowercase level
            b"1735891200,FATAL,a,12,200",           # unknown level
            b"1735891200,INFO,billing/api,12,200",  # illegal '/'
            b"1735891200,INFO, billing,12,200",     # space in service
            b"1735891200,INFO," + b"s" * 33 + b",12,200",  # service > 32 bytes
            b"1735891200,INFO,,12,200",             # empty service
            b"1735891200,INFO,billing-api,-1,200",
            b"1735891200,INFO,billing-api,86400001,200",
            b"1735891200,INFO,billing-api,000000000000000000001,200",  # 21 digits
            b"1735891200,INFO,billing-api,abc,200",
            b"1735891200,INFO,billing-api,12,99",
            b"1735891200,INFO,billing-api,12,600",
            b"1735891200,INFO,billing-api,12,20x",
            b"1735891200,INFO,\"quoted\",12,200",
            b" 1735891200,INFO,billing-api,12,200",
            b"1735891200,INFO,billing-api,12,200 ",
            b"1735891200;INFO;billing-api;12;200",
            b"18446744073709551616,INFO,billing-api,12,200",
            b"1735891200,INFO,billing-api,12\r,200",
            b",INFO,billing-api,12,200",            # empty timestamp
            b"1735891200,INFO,billing-api,,200",    # empty latency
            b"1735891200,INFO,billing-api,12,",     # empty status
            b"1735891200,INFO,caf\xc3\xa9,12,200",  # non-ASCII service byte
            HEADER,                                  # header outside the first line
        ]
        data = b"1735891200,INFO,real-service,5,200\n" + b"\n".join(malformed) + b"\n"
        result = self.assert_three_way(data, [str(len(malformed))])
        self.assertEqual(result[0], 0)
        fields = summary_fields(result[1])
        self.assertEqual(fields["valid"], "1")
        self.assertEqual(fields["malformed"], str(len(malformed)))
        self.assertEqual(fields["truncated"], "0")
        self.assertEqual(fields["services"], "1")
        self.assertEqual(service_lines(result[1]),
                         ["svc=real-service req=1 err5xx=0 err4xx=0 sum_ms=5"])

    def test_4096_byte_line_cap_and_truncated_counting(self) -> None:
        cases = [
            (b"x" * 4096 + b"\n", {"malformed": 1, "truncated": 0}),
            (b"x" * 4097 + b"\n", {"malformed": 0, "truncated": 1}),
            (b"x" * 4096 + b"\r\n", {"malformed": 1, "truncated": 0}),
            (b"x" * 4097 + b"\r\n", {"malformed": 0, "truncated": 1}),
            (b"x" * 4095, {"malformed": 1, "truncated": 0}),   # EOF without LF
            (b"x" * 4097, {"malformed": 0, "truncated": 1}),
            # A valid prefix that is cut is truncated, never parsed or counted.
            (b"1735891200,INFO,cut-svc," + b"9" * 5000 + b",200\n",
             {"valid": 0, "truncated": 1, "services": 0}),
        ]
        for index, (data, expected) in enumerate(cases):
            with self.subTest(case=index):
                result = self.assert_three_way(data, ["100"])
                fields = summary_fields(result[1])
                for key, value in expected.items():
                    self.assertEqual(fields[key], str(value))
                self.assertEqual(fields["rows"], "1")

    def test_reading_resumes_after_cut_and_crosses_64k_refills(self) -> None:
        after_cut = (b"1735891200,INFO,cut-svc," + b"9" * 5000 + b",200\n"
                     b"1735891200,INFO,after-cut,7,200\n")
        result = self.assert_three_way(after_cut, ["100"])
        self.assertEqual(summary_fields(result[1])["truncated"], "1")
        self.assertEqual(summary_fields(result[1])["valid"], "1")
        self.assertEqual(service_lines(result[1]),
                         ["svc=after-cut req=1 err5xx=0 err4xx=0 sum_ms=7"])

        huge = (b"1735891200,INFO,before-huge,1,200\n"
                + b"q" * 70000 + b"\n"
                + b"1735891200,INFO,after-70k,2,200\n"
                + b"q" * 200000 + b"\r\n"
                + b"1735891200,INFO,after-200k,3,200\n")
        result = self.assert_three_way(huge, ["100"])
        fields = summary_fields(result[1])
        self.assertEqual(fields["rows"], "5")
        self.assertEqual(fields["valid"], "3")
        self.assertEqual(fields["truncated"], "2")
        self.assertEqual(fields["services"], "3")
        self.assertEqual(service_lines(result[1])[2],
                         "svc=after-200k req=1 err5xx=0 err4xx=0 sum_ms=3")

        # Put a valid row across the 65,536-byte stdin buffer boundary.
        crossing = (b"x" * 65529 + b"\n"
                    b"1735891200,INFO,boundary-a,12,200\r\n"
                    b"1735891201,WARN,boundary-b,0,404\n")
        result = self.assert_three_way(crossing, ["100"])
        fields = summary_fields(result[1])
        self.assertEqual(fields["rows"], "3")
        self.assertEqual(fields["valid"], "2")
        self.assertEqual(fields["truncated"], "1")
        self.assertEqual(fields["services"], "2")
        self.assertEqual(service_lines(result[1]), [
            "svc=boundary-a req=1 err5xx=0 err4xx=0 sum_ms=12",
            "svc=boundary-b req=1 err5xx=0 err4xx=1 sum_ms=0",
        ])

    def test_limit_threshold_exit_2_keeps_stdout_and_writes_stderr(self) -> None:
        data = (b"1735891200,INFO,a,1,200\n"
                b"bad\n"
                b"also,bad\n"
                + b"x" * 4097 + b"\n")
        baseline = self.assert_three_way(data, ["3"])
        self.assertEqual(baseline[0], 0)
        self.assertEqual(baseline[2], b"")
        self.assertEqual(summary_fields(baseline[1])["bad"], "3")
        for limit in ("0", "1", "2"):
            with self.subTest(limit=limit):
                result = self.assert_three_way(data, [limit])
                self.assertEqual(result[0], 2)
                self.assertEqual(result[1], baseline[1])
                self.assertEqual(
                    result[2],
                    f"logstats: bad=3 limit={limit}\n".encode("ascii"))
        for limit in ("4", str(U64_MAX)):
            with self.subTest(limit=limit):
                self.assertEqual(self.assert_three_way(data, [limit]), baseline)

    def test_64_services_succeed_and_the_65th_exits_3_with_empty_stdout(self) -> None:
        rows64 = [b"17358912%02d,INFO,svc-%02d,%d,200" % (i, i, i)
                  for i in range(64)]
        data64 = b"\n".join(rows64) + b"\n"
        result = self.assert_three_way(data64, ["0"])
        self.assertEqual(result[0], 0)
        fields = summary_fields(result[1])
        self.assertEqual(fields["services"], "64")
        self.assertEqual(fields["valid"], "64")
        lines = service_lines(result[1])
        self.assertEqual(len(lines), 64)
        self.assertEqual(lines[0], "svc=svc-00 req=1 err5xx=0 err4xx=0 sum_ms=0")
        self.assertEqual(lines[-1], "svc=svc-63 req=1 err5xx=0 err4xx=0 sum_ms=63")

        data65 = data64 + b"1735891200,ERROR,svc-64,9,500\n"
        overflow = self.assert_three_way(data65, ["100"])
        self.assertEqual(overflow, (3, b"", TOO_MANY))

        # A malformed row naming a 65th service never inserts it.
        bad_tail = data64 + b"1735891200,INFO,svc-64,12,999\n"
        tolerated = self.assert_three_way(bad_tail, ["1"])
        self.assertEqual(tolerated[0], 0)
        fields = summary_fields(tolerated[1])
        self.assertEqual(fields["services"], "64")
        self.assertEqual(fields["malformed"], "1")

        # Nor does a truncated line naming a 65th service.
        cut_tail = data64 + b"1735891200,INFO,svc-64," + b"9" * 5000 + b",200\n"
        tolerated = self.assert_three_way(cut_tail, ["1"])
        self.assertEqual(tolerated[0], 0)
        self.assertEqual(summary_fields(tolerated[1])["services"], "64")
        self.assertEqual(summary_fields(tolerated[1])["truncated"], "1")

    def test_cli_argument_errors_exit_64_and_valid_forms_exit_0(self) -> None:
        invalid = [[], [""], ["abc"], ["-1"], ["+5"], ["5x"], ["0x10"],
                   ["5 6"], ["18446744073709551616"],
                   ["999999999999999999999999999999"]]
        for argv in invalid:
            with self.subTest(argv=argv):
                self.assertEqual(self.assert_three_way(b"", argv),
                                 (64, b"", USAGE))
        valid = [["0"], ["0005"], [" 5"], ["5 "], ["\t7\r"],
                 [str(U64_MAX)], ["5", "ignored-extra-argument"]]
        expected = oracle(b"", ["0"])[1]
        for argv in valid:
            with self.subTest(argv=argv):
                self.assertEqual(self.assert_three_way(b"", argv),
                                 (0, expected, b""))

    def test_deterministic_mixed_dataset_golden_three_ways(self) -> None:
        data = mixed_dataset(20270103, 400, header=True)
        self.assertEqual(len(data), 98_264)
        self.assertEqual(hashlib.sha256(data).hexdigest()[:16],
                         "6203043eba48ff04")
        result = self.assert_three_way(data, ["100000"])
        self.assertEqual(result[0], 0)
        self.assertEqual(result[2], b"")
        self.assertTrue(result[1].startswith(
            b"logstats v1\nheader=1\nrows=445\nvalid=410\nblank=6\n"
            b"malformed=22\ntruncated=7\nbad=29\n"))
        self.assertEqual(summary_fields(result[1])["services"], "47")
        threshold = self.assert_three_way(data, ["10"])
        self.assertEqual(threshold[0], 2)
        self.assertEqual(threshold[1], result[1])
        self.assertEqual(threshold[2], b"logstats: bad=29 limit=10\n")


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--emit":
        # Reproduce the benchmark workloads without committing large fixtures:
        #   python3 tests/test_logstats_app.py --emit 778 250000 --header
        flags = set(sys.argv[4:])
        sys.stdout.buffer.write(mixed_dataset(
            int(sys.argv[2]), int(sys.argv[3]),
            header="--header" in flags, mixed="--no-mixed" not in flags))
    else:
        unittest.main()
