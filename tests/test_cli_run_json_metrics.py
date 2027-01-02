"""`htmlk.py run --json` reports the run itself, and keeps binary stdout.

Two gaps a real application program ran into (issue #104, the PPM converter in
``examples/apps/ppm_gray.html``) are pinned here:

* ``run --json`` decoded stdout with ``errors="replace"``, so a program writing
  bytes above 0x7f produced U+FFFD and could not be compared byte for byte;
  ``stdout_b64`` now carries the exact bytes in standard base64 while
  ``stdout`` keeps its old lossy string value.
* ``run --json`` had no timing or memory fields, so a harness measured the
  program itself. ``elapsed_ms``, ``cpu_ms`` and ``max_rss_kb`` now describe
  the child process that ran, not this CLI.

``max_rss_kb`` is the child's own peak resident set, sampled from
``/proc/<pid>/status`` ``VmHWM`` after it has exec'd. Linux counts the forked
parent's pages in a child's ``ru_maxrss`` (measured here: a 100 KiB program
under this CLI reported 65 MiB through ``wait4``), so that number is not
reported; a program too short to sample leaves ``max_rss_kb`` as ``null``.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CMD = ROOT / "scripts/htmlk.py"
EXAMPLE = ROOT / "examples/human-agent-hello.html"
EXPECTED = b"3\n3\n3\n4294967296\n"
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"

TEXT_PROGRAM = "<program><main><print>hello</print><halt/></main></program>"

BINARY_PROGRAM = (
    "<program>\n  <main>\n"
    '    <let name="out" type="bytes" length="256"/>\n'
    '    <for name="i" from="0" to="255">\n'
    '      <store name="out" index="i" value="i"/>\n'
    "    </for>\n"
    '    <print value="out" length="256" newline="false"/>\n'
    "    <halt/>\n  </main>\n</program>\n"
)

# 30,000,000 loop iterations measured about 9 ms on the development VM: long
# enough for the /proc sampler to see the program, short enough for a test.
LONG_PROGRAM = (
    "<program>\n  <main>\n"
    '    <let name="i" type="u64" value="0"/>\n'
    '    <let name="sum" type="u64" value="0"/>\n'
    '    <while test="i &lt; 30000000">\n'
    '      <set name="sum" value="sum + i"/>\n'
    '      <set name="i" value="i + 1"/>\n'
    "    </while>\n"
    '    <print value="sum"/>\n'
    "    <halt/>\n  </main>\n</program>\n"
)

OVER_CAP_PROGRAM = (
    "<program><main>"
    '<repeat times="64"><print>' + "A" * 300 + "</print></repeat>"
    "</main></program>"
)


def cli(*args: str | Path):
    return subprocess.run([sys.executable, str(CMD), *map(str, args)],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=60)


def load_htmlk():
    """Import scripts/htmlk.py the way its own script directory expects."""
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from scripts import htmlk
    return htmlk


def write_program(directory: str, source: str) -> Path:
    path = Path(directory) / "program.html"
    path.write_text(source, encoding="utf-8")
    return path


@unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
class RunJsonMetricsTests(unittest.TestCase):
    def run_json(self, source: str) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory(prefix="htmlk-run-json-") as temp:
            path = write_program(temp, source)
            result = cli("run", path, "--native", "--json")
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return result.returncode, json.loads(result.stdout)

    def test_run_json_reports_the_run_and_keeps_every_old_key(self):
        result = cli("run", EXAMPLE, "--native", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        for key in ("schema_version", "ok", "target", "exit_code", "stdout",
                    "stderr", "codegen", "backend", "generated_c_sha256",
                    "native"):
            self.assertIn(key, data)
        self.assertEqual((data["schema_version"], data["ok"]), (1, True))
        self.assertEqual(data["stdout"].encode(), EXPECTED)
        self.assertEqual(base64.b64decode(data["stdout_b64"]), EXPECTED)
        self.assertGreaterEqual(data["elapsed_ms"], 0)
        self.assertGreaterEqual(data["cpu_ms"], 0)
        self.assertLess(data["elapsed_ms"], 60000)
        self.assertLess(data["cpu_ms"], 60000)
        # A program this short can finish before the first post-exec sample.
        self.assertTrue(data["max_rss_kb"] is None
                        or isinstance(data["max_rss_kb"], int))

    def test_stdout_b64_round_trips_bytes_the_text_field_replaces(self):
        returncode, data = self.run_json(BINARY_PROGRAM)
        self.assertEqual(returncode, 0, data)
        raw = base64.b64decode(data["stdout_b64"])
        self.assertEqual(raw, bytes(range(256)))
        self.assertEqual(len(data["stdout"]), 256)
        self.assertIn("\ufffd", data["stdout"])
        self.assertNotEqual(data["stdout"].encode("utf-8"), raw)

    def test_text_stdout_is_unchanged_and_stdout_b64_matches_it(self):
        returncode, data = self.run_json(TEXT_PROGRAM)
        self.assertEqual(returncode, 0, data)
        self.assertEqual(data["stdout"], "hello\n")
        self.assertEqual(base64.b64decode(data["stdout_b64"]), b"hello\n")
        self.assertEqual(data["stderr"], "")

    def test_a_longer_program_reports_its_own_peak_rss_not_the_cli_s(self):
        returncode, data = self.run_json(LONG_PROGRAM)
        self.assertEqual(returncode, 0, data)
        self.assertEqual(data["stdout"], "449999985000000\n")
        self.assertGreater(data["cpu_ms"], 0)
        self.assertGreater(data["elapsed_ms"], 0)
        self.assertIsInstance(data["max_rss_kb"], int)
        # wait4's ru_maxrss would report the forked CLI's tens of megabytes.
        self.assertGreater(data["max_rss_kb"], 0)
        self.assertLess(data["max_rss_kb"], 8 * 1024)

    def test_plain_run_writes_only_the_program_output(self):
        result = cli("run", EXAMPLE, "--native")
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, EXPECTED, b""))

    def test_output_cap_error_is_unchanged_in_json_and_plain_modes(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-run-cap-") as temp:
            path = write_program(temp, OVER_CAP_PROGRAM)
            as_json = cli("run", path, "--native", "--json")
            plain = cli("run", path, "--native")
        self.assertEqual((as_json.returncode, plain.returncode), (1, 1))
        report = json.loads(as_json.stdout)
        self.assertFalse(report["ok"])
        message = report["diagnostics"][0]["message"]
        self.assertIn("16 KiB (16384-byte)", message)
        self.assertIn("scripts/htmlk.py build", message)
        self.assertIn("16 KiB (16384-byte)", plain.stderr.decode())
        self.assertEqual(plain.stdout, b"")


@unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
class RunLinuxProcessHelperTests(unittest.TestCase):
    """The helper behind `run`: one child's own usage, timeout and output cap."""

    def test_timeout_still_raises_timeout_expired(self):
        htmlk = load_htmlk()
        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            htmlk.run_linux_process(
                [sys.executable, "-c", "import time; time.sleep(5)"],
                cwd=os.getcwd(), timeout=0.2)
        self.assertIn("timed out after 0.2 seconds", str(caught.exception))

    def test_output_past_the_cap_is_drained_and_truncated(self):
        htmlk = load_htmlk()
        done = htmlk.run_linux_process(
            [sys.executable, "-c", "print('A' * 40000, end='')"],
            cwd=os.getcwd(), timeout=30, measure=False)
        self.assertEqual(done["returncode"], 0)
        self.assertEqual(len(done["stdout"]), htmlk.MAX_RUN_OUTPUT + 1)
        self.assertIsNone(done["max_rss_kb"])
        self.assertEqual(done["stdout"], b"A" * (htmlk.MAX_RUN_OUTPUT + 1))

    def test_a_child_that_fails_still_reports_its_status_and_usage(self):
        htmlk = load_htmlk()
        done = htmlk.run_linux_process(
            ["/bin/sh", "-c", "printf out; exit 7"],
            cwd=os.getcwd(), timeout=30)
        self.assertEqual((done["returncode"], done["stdout"]), (7, b"out"))
        self.assertGreaterEqual(done["cpu_ms"], 0)
        self.assertGreaterEqual(done["elapsed_ms"], 0)
        # A shell this short may finish before the first post-exec sample.
        self.assertTrue(done["max_rss_kb"] is None
                        or isinstance(done["max_rss_kb"], int))


if __name__ == "__main__":
    unittest.main()
