"""Boot image builders resolve `<import>`: kernel ISO and Ring3 `--user-app-html`.

`scripts/build_boot.py` (kernel native and kernel C paths, the untimed
bounded check and the proof refusal) and `scripts/build_html_user_image.py`
compose a module program the same way `scripts/htmlk.py build` does, so a
`<kernel>` or `<program>` that imports a module no longer fails with
`<import> is not allowed under ...`.

Everything here runs without gcc, limine or QEMU: the resolved snapshot the
native backend compiles, the translated diagnostics, the static untimed check
and the fail-closed proof refusal. The real ISO boot of a module program is
`scripts/test_modules_qemu.py` in the CI QEMU lane.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler.htmlk import compile_html
from scripts import build_boot
from scripts import build_html_user_image as user_image

ROOT = Path(__file__).resolve().parents[1]
HTMLK = ROOT / "scripts/htmlk.py"

LIB = """\
<function name="twice" params="x:u64" returns="u64">
  <return value="x * 2"/>
</function>
"""

KERNEL_APP = """\
<kernel arch="x86_64">
  <import path="./lib.html"/>
  <onboot>
    <print value="twice(21)"/>
    <halt/>
  </onboot>
</kernel>
"""

USER_APP = """\
<program>
  <import path="./lib.html"/>
  <main>
    <print value="twice(21)"/>
    <halt/>
  </main>
</program>
"""

BROKEN_LIB = """\
<function name="twice" params="x:u64" returns="u64">
  <return value="x * "/>
</function>
"""

LOOP_LIB = """\
<function name="spin" params="x:u64" returns="u64">
  <let name="i" type="u64" value="0"/>
  <while test="i &lt; x">
    <set name="i" value="i + 1"/>
  </while>
  <return value="i"/>
</function>
"""

LOOP_APP = """\
<program>
  <import path="./loop.html"/>
  <main>
    <print value="spin(3)"/>
    <halt/>
  </main>
</program>
"""


class ModuleBuilderTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="htmlk-builder-modules-")
        self.work = Path(self._temp.name)
        for name, text in (("lib.html", LIB),
                           ("kernel-app.html", KERNEL_APP),
                           ("user-app.html", USER_APP),
                           ("broken-lib.html", BROKEN_LIB),
                           ("kernel-broken.html",
                            KERNEL_APP.replace("./lib.html", "./broken-lib.html")),
                           ("user-broken.html",
                            USER_APP.replace("./lib.html", "./broken-lib.html")),
                           ("loop.html", LOOP_LIB),
                           ("loop-app.html", LOOP_APP)):
            (self.work / name).write_text(text, encoding="utf-8")

    def tearDown(self):
        self._temp.cleanup()

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(HTMLK), *args],
                              capture_output=True, text=True, timeout=120)

    def test_composed_source_only_for_importing_files(self):
        self.assertIsNone(build_boot.composed_source(ROOT / "examples/kernel.html"))
        self.assertIsNone(build_boot.composed_source(ROOT / "examples/human-agent-program.html"))
        document = build_boot.composed_source(self.work / "kernel-app.html")
        self.assertIsNotNone(document)
        self.assertTrue(document.resolved)
        self.assertEqual(len(document.modules), 1)
        self.assertNotEqual(document.text, KERNEL_APP)

    def test_kernel_native_command_keeps_the_native_backend(self):
        source = ROOT / "examples/kernel.html"
        out = self.work / "out.o"
        command = build_boot.kernel_native_command(source, out, test_exit=True)
        self.assertEqual(command, [sys.executable,
                                   str(ROOT / "compiler/native_x86.py"),
                                   str(source), "--target", "kernel",
                                   "--out", str(out), "--qemu-test-exit"])
        joined = " ".join(command)
        self.assertIn("compiler/native_x86.py", joined)
        self.assertNotIn("compiler/htmlk.py", joined)
        self.assertNotIn("kernel.c", joined)

    def test_module_kernel_object_matches_the_htmlk_cli(self):
        source = self.work / "kernel-app.html"
        document = build_boot.composed_source(source)
        snapshot = self.work / "composed-source.html"
        snapshot.write_text(document.text, encoding="utf-8")
        built = self.work / "snapshot.o"
        result = subprocess.run(
            build_boot.kernel_native_command(snapshot, built, test_exit=True),
            capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        cli = self.work / "cli.o"
        result = self.cli("build", str(source), "--native", "--target", "kernel",
                          "--qemu-test-exit", "--out", str(cli), "--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(built.read_bytes(), cli.read_bytes())
        # The unresolved file is still refused by the bare backend: it is the
        # composed snapshot that carries the module into the object.
        refused = subprocess.run(
            build_boot.kernel_native_command(source, self.work / "raw.o",
                                             test_exit=True),
            capture_output=True, text=True, timeout=120)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("<import> is not allowed", refused.stderr)

    def test_import_free_native_object_is_unchanged(self):
        source = ROOT / "examples/kernel.html"
        self.assertIsNone(build_boot.composed_source(source))
        direct = self.work / "direct.o"
        result = subprocess.run(
            build_boot.kernel_native_command(source, direct, test_exit=False),
            capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        cli = self.work / "cli.o"
        result = self.cli("build", str(source), "--native", "--target", "kernel",
                          "--out", str(cli), "--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(direct.read_bytes(), cli.read_bytes())

    def test_kernel_c_source_compiles_the_resolved_document(self):
        source = self.work / "kernel-app.html"
        document = build_boot.composed_source(source)
        generated = build_boot.kernel_c_source(source, document)
        snapshot = self.work / "c-snapshot.html"
        snapshot.write_text(document.text, encoding="utf-8")
        expected = self.work / "expected.c"
        result = subprocess.run(
            [sys.executable, str(ROOT / "compiler/htmlk.py"), str(snapshot),
             "--out", str(expected)],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(generated, expected.read_text(encoding="utf-8"))

    def test_module_errors_name_the_module_file(self):
        broken = self.work / "kernel-broken.html"
        document = build_boot.composed_source(broken)
        with self.assertRaises(ValueError) as caught:
            build_boot.kernel_c_source(broken, document)
        self.assertIn("broken-lib.html", str(caught.exception))
        self.assertIn("line 2, column 3", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            build_boot.check_kernel_native_source(broken, document)
        self.assertIn("broken-lib.html", str(caught.exception))
        self.assertNotIn("composed-source", str(caught.exception))
        missing = self.work / "missing.html"
        missing.write_text(
            KERNEL_APP.replace("./lib.html", "./nowhere.html"), encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            build_boot.composed_source(missing)
        self.assertIn("does not exist", str(caught.exception))

    def test_user_image_builder_resolves_modules(self):
        source = self.work / "user-app.html"
        document = build_boot.composed_source(source)
        captured: dict[str, str] = {}

        class Stop(Exception):
            pass

        def fake_run(*args: object) -> str:
            arguments = [str(arg) for arg in args]
            captured["generated"] = Path(
                arguments[arguments.index("-c") + 1]).read_text(encoding="utf-8")
            raise Stop()

        original = user_image.run
        user_image.run = fake_run
        try:
            with self.assertRaises(Stop):
                user_image.build(source, self.work / "out.hke")
        finally:
            user_image.run = original
        self.assertEqual(captured["generated"],
                         compile_html(document.text, target="user"))
        self.assertFalse((self.work / "out.hke").exists())
        with self.assertRaises(ValueError) as caught:
            user_image.build(self.work / "user-broken.html", self.work / "out.hke")
        self.assertIn("broken-lib.html", str(caught.exception))

    def test_untimed_bounded_check_resolves_modules(self):
        build_boot.untimed_bounded_check(self.work / "user-app.html")
        with self.assertRaises(ValueError) as caught:
            build_boot.untimed_bounded_check(self.work / "loop-app.html")
        self.assertIn("--user-untimed-bounded", str(caught.exception))
        self.assertIn("loop.html", str(caught.exception))

    def test_proof_refuses_a_module_source_before_any_fetch(self):
        image = self.work / "app.hke"
        image.write_bytes(b"HKEX" + b"\0" * 28)
        cache = self.work / "cache"
        with self.assertRaises(ValueError) as caught:
            build_boot.build(ROOT / "examples/kernel.html", self.work / "out.iso",
                             cache, self.work / "work", True,
                             exception_idt=True, tss_ist=True, interactive_run=True,
                             user_app_image=image,
                             user_app_html_proof=self.work / "user-app.html")
        message = str(caught.exception)
        self.assertIn("--user-app-html-proof", message)
        self.assertIn("cannot resolve <import>", message)
        self.assertIn("htmlk bundle --library", message)
        self.assertFalse(cache.exists())


if __name__ == "__main__":
    unittest.main()
