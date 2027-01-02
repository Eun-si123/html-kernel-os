"""``@stdlib/<name>.html`` imports, confinement and the new fmt/text helpers.

A saved program anywhere may name a shipped module as
``<import path="@stdlib/<name>.html"/>``.  The loader resolves that one flat
file name against the single ``examples/stdlib`` directory beside the
compiler, keeps the display name ``@stdlib/<name>.html`` in manifests and
diagnostics (never an absolute path), and refuses every other ``@`` form,
traversal, subdirectory, symlink or wrong extension with ``HK232_PATH``.

This file pins that contract from a temporary directory outside the
repository and executes the five helpers added for the E2E gap audit:
``text.html`` (``find_byte_from``, ``parse_u64_range``, ``append_slice``) and
``fmt.html`` (``fmt_u64``, ``hex_decode``) on the direct x86-64 backend and,
when gcc is installed, on the generated-C oracle byte-for-byte.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, modules, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402

STDLIB = ROOT / "examples/stdlib"
HTMLK = ROOT / "scripts/htmlk.py"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
MASK64 = (1 << 64) - 1
TEXT_EXPORTS = [
    "is_ascii_digit",
    "is_ascii_space",
    "bytes_eq",
    "find_byte",
    "find_last_byte",
    "count_byte",
    "to_upper_inplace",
    "parse_u64",
    "find_byte_from",
    "parse_u64_range",
    "append_slice",
]
FMT_EXPORTS = ["fmt_u64", "hex_decode"]


def exports(text: str) -> list[str]:
    """The function names a module fragment exports, in document order."""
    return re.findall(r'<function name="([A-Za-z_][A-Za-z_0-9]*)"', text)


def write_app(directory: Path, body: str,
              imports: tuple[str, ...] = ("@stdlib/text.html",
                                          "@stdlib/fmt.html")) -> Path:
    lines = ["<program>"]
    lines += [f'  <import path="{item}"/>' for item in imports]
    lines += ["  <main>", body, "    <halt/>", "  </main>", "</program>"]
    path = directory / "app.html"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def compose_app(body: str, imports: tuple[str, ...] = (
        "@stdlib/text.html", "@stdlib/fmt.html"),
        extra: dict[str, str] | None = None) -> str:
    with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-src-") as directory:
        root = Path(directory)
        for name, text in (extra or {}).items():
            (root / name).write_text(text, encoding="utf-8")
        path = write_app(root, body, imports)
        return modules.prepare(path.read_text(encoding="utf-8"),
                               path=str(path)).text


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


def cli(*args: str | Path, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HTMLK), *map(str, args)],
                          cwd=cwd, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=120, check=False)


class PairMixin:
    """Run one source on N2 and, when gcc exists, on the generated-C oracle."""

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-run-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            self.assertEqual(result_of(native), (code, stdout, stderr))
            if GCC:
                oracle = run_c(source, work, stdin)
                self.assertEqual(result_of(oracle), result_of(native))


class StdlibResolutionTests(unittest.TestCase, PairMixin):
    """A temp-directory program resolves @stdlib/<name>.html with no repo path."""

    MATH_APP = (
        '<program>\n'
        '  <import path="@stdlib/math.html"/>\n'
        '  <main>\n'
        '    <print value="gcd_u64(84, 30)"/>\n'
        '    <halt/>\n'
        '  </main>\n'
        '</program>\n'
    )

    def test_resolves_outside_the_repo_and_reports_only_the_display_name(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-app-") as directory:
            path = Path(directory) / "app.html"
            path.write_text(self.MATH_APP, encoding="utf-8")
            report = diagnostics.check(self.MATH_APP, target="linux",
                                       file=str(path))
            self.assertTrue(report["ok"], report["diagnostics"])
            published = json.dumps(report)
            self.assertNotIn(str(STDLIB.resolve()), published)
            self.assertNotIn(str(ROOT.resolve()), published)
            text = (STDLIB / "math.html").read_text(encoding="utf-8")
            self.assertEqual(report["modules"], [{
                "file": "@stdlib/math.html",
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "bytes": len(text.encode("utf-8")),
                "role": "module",
            }])
            source = modules.prepare(self.MATH_APP, path=str(path)).text
            self.check_both(source, stdout=b"6\n")

    def test_the_same_stdlib_file_is_expanded_once_across_importers(self):
        body = ('    <print value="gcd_u64(84, 30)"/>\n'
                '    <print value="double_gcd(84, 30)"/>')
        lib = ('<import path="@stdlib/math.html"/>\n'
               '<function name="double_gcd" params="a:u64,b:u64" returns="u64">\n'
               '  <return value="gcd_u64(a, b) * 2"/>\n'
               '</function>\n')
        source = compose_app(body, imports=(
            "@stdlib/math.html", "@stdlib/math.html", "./lib.html"),
            extra={"lib.html": lib})
        self.check_both(source, stdout=b"6\n12\n")

    def test_shipped_stdlib_fragments_are_import_free_and_the_new_modules_parse(self):
        shipped = sorted(stdlib for stdlib in STDLIB.glob("*.html")
                         if not stdlib.name.endswith("-app.html"))
        fragments = []
        for path in shipped:
            scan = modules.scan(path.read_text(encoding="utf-8"))
            if scan.fragment:
                fragments.append(path.name)
                self.assertEqual(scan.imports, (), path.name)
        self.assertIn("text.html", fragments)
        self.assertIn("fmt.html", fragments)
        text = (STDLIB / "text.html").read_text(encoding="utf-8")
        self.assertEqual(exports(text), TEXT_EXPORTS)
        fmt = (STDLIB / "fmt.html").read_text(encoding="utf-8")
        self.assertTrue(modules.scan(fmt).fragment)
        self.assertEqual(exports(fmt), FMT_EXPORTS)
        self.assertEqual(len(FMT_EXPORTS), len(set(FMT_EXPORTS)))
        checked = diagnostics.check(fmt, target="linux", file="@stdlib/fmt.html")
        self.assertTrue(checked["ok"], checked["diagnostics"])
        self.assertEqual(checked.get("kind"), "module")

    def test_malformed_stdlib_paths_are_refused_before_any_file_access(self):
        bad = [
            "@stdlib/../math.html",
            "@stdlib/sub/math.html",
            "@stdlib/.hidden.html",
            "@stdlib/text.htm",
            "@stdlib/text.html/..",
            "@stdlib/",
            "@STDLIB/math.html",
            "@other/math.html",
            "@stdlib/math\\html.html",
        ]
        for item in bad:
            with self.subTest(path=item):
                source = ('<program>\n'
                          f'  <import path="{item}"/>\n'
                          '  <main><halt/></main>\n'
                          '</program>\n')
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "app.html"
                    path.write_text(source, encoding="utf-8")
                    report = diagnostics.check(source, target="linux",
                                               file=str(path))
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK232_PATH")
                self.assertIn("only @stdlib/<name>.html", diagnostic["message"])
                self.assertIn("@stdlib", diagnostic["hint"])

    def test_source_without_a_real_file_path_still_refuses_stdlib_imports(self):
        with self.assertRaises(modules.ModuleError) as caught:
            modules.prepare(self.MATH_APP)
        self.assertEqual(caught.exception.code, modules.IMPORT_ERROR)
        self.assertIn("real file path", str(caught.exception))

    def test_pure_stdlib_math_is_accepted_on_every_target(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.html"
            for target in ("linux", "kernel", "user"):
                with self.subTest(target=target):
                    source = self.MATH_APP
                    if target == "kernel":
                        source = (source.replace("<program>", '<kernel arch="x86_64">')
                                  .replace("</program>", "</kernel>")
                                  .replace("<main>", "<onboot>")
                                  .replace("</main>", "</onboot>"))
                    path.write_text(source, encoding="utf-8")
                    report = diagnostics.check(source, target=target,
                                               file=str(path))
                    self.assertTrue(report["ok"], report["diagnostics"])
                    self.assertEqual(report["modules"][0]["file"],
                                     "@stdlib/math.html")

    def test_linux_only_stdlib_module_maps_a_target_error_to_its_display_name(self):
        source = ('<program>\n'
                  '  <import path="@stdlib/text.html"/>\n'
                  '  <main>\n'
                  '    <print value="1"/>\n'
                  '    <halt/>\n'
                  '  </main>\n'
                  '</program>\n')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.html"
            path.write_text(source, encoding="utf-8")
            report = diagnostics.check(source, target="kernel", file=str(path))
        self.assertFalse(report["ok"])
        self.assertEqual(report["file"], "@stdlib/text.html")
        self.assertNotIn(str(ROOT), report["file"])
        self.assertTrue(report["diagnostics"])


class StdlibBoundaryTests(unittest.TestCase):
    """A patched STDLIB_ROOT proves the fail-closed filesystem checks."""

    APP = ('<program>\n'
           '  <import path="@stdlib/target.html"/>\n'
           '  <main>\n'
           '    <print value="1"/>\n'
           '    <halt/>\n'
           '  </main>\n'
           '</program>\n')

    def check_in_root(self, root: Path, text: str = APP,
                      app_dir: Path | None = None) -> dict:
        with mock.patch.object(modules, "STDLIB_ROOT", root):
            if app_dir is None:
                with tempfile.TemporaryDirectory(
                        prefix="htmlk-stdlib-app-") as directory:
                    path = Path(directory) / "app.html"
                    path.write_text(text, encoding="utf-8")
                    return diagnostics.check(text, target="linux", file=str(path))
            path = app_dir / "app.html"
            path.write_text(text, encoding="utf-8")
            return diagnostics.check(text, target="linux", file=str(path))

    def test_missing_or_symlinked_root_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            missing = root / "missing"
            report = self.check_in_root(missing)
            self.assertEqual(report["diagnostics"][0]["code"], "HK232_PATH")
            self.assertIn("standard library directory is missing",
                          report["diagnostics"][0]["message"])
            real = root / "real"
            real.mkdir()
            link = root / "link"
            link.symlink_to(real, target_is_directory=True)
            report = self.check_in_root(link)
            self.assertEqual(report["diagnostics"][0]["code"], "HK232_PATH")
            self.assertIn("symbolic link", report["diagnostics"][0]["message"])

    def test_symlink_directory_missing_and_bom_or_utf8_files_are_refused(self):
        cases = {
            "symlink": ("link.html", "symbolic link", "HK232_PATH"),
            "missing": ("gone.html", "does not exist", "HK232_PATH"),
            "directory": ("dir.html", "not a regular file", "HK232_PATH"),
            "utf8": ("utf8.html", "not valid UTF-8", "HK232_PATH"),
            "bom": ("bom.html", "UTF-8 BOM", "HK232_PATH"),
        }
        for name, (file_name, expected, code) in cases.items():
            with self.subTest(case=name), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                real = root / "real.html"
                real.write_text('<function name="f" params="x:u64" returns="u64">'
                                '<return value="x"/></function>\n', encoding="utf-8")
                if name == "symlink":
                    (root / file_name).symlink_to(real)
                elif name == "directory":
                    (root / file_name).mkdir()
                elif name == "utf8":
                    (root / file_name).write_bytes(b"\xff\xfe\x00")
                elif name == "bom":
                    (root / file_name).write_bytes(
                        b"\xef\xbb\xbf<function name=\"f\" params=\"x:u64\" "
                        b"returns=\"u64\"><return value=\"x\"/></function>\n")
                app = ('<program>\n'
                       f'  <import path="@stdlib/{file_name}"/>\n'
                       '  <main><halt/></main>\n'
                       '</program>\n')
                report = self.check_in_root(root, app)
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], code)
                self.assertIn(expected, diagnostic["message"])
                self.assertNotIn(str(root.resolve()), diagnostic["message"])

    def test_oversized_stdlib_file_hits_the_existing_limit(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            huge = root / "target.html"
            with huge.open("wb") as handle:
                handle.seek(modules.MAX_SOURCE_BYTES + 1)
                handle.write(b"\n")
            report = self.check_in_root(root)
            self.assertEqual(report["diagnostics"][0]["code"], "HK234_LIMIT")

    def test_stdlib_fragment_with_a_relative_import_is_refused(self):
        with tempfile.TemporaryDirectory() as td, \
                tempfile.TemporaryDirectory() as app_td:
            root = Path(td)
            (root / "target.html").write_text(
                '<import path="./inner.html"/>\n'
                '<function name="f" params="x:u64" returns="u64">'
                '<return value="x"/></function>\n', encoding="utf-8")
            (root / "inner.html").write_text(
                '<function name="g" params="x:u64" returns="u64">'
                '<return value="x"/></function>\n', encoding="utf-8")
            report = self.check_in_root(root, app_dir=Path(app_td))
            diagnostic = report["diagnostics"][0]
            self.assertEqual(diagnostic["code"], "HK232_PATH")
            self.assertIn("escapes the program directory", diagnostic["message"])
            self.assertEqual(report["file"], "@stdlib/target.html")
            self.assertNotIn(str(root.resolve()), json.dumps(report))

    def test_stdlib_cycle_message_uses_display_names_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "target.html").write_text(
                '<import path="@stdlib/second.html"/>\n'
                '<function name="fa" params="x:u64" returns="u64">'
                '<return value="x"/></function>\n', encoding="utf-8")
            (root / "second.html").write_text(
                '<import path="@stdlib/target.html"/>\n'
                '<function name="fb" params="x:u64" returns="u64">'
                '<return value="x"/></function>\n', encoding="utf-8")
            report = self.check_in_root(root)
            diagnostic = report["diagnostics"][0]
            self.assertEqual(diagnostic["code"], "HK231_CYCLE")
            self.assertIn("@stdlib/target.html -> @stdlib/second.html -> "
                          "@stdlib/target.html", diagnostic["message"])
            self.assertNotIn(str(root.resolve()), diagnostic["message"])

    def test_a_bytes_module_imported_from_the_patched_root_targets_display_name(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "target.html").write_text(
                '<function name="first" params="buf:bytes" returns="u64">'
                '<return value="buf[0]"/></function>\n', encoding="utf-8")
            with mock.patch.object(modules, "STDLIB_ROOT", root):
                with tempfile.TemporaryDirectory() as app_td:
                    path = Path(app_td) / "app.html"
                    path.write_text(self.APP, encoding="utf-8")
                    report = diagnostics.check(self.APP, target="kernel",
                                               file=str(path))
            self.assertFalse(report["ok"])
            self.assertEqual(report["file"], "@stdlib/target.html")
            codes = [item["code"] for item in report["diagnostics"]]
            self.assertIn("HK211_TARGET", codes)

    def test_resolve_stdlib_token_returns_path_and_display_name(self):
        absolute, display = modules.resolve_stdlib_token("@stdlib/math.html")
        self.assertEqual(display, "@stdlib/math.html")
        self.assertTrue(Path(absolute).is_file())
        for bad in ("@stdlib/../math.html", "@stdlib/sub/math.html",
                    "@stdlib/math.htm", "@other/math.html", "@stdlib/"):
            with self.subTest(token=bad):
                with self.assertRaises(modules.ModuleError) as caught:
                    modules.resolve_stdlib_token(bad)
                self.assertEqual(caught.exception.code, modules.PATH_ERROR)
                self.assertIsNone(caught.exception.line)
        with self.assertRaises(modules.ModuleError) as caught:
            modules.resolve_stdlib_token("@stdlib/nope.html")
        self.assertEqual(caught.exception.code, modules.PATH_ERROR)
        self.assertIn("does not exist", str(caught.exception))


class CliStdlibTests(unittest.TestCase):
    """The saved-file commands share the one resolver from any working directory."""

    APP = ('<program>\n'
           '  <import path="@stdlib/math.html"/>\n'
           '  <main>\n'
           '    <print value="gcd_u64(84, 30)"/>\n'
           '    <halt/>\n'
           '  </main>\n'
           '</program>\n')

    def test_check_json_native_run_and_fmt_from_a_temp_working_directory(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            app = work / "app.html"
            app.write_text(self.APP, encoding="utf-8")
            checked = cli("check", "app.html", "--json", cwd=work)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            report = json.loads(checked.stdout)
            self.assertTrue(report["ok"])
            self.assertEqual([item["file"] for item in report["modules"]],
                             ["@stdlib/math.html"])
            self.assertNotIn(str(ROOT.resolve()), checked.stdout)
            native_check = cli("check", "app.html", "--native", "--json",
                               cwd=work)
            self.assertEqual(native_check.returncode, 0, native_check.stderr)
            self.assertEqual([item["file"] for item in
                              json.loads(native_check.stdout)["modules"]],
                             ["@stdlib/math.html"])
            ran = cli("run", "app.html", "--native", cwd=work)
            self.assertEqual(ran.returncode, 0, ran.stderr)
            self.assertEqual(ran.stdout, "6\n")
            built = cli("build", "app.html", "--native", "--out", "app.bin",
                        cwd=work)
            self.assertEqual(built.returncode, 0, built.stderr)
            executed = subprocess.run([str(work / "app.bin")],
                                      capture_output=True, timeout=20,
                                      check=False)
            self.assertEqual(executed.stdout, b"6\n")
            formatted = cli("fmt", "--check", "app.html", cwd=work)
            self.assertEqual(formatted.returncode, 0, formatted.stderr)
            self.assertIn('path="@stdlib/math.html"', app.read_text("utf-8"))

    def test_check_kernel_target_names_the_stdlib_file_not_an_absolute_path(self):
        source = ('<program>\n'
                  '  <import path="@stdlib/text.html"/>\n'
                  '  <main>\n'
                  '    <print value="1"/>\n'
                  '    <halt/>\n'
                  '  </main>\n'
                  '</program>\n')
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / "app.html").write_text(source, encoding="utf-8")
            checked = cli("check", "app.html", "--target", "kernel", "--json",
                          cwd=work)
            self.assertEqual(checked.returncode, 1)
            report = json.loads(checked.stdout)
            self.assertEqual(report["file"], "@stdlib/text.html")
            self.assertNotIn(str(ROOT.resolve()), checked.stdout)
            self.assertTrue(report["diagnostics"])


class BundleStdlibTests(unittest.TestCase):
    """--library @stdlib/<name>.html uses the same resolver and flat rule."""

    APP = ('<program>\n'
           '<main>\n'
           '  <print value="gcd_u64(84, 30)"/>\n'
           '  <halt/>\n'
           '</main>\n'
           '</program>\n')

    def test_bundle_with_stdlib_library_runs_and_has_no_import_left(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            app = work / "app.html"
            app.write_text(self.APP, encoding="utf-8")
            out = work / "bundled.html"
            result = cli("bundle", "app.html", "--library", "@stdlib/math.html",
                         "--target", "linux", "--out", "bundled.html", "--json",
                         cwd=work)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(out.is_file())
            text = out.read_text(encoding="utf-8")
            self.assertEqual(modules.scan(text).imports, ())
            self.assertIn("gcd_u64", text)
            ran = cli("run", "bundled.html", "--native", cwd=work)
            self.assertEqual(ran.returncode, 0, ran.stderr)
            self.assertEqual(ran.stdout, "6\n")
            for target in ("user",):
                with self.subTest(target=target):
                    dest = work / f"bundled-{target}.html"
                    built = cli("bundle", "app.html", "--library",
                                "@stdlib/math.html", "--target", target,
                                "--out", dest.name, "--json", cwd=work)
                    self.assertEqual(built.returncode, 0, built.stderr)

    def test_bundle_linux_text_library_compiles_and_runs(self):
        body = ('<program>\n'
                '<main>\n'
                '  <let name="buf" type="bytes" length="8" text="ab,cd"/>\n'
                '  <print value="find_byte_from(buf, 0, 5, 44)"/>\n'
                '  <halt/>\n'
                '</main>\n'
                '</program>\n')
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / "app.html").write_text(body, encoding="utf-8")
            result = cli("bundle", "app.html", "--library",
                         "@stdlib/text.html", "--target", "linux",
                         "--out", "bundled.html", "--json", cwd=work)
            self.assertEqual(result.returncode, 0, result.stderr)
            bundled = (work / "bundled.html").read_text(encoding="utf-8")
            self.assertEqual(modules.scan(bundled).imports, ())
            ran = cli("run", "bundled.html", "--native", cwd=work)
            self.assertEqual(ran.returncode, 0, ran.stderr)
            self.assertEqual(ran.stdout, "2\n")

    def test_bundle_refuses_bad_stdlib_tokens_and_import_declaring_apps(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / "app.html").write_text(self.APP, encoding="utf-8")
            for index, token in enumerate((
                    "@stdlib/nope.html", "@stdlib/../math.html",
                    "@stdlib/sub/math.html", "@stdlib/math.htm",
                    "@other/math.html")):
                with self.subTest(token=token):
                    out = work / f"out{index}.html"
                    result = cli("bundle", "app.html", "--library", token,
                                 "--target", "linux", "--out", out.name,
                                 "--json", cwd=work)
                    self.assertEqual(result.returncode, 1)
                    self.assertFalse(out.exists())
                    diagnostic = json.loads(result.stdout)["diagnostics"][0]
                    self.assertEqual(diagnostic["code"], "HK232_PATH")
                    self.assertIn("@stdlib", diagnostic["message"])
                    self.assertNotIn(str(ROOT.resolve()), result.stdout)
            importing = ('<program>\n'
                         '  <import path="@stdlib/math.html"/>\n'
                         '  <main>\n'
                         '    <print value="gcd_u64(84, 30)"/>\n'
                         '    <halt/>\n'
                         '  </main>\n'
                         '</program>\n')
            (work / "imports.html").write_text(importing, encoding="utf-8")
            refused = cli("bundle", "imports.html", "--library",
                          "@stdlib/math.html", "--out", "refused.html",
                          "--json", cwd=work)
            self.assertEqual(refused.returncode, 1)
            diagnostic = json.loads(refused.stdout)["diagnostics"][0]
            self.assertEqual(diagnostic["code"], "HK230_IMPORT")
            self.assertIn("--library @stdlib/<name>.html",
                          diagnostic["message"])
            fragment = ('<import path="@stdlib/math.html"/>\n'
                        '<function name="one" params="x:u64" returns="u64">'
                        '<return value="x"/></function>\n')
            (work / "frag.html").write_text(fragment, encoding="utf-8")
            library = cli("bundle", "app.html", "--library", "frag.html",
                          "--out", "librefused.html", "--json", cwd=work)
            self.assertEqual(library.returncode, 1)
            self.assertEqual(json.loads(library.stdout)["diagnostics"][0]["code"],
                             "HK230_IMPORT")


class FmtU64Tests(unittest.TestCase, PairMixin):
    VALUES = [0, 1, 9, 10, 99, 100, 999, 1000, 1234567890,
              1 << 63, MASK64]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_decimal_format_matches_python_for_boundaries_and_offsets(self):
        lines = ['    <let name="buf" type="bytes" length="24"/>',
                 '    <let name="p" type="u64" value="0"/>']
        expected = []
        for value in self.VALUES:
            text = str(value).encode()
            lines.append(f'    <set name="p" value="fmt_u64(buf, 0, {value})"/>')
            lines.append('    <print value="p"/>')
            lines.append('    <print value="buf" length="p"/>')
            expected.append(str(len(text)).encode())
            expected.append(text)
        self.check_both(compose_app("\n".join(lines)),
                        stdout=b"\n".join(expected) + b"\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_offset_append_and_exact_capacity(self):
        body = "\n".join([
            '    <let name="out" type="bytes" length="24" text="x="/>',
            '    <let name="p" type="u64" value="2"/>',
            '    <set name="p" value="fmt_u64(out, p, 12345)"/>',
            '    <set name="p" value="fmt_u64(out, p, 0)"/>',
            '    <print value="p"/>',
            '    <print value="out" length="8"/>',
            '    <let name="exact" type="bytes" length="4"/>',
            '    <print value="fmt_u64(exact, 0, 9999)"/>',
            '    <print value="exact" length="4"/>',
        ])
        self.check_both(compose_app(body),
                        stdout=b"8\nx=123450\n4\n9999\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_a_full_buffer_faults_identically_on_both_backends(self):
        body = ('    <let name="small" type="bytes" length="3"/>\n'
                '    <print value="fmt_u64(small, 0, 9999)"/>')
        self.check_both(compose_app(body), code=66, stdout=b"",
                        stderr=BOUNDS_MARKER)


class HexDecodeTests(unittest.TestCase, PairMixin):
    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_valid_offsets_case_empty_and_invalid_inputs(self):
        body = "\n".join([
            '    <let name="hexs" type="bytes" length="16" text="xx4a6bFFyy"/>',
            '    <let name="out" type="bytes" length="8"/>',
            '    <let name="up" type="bytes" length="4" text="FF"/>',
            '    <let name="up2" type="bytes" length="8" text="00FFaa"/>',
            '    <let name="mixh" type="bytes" length="8" text="AbCd"/>',
            '    <let name="badh" type="bytes" length="8" text="4g"/>',
            '    <let name="bad2" type="bytes" length="8" text="41zz"/>',
            '    <print value="hex_decode(hexs, 2, 6, out)"/>',
            '    <print value="out" length="3"/>',
            '    <store name="out" index="0" value="65"/>',
            '    <print value="hex_decode(hexs, 2, 0, out)"/>',
            '    <print value="out" length="1"/>',
            '    <print value="hex_decode(up, 0, 2, out)"/>',
            '    <print value="out" length="1"/>',
            '    <print value="hex_decode(up2, 0, 6, out)"/>',
            '    <print value="out" length="3"/>',
            '    <print value="hex_decode(mixh, 0, 4, out)"/>',
            '    <print value="out" length="2"/>',
            '    <print value="hex_decode(badh, 0, 2, out)"/>',
            '    <print value="hex_decode(badh, 0, 3, out)"/>',
            '    <print value="hex_decode(bad2, 0, 4, out)"/>',
            '    <print value="hex_decode(hexs, 18446744073709551615, 4, out)"/>',
            '    <print value="hex_decode(hexs, 18446744073709551615, 0, out)"/>',
        ])
        expected = (b"3\n" + b"Jk\xff\n"
                    + b"0\nA\n"
                    + b"1\n\xff\n"
                    + b"3\n\x00\xff\xaa\n"
                    + b"2\n\xab\xcd\n"
                    + b"-1\n" * 3
                    + b"-1\n0\n")
        self.check_both(compose_app(body), stdout=expected)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_output_overrun_and_source_underrun_fault_with_bounds(self):
        cases = {
            "output": ('    <let name="hexs" type="bytes" length="8" '
                       'text="4a6bFF"/>\n'
                       '    <let name="out" type="bytes" length="2"/>\n'
                       '    <call value="hex_decode(hexs, 0, 6, out)"/>\n'
                       '    <print value="1"/>'),
            "source": ('    <let name="hexs" type="bytes" length="8" '
                       'text="4a6bFF41"/>\n'
                       '    <let name="out" type="bytes" length="8"/>\n'
                       '    <call value="hex_decode(hexs, 0, 12, out)"/>\n'
                       '    <print value="1"/>'),
            "start": ('    <let name="hexs" type="bytes" length="8" '
                      'text="4a6bFF"/>\n'
                      '    <let name="out" type="bytes" length="8"/>\n'
                      '    <call value="hex_decode(hexs, 16, 2, out)"/>\n'
                      '    <print value="1"/>'),
        }
        for name, body in cases.items():
            with self.subTest(case=name):
                self.check_both(compose_app(body), code=66, stdout=b"",
                                stderr=BOUNDS_MARKER)


class FindByteFromTests(unittest.TestCase, PairMixin):
    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_ranges_boundaries_and_absent_needles_match_the_oracle(self):
        data = b"abc,42,xyz"
        padded = b"abc" + b"\x00" * 9
        cases = [
            (data, 10, 0, 10, ord(",")),
            (data, 10, 4, 10, ord(",")),
            (data, 10, 4, 6, ord(",")),
            (data, 10, 3, 10, ord(",")),
            (data, 10, 0, 7, ord(",")),
            (data, 10, 2, 3, ord("c")),
            (data, 10, 3, 3, ord(",")),
            (data, 10, 5, 4, ord(",")),
            (data, 10, 10, 4, ord(",")),
            (data, 10, 99, 99, ord(",")),
            (data, 10, 0, 0, ord(",")),
            (data, 10, 5, 6, ord("2")),
            (padded, 12, 0, 12, 0),
            (padded, 12, 4, 12, 0),
            (padded, 12, 3, 12, 0),
            (padded, 12, 12, 12, 0),
            (padded, 12, 11, 12, 0),
            (data, 10, 0, 10, 300),
        ]
        lines = ['    <let name="abc" type="bytes" length="10" text="abc,42,xyz"/>',
                 '    <let name="pad" type="bytes" length="12" text="abc"/>']
        expected = []
        for buffer, capacity, start, end, needle in cases:
            name = "abc" if buffer is data else "pad"
            lines.append(f'    <print value="find_byte_from({name}, {start}, '
                         f'{end}, {needle})"/>')
            value = -1
            if start < end and needle <= 255:
                raw = bytes(buffer[:capacity])
                value = raw.find(bytes([needle]), start, end)
            expected.append(str(value).encode())
        self.check_both(compose_app("\n".join(lines)),
                        stdout=b"\n".join(expected) + b"\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_an_end_or_start_past_capacity_faults_with_bounds(self):
        body = ('    <let name="abc" type="bytes" length="10" '
                'text="abc,42,xyz"/>\n'
                '    <print value="find_byte_from(abc, 0, 11, 63)"/>')
        self.check_both(compose_app(body), code=66, stdout=b"",
                        stderr=BOUNDS_MARKER)
        body = ('    <let name="abc" type="bytes" length="10" '
                'text="abc,42,xyz"/>\n'
                '    <print value="find_byte_from(abc, 11, 12, 44)"/>')
        self.check_both(compose_app(body), code=66, stdout=b"",
                        stderr=BOUNDS_MARKER)


class ParseU64RangeTests(unittest.TestCase, PairMixin):
    SENTINEL = 777

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_slices_overflow_and_invalid_leave_out_untouched_on_false(self):
        text = b"007,42,18446744073709551615,18446744073709551616,1x,+3, 5"
        spans = [
            (0, 3),        # "007" -> 7
            (0, 2),        # "00" -> 0
            (1, 2),        # "0" -> 0
            (4, 6),        # "42"
            (7, 27),       # u64 max -> true
            (7, 26),       # 1844674407370955161 -> true
            (28, 48),      # u64 max + 1 -> false
            (49, 51),      # "1x" -> false
            (52, 54),      # "+3" -> false
            (55, 57),      # " 5" -> false
            (4, 4),        # empty -> false
            (6, 4),        # reversed -> false
        ]
        lines = [f'    <let name="digits" type="bytes" length="64" '
                 f'text="{text.decode()}"/>',
                 '    <array name="out" type="u64" length="1"/>']
        expected = []
        for start, end in spans:
            lines.append(f'    <store name="out" index="0" value="{self.SENTINEL}"/>')
            lines.append(f'    <if test="parse_u64_range(digits, {start}, '
                         f'{end}, out)">')
            lines.append('      <print value="1"/>')
            lines.append('      <else>')
            lines.append('        <print value="0"/>')
            lines.append('      </else>')
            lines.append('    </if>')
            lines.append('    <print value="out[0]"/>')
            piece = text[start:end] if start < end else b""
            if piece and all(48 <= c <= 57 for c in piece):
                number = int(piece.decode("ascii"))
                ok = number <= MASK64
            else:
                ok, number = False, self.SENTINEL
            expected.append(b"1" if ok else b"0")
            expected.append(str(number if ok else self.SENTINEL).encode())
        self.check_both(compose_app("\n".join(lines)),
                        stdout=b"\n".join(expected) + b"\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_end_or_start_past_capacity_faults_with_bounds(self):
        for start, end in ((0, 5), (5, 6)):
            with self.subTest(start=start, end=end):
                body = ('    <let name="four" type="bytes" length="4" '
                        'text="1234"/>\n'
                        '    <array name="out" type="u64" length="1"/>\n'
                        f'    <if test="parse_u64_range(four, {start}, '
                        f'{end}, out)">\n'
                        '      <print value="1"/>\n'
                        '      <else>\n'
                        '        <print value="0"/>\n'
                        '      </else>\n'
                        '    </if>')
                self.check_both(compose_app(body), code=66, stdout=b"",
                                stderr=BOUNDS_MARKER)


class AppendSliceTests(unittest.TestCase, PairMixin):
    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_offsets_empty_exact_capacity_and_wrap_guards(self):
        body = "\n".join([
            '    <let name="src" type="bytes" length="8" text="abcDEF"/>',
            '    <let name="dst" type="bytes" length="16"/>',
            '    <let name="p" type="u64" value="0"/>',
            '    <set name="p" value="append_slice(dst, p, src, 0, 0)"/>',
            '    <print value="p"/>',
            '    <set name="p" value="append_slice(dst, p, src, 0, 3)"/>',
            '    <set name="p" value="append_slice(dst, p, src, 3, 3)"/>',
            '    <print value="p"/>',
            '    <set name="p" value="append_slice(dst, p, src, 1, 2)"/>',
            '    <print value="p"/>',
            '    <print value="dst" length="8"/>',
            '    <print value="append_slice(dst, 18446744073709551615, src, 0, 1)"/>',
            '    <print value="append_slice(dst, 18446744073709551614, src, 0, 3)"/>',
            '    <print value="append_slice(dst, 0, src, 18446744073709551614, 3)"/>',
            '    <print value="dst" length="8"/>',
            '    <let name="exact" type="bytes" length="4"/>',
            '    <print value="append_slice(exact, 0, src, 0, 4)"/>',
            '    <print value="exact" length="4"/>',
        ])
        expected = (b"0\n6\n8\nabcDEFbc\n" + f"{MASK64}\n".encode() * 3
                    + b"abcDEFbc\n4\nabcD\n")
        self.check_both(compose_app(body), stdout=expected)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_destination_overrun_and_source_underrun_fault_with_bounds(self):
        cases = {
            "destination": ('    <let name="src" type="bytes" length="8" '
                            'text="abcDEF"/>\n'
                            '    <let name="dst" type="bytes" length="4"/>\n'
                            '    <call value="append_slice(dst, 0, src, 0, 5)"/>\n'
                            '    <print value="1"/>'),
            "source": ('    <let name="src" type="bytes" length="8" '
                       'text="abcDEF"/>\n'
                       '    <let name="dst" type="bytes" length="8"/>\n'
                       '    <call value="append_slice(dst, 0, src, 8, 1)"/>\n'
                       '    <print value="1"/>'),
            "position": ('    <let name="src" type="bytes" length="8" '
                         'text="abcDEF"/>\n'
                         '    <let name="dst" type="bytes" length="4"/>\n'
                         '    <call value="append_slice(dst, 4, src, 0, 1)"/>\n'
                         '    <print value="1"/>'),
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                self.check_both(compose_app(text), code=66, stdout=b"",
                                stderr=BOUNDS_MARKER)


if __name__ == "__main__":
    unittest.main()
