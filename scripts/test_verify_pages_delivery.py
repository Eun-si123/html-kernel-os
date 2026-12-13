"""Regression tests for the published Pages delivery check.

Each test builds a tiny, complete Pages bundle, breaks exactly one property of
the delivery contract, and requires the check to report that property. The
positive tests exist so a broken check cannot pass by refusing everything.

No test contacts the public internet: the HTTP tests serve a local bundle and
the live-site run stays a separate, opt-in evidence command.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
from verify_pages_delivery import (  # noqa: E402
    ArtifactSource, Checker, MEDIA_TYPES, main, page_path, published_path)

REPO = SCRIPTS.parent
SCRIPT = SCRIPTS / "verify_pages_delivery.py"

INDEX = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="stylesheet" href="./styles.css?v=1"></head>
<body><a href="./play.html">play</a></body></html>"""
PLAY = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<script type="module" src="./play.js?v=1"></script></head>
<body><a href="./demo.iso">iso</a></body></html>"""
LIVE = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="stylesheet" href="../styles.css?v=1">
<script type="module" src="./live.js"></script></head><body></body></html>"""
PLAY_JS = """import V86 from './vendor/libv86.mjs';
const machine = {wasm_path: './vendor/v86.wasm', bios: {url: './vendor/seabios.bin'}};
const demo = './' + 'demo.iso';
"""
LIVE_JS = """import V86 from '../vendor/libv86.mjs';
const machine = {wasm_path: '../vendor/v86.wasm'};
"""
COMPILER = "def check(source):\n    return source\n"


def digest(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def iso_bytes() -> bytes:
    data = bytearray(0x8100)
    data[0x8001:0x8006] = b"CD001"
    return bytes(data)


def build_bundle(root: Path, repo: Path) -> None:
    files = {
        "index.html": INDEX.encode(),
        "play.html": PLAY.encode(),
        "styles.css": b"body{color:#111}\n",
        "play.js": PLAY_JS.encode(),
        "live/index.html": LIVE.encode(),
        "live/live.js": LIVE_JS.encode(),
        "vendor/libv86.mjs": b"export default class V86 {}\n",
        "vendor/v86.wasm": b"\0asm\x01\0\0\0",
        "vendor/seabios.bin": b"seabios",
        "demo.iso": iso_bytes(),
        "compiler/language.py": COMPILER.encode(),
        "examples/kernel.html": b"<kernel></kernel>\n",
        "examples/app.html": b"<program></program>\n",
    }
    for name, data in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    manifest = {
        "image": "demo.iso",
        "image_bytes": len(files["demo.iso"]),
        "image_sha256": digest(files["demo.iso"]),
        "user_source": "examples/app.html",
        "user_source_sha256": digest(files["examples/app.html"]),
        "kernel_source": "examples/kernel.html",
        "kernel_source_sha256": digest(files["examples/kernel.html"]),
        "embedded_source_sha256": digest(files["examples/app.html"]),
    }
    (root / "html-kernel-live.json").write_text(json.dumps(manifest), encoding="utf-8")
    compiler = {"files": {"language.py": {"bytes": len(files["compiler/language.py"]),
                                          "sha256": digest(files["compiler/language.py"])}}}
    (root / "compiler/manifest.json").write_text(json.dumps(compiler), encoding="utf-8")
    # The checkout the bundle was built from: site/ holds the site files and
    # examples/ the published sources, exactly as the Pages workflow copies them.
    for name in ("index.html", "play.html", "styles.css", "play.js",
                 "live/index.html", "live/live.js", "vendor/libv86.mjs",
                 "vendor/v86.wasm", "vendor/seabios.bin"):
        target = repo / "site" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((root / name).read_bytes())
    for name in ("kernel.html", "app.html"):
        target = repo / "examples" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((root / "examples" / name).read_bytes())
    (repo / "compiler").mkdir(parents=True, exist_ok=True)
    (repo / "compiler/language.py").write_bytes((root / "compiler/language.py").read_bytes())


class _Fixture(unittest.TestCase):
    """A complete bundle plus the checkout it was built from."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.bundle = base / "public"
        self.repo = base / "checkout"
        self.bundle.mkdir()
        self.repo.mkdir()
        build_bundle(self.bundle, self.repo)

    def codes(self, report: dict, severity: str = "error") -> set[str]:
        return {row["code"] for row in report["findings"] if row["severity"] == severity}

    def edit(self, name: str, old: bytes, new: bytes, *, mirror: bool = True) -> None:
        """Change the bundle, and by default the checkout copy it came from."""
        path = self.bundle / name
        text = path.read_bytes()
        self.assertIn(old, text)
        path.write_bytes(text.replace(old, new))
        twin = self.repo / "site" / name
        if mirror and twin.is_file():
            twin.write_bytes(path.read_bytes())


class ArtifactDeliveryTest(_Fixture):
    def run_check(self, pages=("index.html", "play.html", "live/index.html")) -> dict:
        checker = Checker(ArtifactSource(self.bundle), repo=self.repo)
        return checker.run(list(pages))

    # -- the contract holds ---------------------------------------------
    def test_complete_bundle_passes(self):
        report = self.run_check()
        self.assertEqual(report["counts"]["error"], 0, report["findings"])
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["mode"], "artifact")
        paths = {row["path"] for row in report["assets"]}
        for required in ("index.html", "play.html", "live/index.html", "styles.css",
                         "play.js", "live/live.js", "vendor/libv86.mjs",
                         "vendor/v86.wasm", "demo.iso", "html-kernel-live.json",
                         "compiler/manifest.json", "compiler/language.py"):
            self.assertIn(required, paths)
        assets = {row["path"]: row for row in report["assets"]}
        self.assertEqual(assets["vendor/v86.wasm"]["sha256"],
                         digest((self.bundle / "vendor/v86.wasm").read_bytes()))

    def test_script_named_module_and_binary_are_checked(self):
        report = self.run_check()
        paths = {row["path"] for row in report["assets"]}
        # Named only inside play.js / live.js, never in the HTML.
        self.assertIn("vendor/libv86.mjs", paths)
        self.assertIn("vendor/v86.wasm", paths)
        self.assertIn("vendor/seabios.bin", paths)

    # -- broken delivery -------------------------------------------------
    def test_absolute_reference_breaks_project_path_hosting(self):
        self.edit("index.html", b'"./styles.css?v=1"', b'"/styles.css?v=1"')
        report = self.run_check()
        self.assertIn("ref.absolute", self.codes(report))

    def test_missing_stylesheet_is_an_error(self):
        (self.bundle / "styles.css").unlink()
        report = self.run_check()
        self.assertIn("ref.missing", self.codes(report))

    def test_missing_module_named_only_in_javascript_is_an_error(self):
        (self.bundle / "vendor/libv86.mjs").unlink()
        report = self.run_check()
        missing = [row for row in report["findings"]
                   if row["code"] == "ref.missing" and "libv86.mjs" in row["subject"]]
        self.assertTrue(missing)

    def test_served_bytes_must_match_the_commit(self):
        (self.repo / "site/vendor/v86.wasm").write_bytes(b"\0asm\x01\0\0\1")
        report = self.run_check()
        self.assertIn("artifact.repo_mismatch", self.codes(report))

    def test_live_manifest_iso_digest_mismatch(self):
        data = bytearray((self.bundle / "demo.iso").read_bytes())
        data[-1] = 1
        (self.bundle / "demo.iso").write_bytes(bytes(data))
        report = self.run_check()
        self.assertIn("manifest.iso_sha256", self.codes(report))

    def test_live_manifest_source_digest_mismatch(self):
        (self.bundle / "examples/app.html").write_bytes(b"<program>changed</program>\n")
        report = self.run_check()
        self.assertIn("manifest.source_sha256", self.codes(report))

    def test_live_manifest_must_embed_the_published_source(self):
        manifest = json.loads((self.bundle / "html-kernel-live.json").read_text())
        manifest["embedded_source_sha256"] = "0" * 64
        (self.bundle / "html-kernel-live.json").write_text(json.dumps(manifest))
        report = self.run_check()
        self.assertIn("manifest.inconsistent", self.codes(report))

    def test_compiler_manifest_pin_mismatch(self):
        (self.bundle / "compiler/language.py").write_bytes(b"# changed\n")
        (self.repo / "compiler/language.py").write_bytes(b"# changed\n")
        report = self.run_check()
        self.assertIn("compiler_manifest.sha256", self.codes(report))

    def test_page_metadata_is_required(self):
        self.edit("live/index.html", b'<meta name="viewport" content="width=device-width,initial-scale=1">', b"")
        report = self.run_check()
        self.assertIn("page.viewport", self.codes(report))

    def test_page_needs_an_encoding_declaration(self):
        self.edit("index.html", b'<meta charset="utf-8">', b"")
        report = self.run_check()
        self.assertIn("page.charset", self.codes(report))

    def test_page_needs_a_language(self):
        self.edit("index.html", b'<html lang="ko">', b"<html>")
        report = self.run_check()
        self.assertIn("page.html_lang", self.codes(report))

    def test_iso_signature_is_required(self):
        data = bytearray(iso_bytes())
        data[0x8001:0x8006] = b"XXXXX"
        (self.bundle / "demo.iso").write_bytes(bytes(data))
        report = self.run_check()
        self.assertIn("iso.signature", self.codes(report))

    def test_two_cache_tokens_for_one_path_are_rejected(self):
        self.edit("index.html", b'<link rel="stylesheet" href="./styles.css?v=1">',
                  b'<link rel="stylesheet" href="./styles.css?v=1">'
                  b'<link rel="stylesheet" href="./styles.css?v=2">')
        self.assertIn("cache.mixed_version", self.codes(self.run_check()))

    def test_missing_entry_page_is_an_error(self):
        (self.bundle / "play.html").unlink()
        report = self.run_check()
        self.assertIn("page.status", self.codes(report))

    def test_finding_rows_carry_severity_and_detail(self):
        (self.bundle / "styles.css").unlink()
        report = self.run_check()
        row = next(row for row in report["findings"] if row["code"] == "ref.missing")
        self.assertEqual(set(row), {"code", "severity", "subject", "detail"})
        self.assertTrue(row["detail"])


class _Handler(BaseHTTPRequestHandler):
    """Serve a bundle directory with configurable media types and headers."""

    directory: Path
    overrides: dict[str, str] = {}
    cache_control: str | None = "max-age=600"

    def log_message(self, *args) -> None:  # noqa: ANN002 - silence test output
        return

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        path = published_path(self.path.split("?")[0])
        target = (self.directory / (path or "index.html")).resolve()
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file() or not target.is_relative_to(self.directory.resolve()):
            self.send_error(404)
            return
        body = target.read_bytes()
        expected = MEDIA_TYPES.get(Path(target).suffix.lower(), ("application/octet-stream",))
        content_type = self.overrides.get(str(Path(self.path).suffix.lower()), expected[0])
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if self.cache_control:
            self.send_header("Cache-Control", self.cache_control)
        self.end_headers()
        self.wfile.write(body)


class HttpDeliveryTest(_Fixture):
    def setUp(self) -> None:
        super().setUp()
        handler = type("Handler", (_Handler,),
                       {"directory": self.bundle, "overrides": {},
                        "cache_control": "max-age=600"})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/"

    def run_http(self, base: str | None = None) -> dict:
        checker = Checker(__import__("verify_pages_delivery").HttpSource(base or self.base),
                          repo=self.repo)
        return checker.run(["index.html", "play.html", "live/index.html"])

    def test_correct_http_delivery_passes(self):
        report = self.run_http()
        self.assertEqual(report["counts"]["error"], 0, report["findings"])
        self.assertEqual(report["mode"], "http")
        self.assertGreater(report["requests"] if "requests" in report else 1, 0)

    def test_wasm_must_be_served_as_webassembly(self):
        self.server.RequestHandlerClass.overrides = {".wasm": "application/octet-stream"}
        report = self.run_http()
        self.assertIn("ref.media_type", self.codes(report))

    def test_html_must_not_be_served_as_plain_text(self):
        self.server.RequestHandlerClass.overrides = {".html": "text/plain"}
        report = self.run_http()
        self.assertIn("page.media_type", self.codes(report))

    def test_missing_cache_control_is_reported(self):
        self.server.RequestHandlerClass.cache_control = None
        report = self.run_http()
        self.assertIn("cache.missing_header", self.codes(report, "warning"))

    def test_large_unversioned_emulator_binary_is_reported(self):
        big = self.bundle / "vendor/v86.wasm"
        big.write_bytes(b"\0asm" + b"\0" * (600 * 1024))
        (self.repo / "site/vendor/v86.wasm").write_bytes(big.read_bytes())
        report = self.run_http()
        warnings = {(row["code"], row["subject"]) for row in report["findings"]
                    if row["severity"] == "warning"}
        self.assertIn(("cache.unversioned_large", "vendor/v86.wasm"), warnings)

    def test_cross_origin_isolation_absence_is_a_note_not_an_error(self):
        report = self.run_http()
        notes = {row["code"] for row in report["findings"] if row["severity"] == "info"}
        self.assertIn("headers.cross_origin_isolation", notes)
        self.assertNotIn("headers.cross_origin_isolation", self.codes(report))

    def test_live_drift_is_a_warning_not_an_error(self):
        (self.repo / "site/styles.css").write_bytes(b"body{color:#222}\n")
        report = self.run_http()
        self.assertIn("artifact.repo_drift", self.codes(report, "warning"))
        self.assertNotIn("artifact.repo_drift", self.codes(report))


class CommandLineTest(unittest.TestCase):
    def test_both_modes_together_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(SCRIPT), "--artifact-dir", tmp,
                                     "--base", "https://example.invalid/"],
                                    capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 2)
        self.assertIn("at most one", result.stderr)

    def test_missing_artifact_directory_is_a_usage_error(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "--artifact-dir",
                                 "/nonexistent-pages-bundle"],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 2)

    def test_json_report_and_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bundle = base / "public"
            repo = base / "checkout"
            bundle.mkdir()
            repo.mkdir()
            build_bundle(bundle, repo)
            out = base / "report.json"
            ok = subprocess.run([sys.executable, str(SCRIPT), "--artifact-dir", str(bundle),
                                 "--repo", str(repo), "--json", "--report-out", str(out)],
                                capture_output=True, text=True, timeout=120)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            report = json.loads(out.read_text())
            self.assertEqual(report["schema_version"], 1)
            self.assertEqual(report["counts"]["error"], 0)
            broken = subprocess.run([sys.executable, str(SCRIPT), "--artifact-dir",
                                     str(bundle), "--repo", str(repo), "--page",
                                     "missing.html"], capture_output=True, text=True,
                                    timeout=120)
            self.assertEqual(broken.returncode, 1)
            self.assertIn("page.status", broken.stdout)


class HelperTest(unittest.TestCase):
    def test_published_path_refuses_escapes_and_decodes_percent_escapes(self):
        self.assertIsNone(published_path("../outside"))
        self.assertEqual(published_path("./a%20b.html"), "a b.html")
        self.assertEqual(published_path("/root/./x"), "root/x")
        self.assertEqual(page_path("./"), "index.html")

    def test_media_types_cover_every_published_binary(self):
        for suffix in (".html", ".css", ".js", ".mjs", ".json", ".wasm", ".bin", ".iso"):
            self.assertIn(suffix, MEDIA_TYPES)


if __name__ == "__main__":
    unittest.main()
