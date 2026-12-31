"""#4 audit regression: cumulative module bytes are capped while reading.

The module ceilings in ``compiler/modules.py`` (module count, nesting depth,
path length and the byte limit shared with the resolved document) apply to
every target - kernel, Ring3 (``user``) and Linux alike - because module
resolution runs before target-specific checks.  These tests do not change that
scope; they verify that a hostile import graph fails with ``HK234_LIMIT`` as
soon as the cumulative bytes would pass the limit, before more than the budget
is buffered, while ordinary imports resolve unchanged.
"""
from __future__ import annotations

import builtins
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from compiler import modules
from compiler.diagnostics import check
from compiler.htmlk import compile_html

MIB = 1024 * 1024


def module_source(index: int, size: int) -> str:
    """A valid function module padded with a comment to exactly ``size`` bytes."""
    head = (f'<function name="f{index}" params="x:u64" returns="u64">\n'
            '  <return value="x"/>\n</function>\n<!--')
    tail = "-->"
    pad = size - len(head.encode("utf-8")) - len(tail)
    assert pad >= 0
    return head + "p" * pad + tail


def program(imports: list[str]) -> str:
    return ('<kernel arch="x86_64">\n'
            + "".join(f'  <import path="./{name}"/>\n' for name in imports)
            + '  <onboot><print value="1"/><halt/></onboot>\n'
            '</kernel>\n')


class _CountingHandle:
    """File wrapper that records how many bytes each read returned."""

    def __init__(self, handle, name: str, reads: list[tuple[str, int]]):
        self._handle = handle
        self._name = name
        self._reads = reads

    def read(self, size: int = -1) -> bytes:
        chunk = self._handle.read(size)
        self._reads.append((self._name, len(chunk)))
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._handle.close()
        return False

    def __getattr__(self, name):
        return getattr(self._handle, name)


class CumulativeModuleLimitTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        # Four 3 MiB modules: the first two fit in the 8 MiB shared budget, the
        # third would take it to 9 MiB and must fail before being read whole.
        self.module_size = 3 * MIB
        self.module_names = [f"m{index}.html" for index in range(4)]
        for index, name in enumerate(self.module_names):
            (self.root / name).write_text(module_source(index, self.module_size),
                                          encoding="utf-8")
        self.app = self.root / "app.html"
        self.app_text = program(self.module_names)
        self.app.write_text(self.app_text, encoding="utf-8")

    def tearDown(self):
        self._temp.cleanup()

    def test_cumulative_imports_fail_before_buffering_past_the_limit(self):
        reads: list[tuple[str, int]] = []
        opened: list[str] = []
        targets = {str(self.root / name) for name in self.module_names}
        real_open = builtins.open

        def counting_open(file, mode="r", *args, **kwargs):
            handle = real_open(file, mode, *args, **kwargs)
            if str(file) in targets:
                opened.append(Path(file).name)
                return _CountingHandle(handle, Path(file).name, reads)
            return handle

        with mock.patch("builtins.open", counting_open):
            with self.assertRaises(modules.ModuleError) as caught:
                modules.prepare(self.app_text, path=str(self.app))

        error = caught.exception
        self.assertEqual(error.code, modules.LIMIT_ERROR)
        # The third module is the one that would cross the shared budget.
        self.assertIn("m2.html", str(error))
        self.assertIn(str(modules.MAX_SOURCE_BYTES), str(error))
        self.assertIn("already loaded", str(error))
        self.assertEqual(Path(error.file).name, "app.html")

        # Only the two modules that fit were opened and read at all; the third
        # and fourth were refused before any of their bytes were buffered, and
        # the total bytes read from modules never exceeded the cap.
        self.assertEqual(opened, ["m0.html", "m1.html"])
        self.assertNotIn("m3.html", opened)
        self.assertLessEqual(sum(count for _, count in reads), modules.MAX_SOURCE_BYTES)
        self.assertLessEqual(len(reads), 2)

    def test_the_cumulative_limit_code_is_the_same_for_every_target(self):
        # Module limits apply across kernel, Ring3 (user) and Linux: the same
        # HK234_LIMIT diagnostic comes back from every target's check.
        for target in ("kernel", "user", "linux"):
            with self.subTest(target=target):
                report = check(self.app_text, target=target, file=str(self.app))
                self.assertFalse(report["ok"])
                diagnostic, = report["diagnostics"]
                self.assertEqual(diagnostic["code"], modules.LIMIT_ERROR)
                self.assertIn("m2.html", diagnostic["message"])
                self.assertIn("shared by the program and its modules",
                              diagnostic["message"])

    def test_normal_imports_still_resolve_and_compile_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            lib = root / "lib"
            lib.mkdir()
            (lib / "math.html").write_text(
                '<function name="square" params="x:u64" returns="u64">\n'
                '  <return value="x * x"/>\n</function>\n', encoding="utf-8")
            (lib / "consts.html").write_text(
                '<function name="base" params="x:u64" returns="u64">\n'
                '  <return value="x + 100"/>\n</function>\n', encoding="utf-8")
            (lib / "math.html").write_text(
                '<import path="./consts.html"/>\n'
                + (lib / "math.html").read_text(encoding="utf-8"), encoding="utf-8")
            app = root / "app.html"
            app_text = ('<kernel arch="x86_64">\n'
                        '  <import path="./lib/math.html"/>\n'
                        '  <onboot>\n'
                        '    <print value="square(3)"/>\n'
                        '    <halt/>\n'
                        '  </onboot>\n'
                        '</kernel>\n')
            app.write_text(app_text, encoding="utf-8")
            # A single module below the shared budget (1 MiB) is also accepted.
            (root / "big.html").write_text(module_source(0, MIB), encoding="utf-8")
            big_app = root / "big-app.html"
            big_text = program(["big.html"])
            big_app.write_text(big_text, encoding="utf-8")

            document = modules.prepare(app_text, path=str(app))
            self.assertEqual(
                tuple(Path(name).name for name in document.modules),
                ("math.html", "consts.html"))
            self.assertIn("square", document.text)
            self.assertIn("base", document.text)
            for target in ("kernel", "user", "linux"):
                with self.subTest(target=target):
                    self.assertTrue(compile_html(document.text, target=target))

            big = modules.prepare(big_text, path=str(big_app))
            self.assertEqual(tuple(Path(name).name for name in big.modules),
                             ("big.html",))
            self.assertIn("f0", big.text)


if __name__ == "__main__":
    unittest.main()
