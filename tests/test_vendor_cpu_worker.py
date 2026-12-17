"""The vendored CPU Worker is a pinned build of the pinned emulator.

`site/vendor/libv86.mjs` (v64 build 6448e1f) starts its CPU Worker with
``new Worker(cpu_worker_url)`` and speaks its own init protocol. Both pages now
pass that option, so this file must exist, be the build the manifest records,
and stay paired with the pinned host library. A v64 worker from a later build
is not a substitute: it waits for a MessagePort this host never sends and the
machine fails with "Cannot read properties of undefined (reading 'close')".

These are static contracts. What the worker actually does is browser evidence
(scripts/check_site_browser.py, docs/WEBSITE_DESIGN.md).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "site/vendor"
MANIFEST = VENDOR / "cpu-worker.build.json"
WORKER = VENDOR / "cpu-worker.js"
LIB = VENDOR / "libv86.mjs"
LIVE_JS = ROOT / "site/live/live.js"
PLAY_JS = ROOT / "site/play.js"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CpuWorkerVendorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))

    def test_worker_bytes_match_the_manifest(self):
        self.assertTrue(WORKER.is_file(), "site/vendor/cpu-worker.js is missing")
        self.assertEqual(sha256(WORKER), self.manifest["sha256"])
        self.assertEqual(WORKER.stat().st_size, self.manifest["bytes"])

    def test_manifest_describes_its_provenance(self):
        self.assertEqual(self.manifest["kind"], "htmlk-vendor-cpu-worker")
        emulator = self.manifest["emulator"]
        self.assertEqual(emulator["repository"], "https://github.com/speedyHKjournalist/v64")
        self.assertRegex(emulator["commit"], r"^[0-9a-f]{40}$")
        source = self.manifest["source"]
        self.assertEqual(source["recipe"], "scripts/build_vendor_cpu_worker.py")
        self.assertRegex(source["tarball_sha256"], r"^[0-9a-f]{64}$")
        self.assertRegex(source["compiler_jar_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(source["compiler"], "closure-compiler v20210601")
        self.assertIn("BSD-2-Clause", self.manifest["license"])
        self.assertTrue((ROOT / source["recipe"]).is_file())
        # The upstream source is a public repository and the pinned commit must
        # be the one the tarball URL names, not a local edit.
        self.assertIn(emulator["commit"], source["tarball"])

    def test_worker_is_a_classic_script(self):
        """A classic Worker script, not an ES module.

        `libv86.mjs` calls `new Worker(url)` without `{type: "module"}`, so module
        syntax would break the load. Text matching cannot tell code from strings
        inside a minified bundle (it matched the words "IPSW import to add" once),
        so this asks a JavaScript parser instead.
        """
        text = WORKER.read_text(encoding="utf-8", errors="replace")
        self.assertIn("postMessage", text)
        self.assertNotIn("document.", text[:4096])
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required to parse the bundle as a classic script")

        def parses_as_classic(source: str) -> bool:
            # Node auto-detects modules for a .js path, so parse from stdin with
            # the CommonJS input type, which is what `new Worker(url)` uses.
            parsed = subprocess.run([node, "--input-type=commonjs", "--check", "-"],
                                    input=source, capture_output=True, text=True)
            return parsed.returncode == 0

        self.assertTrue(parses_as_classic(text),
                        "cpu-worker.js is not a classic script: " +
                        subprocess.run([node, "--input-type=commonjs", "--check", "-"],
                                       input=text, capture_output=True, text=True).stderr[-400:])
        # Guard the oracle: the same parser must reject the minified module form.
        self.assertFalse(parses_as_classic("var a=1;export{a as b};\n"),
                         "node --input-type=commonjs accepted an ES module, so it is "
                         "not the oracle used above")

    def test_worker_pairs_with_the_pinned_host_library(self):
        """A re-pinned libv86.mjs without a rebuilt worker must fail here."""
        self.assertEqual(sha256(LIB), self.manifest["emulator"]["libv86_sha256"])
        # The pinned host build names the worker default and passes no extra
        # MessagePort to "init"; both facts are what make this worker the match.
        library = LIB.read_text(encoding="utf-8", errors="replace")
        self.assertIn('new Worker(b.cpu_worker_url||"build/cpu-worker.js"', library)
        self.assertRegisteredPins()

    def assertRegisteredPins(self) -> None:
        """site/vendor/libv86.mjs is also pinned in the asset fetcher."""
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "fetch_browser_assets", ROOT / "scripts/fetch_browser_assets.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        remote, expected = module.ASSETS["libv86.mjs"]
        self.assertEqual(expected, sha256(LIB))
        self.assertEqual(remote, "build/libv86.mjs")

    def test_both_pages_run_the_guest_cpu_in_the_worker(self):
        live = LIVE_JS.read_text(encoding="utf-8")
        play = PLAY_JS.read_text(encoding="utf-8")
        self.assertIn("cpu_worker = true", live)
        self.assertIn("cpu_worker_url = CPU_WORKER_URL", live)
        self.assertIn("const CPU_WORKER_URL = '../vendor/cpu-worker.js'", live)
        self.assertIn("options.cpu_worker = true", play)
        self.assertIn("options.cpu_worker_url = './vendor/cpu-worker.js'", play)
        # Without the worker option the machine stays on the page's thread.
        self.assertIn("crypto.subtle.digest", live)  # untouched evidence path
        self.assertNotIn("cpu_worker_url: './vendor/cpu-worker.js'", live)

    def test_one_in_thread_retry_is_bounded(self):
        """Two failure shapes can trigger the retry (a Worker constructor that
        throws synchronously and an `emulator-error`), so the bound is structural:
        the retried machine is always created with the worker switched off, and a
        machine without the worker never retries."""
        cases = (
            (LIVE_JS.read_text(encoding="utf-8"), "inThreadRetry",
             "startMachine(data, label, false)"),
            (PLAY_JS.read_text(encoding="utf-8"), "workerRetryUsed",
             "mount(buffer, demo, false)"),
        )
        for source, flag, retry_call in cases:
            self.assertIn(retry_call, source,
                          "the retry must relaunch with the CPU Worker switched off")
            self.assertIn("!useWorker", source,
                          "a machine without the worker must not retry again")
            self.assertIn(f"{flag} = true", source)
            self.assertIn(f"{flag} = false", source,
                          f"{flag} must be reset for the next boot")
            self.assertIn("emulator-error", source)
            # A runtime failure must not relaunch the guest: only a machine that
            # produced no guest byte is a startup failure.
            self.assertIn("startup", source)
            self.assertIn("serial === ''", source)


if __name__ == "__main__":
    unittest.main()
