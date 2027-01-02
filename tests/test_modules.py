"""M2-UX19: static file modules resolved into one canonical document."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

from compiler import modules
from compiler.diagnostics import check, check_with_c
from compiler.htmlk import compile_html
from compiler.language import CompileError, parse

ROOT = Path(__file__).resolve().parents[1]
HTMLK = ROOT / "scripts/htmlk.py"
CHECK = ROOT / "scripts/htmlk_check.py"
EXAMPLE = ROOT / "examples/modules/app.html"

LIB = """\
<function name="square" params="x:u64" returns="u64">
  <return value="x * x"/>
</function>
<function name="sum_squares" params="x:u64,y:u64" returns="u64">
  <return value="square(x) + square(y)"/>
</function>
"""

CONSTS = """\
<!-- every exported name is one plain typed function -->
<function name="base" params="x:u64" returns="u64">
  <return value="x + 100"/>
</function>
"""

APP = """\
<kernel arch="x86_64">
  <import path="./lib/math.html"/>
  <onboot>
    <print value="sum_squares(3, 4)"/>
    <halt/>
  </onboot>
</kernel>
"""

INLINE = """\
<kernel arch="x86_64">
  <function name="base" params="x:u64" returns="u64">
    <return value="x + 100"/>
  </function>
  <function name="square" params="x:u64" returns="u64">
    <return value="x * x"/>
  </function>
  <function name="sum_squares" params="x:u64,y:u64" returns="u64">
    <return value="square(x) + square(y)"/>
  </function>
  <onboot>
    <print value="sum_squares(3, 4)"/>
    <halt/>
  </onboot>
</kernel>
"""


def tree(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def names(document: modules.Document) -> tuple[str, ...]:
    return tuple(Path(name).name for name in document.modules)


def parents(document: modules.Document) -> tuple[str, ...]:
    return tuple(Path(name).parent.name for name in document.modules)


def run(*args: str, cwd: Path):
    return subprocess.run([sys.executable, str(HTMLK), *map(str, args)], cwd=cwd,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=120)


class ModuleCompileTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        tree(self.root, {"lib/math.html": LIB, "lib/consts.html": CONSTS,
                         "app.html": APP, "inline.html": INLINE})
        # A nested module: math imports consts, so one import pulls in two files.
        (self.root / "lib" / "math.html").write_text(
            '<import path="./consts.html"/>\n' + LIB, encoding="utf-8")
        (self.root / "inline.html").write_text(INLINE, encoding="utf-8")

    def tearDown(self):
        self._temp.cleanup()

    def resolve(self, name: str = "app.html") -> modules.Document:
        return modules.prepare((self.root / name).read_text(encoding="utf-8"),
                               path=str(self.root / name))

    def test_nested_import_matches_the_same_program_written_in_one_file(self):
        document = self.resolve()
        self.assertEqual(names(document), ("math.html", "consts.html"))
        self.assertEqual(parents(document), ("lib", "lib"))
        inline = (self.root / "inline.html").read_text(encoding="utf-8")
        for target in ("linux", "user", "kernel"):
            with self.subTest(target=target):
                self.assertEqual(compile_html(document.text, target=target),
                                 compile_html(inline, target=target))

    def test_composed_document_parses_as_one_canonical_ast(self):
        document = self.resolve()
        self.assertEqual(set(parse(document.text).functions),
                         {"base", "square", "sum_squares"})
        self.assertEqual(document.text.count("<kernel"), 1)

    def test_every_line_maps_back_to_the_file_it_came_from(self):
        document = self.resolve()
        self.assertEqual(
            tuple(Path(part).name for part in document.locate(1, 1)[:1]),
            ("app.html",))
        composed = document.text.split("\n")
        square = next(index for index, line in enumerate(composed)
                      if 'name="square"' in line)
        file, line, column = document.locate(square + 1, 1)
        self.assertEqual((Path(file).name, line, column), ("math.html", 2, 1))

    def test_a_module_diagnostic_names_the_module_file_and_line(self):
        bad = LIB.replace("x * x", "nope(x)")
        tree(self.root, {"lib/bad.html": bad,
                         "bad.html": APP.replace("./lib/math.html", "./lib/bad.html")})
        report = check((self.root / "bad.html").read_text(encoding="utf-8"),
                       target="linux", file=str(self.root / "bad.html"))
        self.assertFalse(report["ok"])
        diagnostic = report["diagnostics"][0]
        self.assertEqual(Path(report["file"]).name, "bad.html")
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (2, 3))
        self.assertEqual(diagnostic["message"], "undefined function 'nope'")

    def test_the_same_file_imported_twice_is_expanded_once(self):
        tree(self.root, {
            "twice.html": APP.replace(
                '<import path="./lib/math.html"/>',
                '<import path="./lib/math.html"/>\n'
                '  <import path="./lib/math.html"/>')})
        document = self.resolve("twice.html")
        self.assertEqual(names(document), ("math.html", "consts.html"))
        self.assertEqual(compile_html(document.text, target="linux"),
                         compile_html((self.root / "inline.html").read_text(
                             encoding="utf-8"), target="linux"))

    def test_a_diamond_import_is_not_a_duplicate_definition(self):
        tree(self.root, {
            "lib/a.html": '<import path="./shared.html"/>\n'
                          '<function name="fa" params="x:u64" returns="u64">\n'
                          '  <return value="shared(x)"/>\n</function>\n',
            "lib/b.html": '<import path="./shared.html"/>\n'
                          '<function name="fb" params="x:u64" returns="u64">\n'
                          '  <return value="shared(x)"/>\n</function>\n',
            "lib/shared.html": '<function name="shared" params="x:u64" returns="u64">\n'
                               '  <return value="x + 1"/>\n</function>\n',
            "diamond.html": '<kernel arch="x86_64">\n'
                            '  <import path="./lib/a.html"/>\n'
                            '  <import path="./lib/b.html"/>\n'
                            '  <onboot><print value="fa(1) + fb(2)"/><halt/></onboot>\n'
                            '</kernel>\n'})
        document = self.resolve("diamond.html")
        self.assertEqual(names(document), ("a.html", "shared.html", "b.html"))
        self.assertIn("void kernel_main", compile_html(document.text,
                                                       target="kernel"))

    def test_a_module_can_reference_functions_from_another_module(self):
        tree(self.root, {
            "cross.html": APP.replace("./lib/math.html", "./lib/uses.html"),
            "lib/uses.html": '<import path="./math.html"/>\n'
                             '<function name="four" params="x:u64" returns="u64">\n'
                             '  <return value="square(x) + base(x)"/>\n</function>\n'})
        document = self.resolve("cross.html")
        self.assertIn("four", set(parse(document.text).functions))

    def test_single_file_sources_are_untouched_by_the_resolver(self):
        examples = sorted((ROOT / "examples").glob("*.html"))
        checked = 0
        for path in examples:
            source = path.read_text(encoding="utf-8")
            try:
                parse(source)
            except CompileError:
                continue  # a bundle fragment, not a program
            with self.subTest(example=path.name):
                document = modules.prepare(source, path=str(path))
                self.assertEqual(document.text, source)
                self.assertEqual(document.modules, ())
                checked += 1
        self.assertGreaterEqual(checked, 15)


class ModulePathTests(unittest.TestCase):
    """Every unsafe path is refused before anything is read."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        tree(self.root, {"lib/math.html": LIB, "app.html": APP})
        (self.root / "outside").mkdir()
        (self.root / "outside" / "secret.html").write_text(LIB, encoding="utf-8")

    def tearDown(self):
        self._temp.cleanup()

    def failure(self, source: str, name: str = "app.html") -> modules.ModuleError:
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        try:
            modules.prepare(source, path=str(path))
        except modules.ModuleError as error:
            return error
        raise AssertionError("the module graph was accepted")

    def import_app(self, target: str) -> str:
        return APP.replace("./lib/math.html", target)

    def test_a_missing_module_is_refused(self):
        error = self.failure(self.import_app("./lib/missing.html"))
        self.assertEqual(error.code, modules.PATH_ERROR)
        self.assertIn("does not exist", str(error))
        self.assertEqual((error.line, error.column), (2, 3))

    def test_a_parent_escape_is_refused_even_when_the_file_exists(self):
        error = self.failure(self.import_app("../outside/secret.html"))
        self.assertEqual(error.code, modules.PATH_ERROR)
        self.assertIn("escapes the program directory", str(error))

    def test_an_absolute_path_is_refused(self):
        for target in (str(self.root / "lib" / "math.html"), "~/secret.html",
                       "C:/secret.html"):
            with self.subTest(target=target):
                error = self.failure(self.import_app(target))
                self.assertEqual(error.code, modules.PATH_ERROR)

    def test_a_symlinked_module_is_refused(self):
        (self.root / "lib" / "link.html").symlink_to(self.root / "lib" / "math.html")
        error = self.failure(self.import_app("./lib/link.html"))
        self.assertEqual(error.code, modules.PATH_ERROR)
        self.assertIn("symbolic link", str(error))

    def test_a_symlinked_directory_is_refused(self):
        (self.root / "linked").symlink_to(self.root / "lib", target_is_directory=True)
        error = self.failure(self.import_app("./linked/math.html"))
        self.assertEqual(error.code, modules.PATH_ERROR)
        self.assertIn("symbolic link", str(error))

    def test_a_directory_and_a_non_html_name_are_refused(self):
        error = self.failure(self.import_app("./lib"))
        self.assertEqual(error.code, modules.IMPORT_ERROR)  # not a .html path
        error = self.failure(self.import_app("./lib/math.txt"))
        self.assertEqual(error.code, modules.IMPORT_ERROR)

    def test_a_module_that_is_not_utf8_is_refused(self):
        (self.root / "lib" / "bin.html").write_bytes(b"<function name=\"f\"\xff/>")
        error = self.failure(self.import_app("./lib/bin.html"))
        self.assertEqual(error.code, modules.PATH_ERROR)
        self.assertIn("UTF-8", str(error))

    def test_a_declaration_that_is_not_self_closing_is_refused(self):
        error = self.failure(
            '<kernel arch="x86_64">\n'
            '  <import path="./lib/math.html">\n'
            '  <onboot><print value="1"/><halt/></onboot>\n</kernel>\n')
        self.assertEqual(error.code, modules.IMPORT_ERROR)
        self.assertIn("self-closing", str(error))

    def test_an_import_inside_the_entrypoint_is_refused(self):
        error = self.failure(
            '<kernel arch="x86_64">\n'
            '  <onboot>\n    <import path="./lib/math.html"/>\n'
            '    <print value="1"/><halt/>\n  </onboot>\n</kernel>\n')
        self.assertEqual(error.code, modules.IMPORT_ERROR)
        self.assertIn("direct child of the <kernel>", str(error))
        self.assertIn("inside <onboot>", str(error))
        self.assertEqual((error.line, error.column), (3, 5))

    def test_unknown_attributes_and_a_bare_path_are_refused(self):
        for declaration in ('<import src="./lib/math.html"/>',
                            '<import path/>',
                            '<import path=""/>'):
            with self.subTest(declaration=declaration):
                error = self.failure(
                    '<kernel arch="x86_64">\n  ' + declaration +
                    '\n  <onboot><print value="1"/><halt/></onboot>\n</kernel>\n')
                self.assertEqual(error.code, modules.IMPORT_ERROR)


class ModuleContentTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        tree(self.root, {"lib/math.html": LIB, "app.html": APP})

    def tearDown(self):
        self._temp.cleanup()

    def failure(self, files: dict[str, str], app: str = APP,
                name: str = "app.html") -> CompileError:
        tree(self.root, {**files, name: app})
        path = self.root / name
        return modules.prepare(path.read_text(encoding="utf-8"), path=str(path))

    def importing(self, module: str) -> str:
        return APP.replace("./lib/math.html", module)

    def test_a_module_with_a_root_is_refused(self):
        with self.assertRaises(modules.ModuleError) as caught:
            self.failure({"lib/program.html": APP},
                         self.importing("./lib/program.html"))
        self.assertEqual(caught.exception.code, modules.IMPORT_ERROR)
        self.assertIn("is a program", str(caught.exception))

    def test_a_module_with_a_statement_is_refused(self):
        with self.assertRaises(modules.ModuleError) as caught:
            self.failure({"lib/print.html": '<print value="1"/>\n' + LIB},
                         self.importing("./lib/print.html"))
        self.assertEqual(caught.exception.code, modules.IMPORT_ERROR)
        self.assertIn("<print>", str(caught.exception))

    def test_a_module_without_functions_is_refused(self):
        with self.assertRaises(modules.ModuleError) as caught:
            self.failure({"lib/empty.html": "<!-- nothing exported -->\n"},
                         self.importing("./lib/empty.html"))
        self.assertEqual(caught.exception.code, modules.IMPORT_ERROR)
        self.assertIn("exports no <function>", str(caught.exception))

    def test_a_circular_import_names_the_chain(self):
        with self.assertRaises(modules.ModuleError) as caught:
            self.failure({
                "lib/a.html": '<import path="./b.html"/>\n'
                              '<function name="fa" params="x:u64" returns="u64">\n'
                              '  <return value="x"/>\n</function>\n',
                "lib/b.html": '<import path="./a.html"/>\n'
                              '<function name="fb" params="x:u64" returns="u64">\n'
                              '  <return value="x"/>\n</function>\n'},
                self.importing("./lib/a.html"))
        error = caught.exception
        self.assertEqual(error.code, modules.CYCLE_ERROR)
        self.assertIn("circular module import", str(error))
        self.assertEqual(len(str(error).split(" -> ")), 4)  # program, a, b and a again
        self.assertEqual(Path(error.file or "").name, "b.html")
        self.assertEqual((error.line, error.column), (1, 1))

    def test_a_file_that_imports_itself_is_a_cycle(self):
        with self.assertRaises(modules.ModuleError) as caught:
            self.failure({}, '<kernel arch="x86_64">\n'
                             '  <import path="./app.html"/>\n'
                             '  <onboot><print value="1"/><halt/></onboot>\n'
                             '</kernel>\n')
        self.assertEqual(caught.exception.code, modules.CYCLE_ERROR)

    def test_duplicate_functions_across_modules_are_refused(self):
        with self.assertRaises(modules.ModuleError) as caught:
            self.failure({
                "lib/second.html": LIB},
                APP.replace('<import path="./lib/math.html"/>',
                            '<import path="./lib/math.html"/>\n'
                            '  <import path="./lib/second.html"/>'))
        error = caught.exception
        self.assertEqual(error.code, modules.SYMBOL_ERROR)
        self.assertIn("'square'", str(error))
        self.assertIn("lib/math.html", str(error))

    def test_duplicate_functions_between_application_and_module_are_refused(self):
        report = check('<kernel arch="x86_64">\n'
                       '  <import path="./lib/math.html"/>\n'
                       '  <function name="square" params="x:u64" returns="u64">\n'
                       '    <return value="x"/>\n  </function>\n'
                       '  <onboot><print value="square(2)"/><halt/></onboot>\n'
                       '</kernel>\n',
                       target="linux", file=str(self.root / "app.html"))
        self.assertFalse(report["ok"])
        self.assertEqual(report["diagnostics"][0]["code"], modules.SYMBOL_ERROR)

    def test_too_many_modules_and_too_deep_a_chain_are_refused(self):
        files = {}
        for index in range(modules.MAX_MODULES + 1):
            files[f"m{index}.html"] = (
                f'<function name="f{index}" params="x:u64" returns="u64">\n'
                f'  <return value="x"/>\n</function>\n')
        many = ('<kernel arch="x86_64">\n' + "".join(
            f'  <import path="./m{i}.html"/>\n'
            for i in range(modules.MAX_MODULES + 1)) +
            '  <onboot><print value="1"/><halt/></onboot>\n</kernel>\n')
        with self.assertRaises(modules.ModuleError) as caught:
            self.failure(files, many, name="many.html")
        self.assertEqual(caught.exception.code, modules.LIMIT_ERROR)

        chain = {}
        for index in range(modules.MAX_MODULE_DEPTH + 1):
            chain[f"l{index}.html"] = (
                (f'<import path="./l{index + 1}.html"/>\n'
                 if index < modules.MAX_MODULE_DEPTH else "") +
                f'<function name="g{index}" params="x:u64" returns="u64">\n'
                f'  <return value="x"/>\n</function>\n')
        with self.assertRaises(modules.ModuleError) as caught:
            self.failure(chain, APP.replace("./lib/math.html", "./l0.html"),
                         name="deep.html")
        self.assertEqual(caught.exception.code, modules.LIMIT_ERROR)

    def test_an_import_without_a_file_path_is_refused(self):
        report = check(APP, target="linux", file="-")
        self.assertFalse(report["ok"])
        self.assertEqual(report["diagnostics"][0]["code"], modules.IMPORT_ERROR)
        self.assertIn("real file path", report["diagnostics"][0]["message"])

    def test_a_module_fragment_is_not_a_program(self):
        source = (self.root / "lib" / "math.html").read_text(encoding="utf-8")
        with self.assertRaises(modules.ModuleError):
            modules.prepare(source, path=str(self.root / "lib" / "math.html"))
        document = modules.prepare(source, path=str(self.root / "lib" / "math.html"),
                                   fragment_ok=True)
        self.assertTrue(document.fragment)
        self.assertIn("<onboot>", document.text)


class ModuleToolTests(unittest.TestCase):
    """The real CLI: check, build, run and fmt against module files."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        tree(self.root, {"lib/math.html": LIB, "lib/consts.html": CONSTS,
                         "app.html": APP, "inline.html": INLINE})
        (self.root / "lib" / "math.html").write_text(
            '<import path="./consts.html"/>\n' + LIB, encoding="utf-8")

    def tearDown(self):
        self._temp.cleanup()

    def test_native_run_executes_the_resolved_program(self):
        done = run("run", "app.html", "--native", cwd=self.root)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "25\n")

    def test_native_artifacts_are_byte_identical_to_the_inline_program(self):
        resolved = modules.prepare((self.root / "app.html").read_text(encoding="utf-8"),
                                   path=str(self.root / "app.html")).text
        inline = (self.root / "inline.html").read_text(encoding="utf-8")
        from compiler import native_x86
        encode = {"linux": native_x86.compile_source,
                  "user": native_x86.compile_user_source,
                  "kernel": native_x86.compile_kernel_source}
        # The machine code and data are identical; the embedded attestation
        # differs because it names the bytes that were actually compiled.
        sections = {"linux": lambda image: (image.text, image.data),
                    "user": lambda image: (image.code, image.data),
                    # The kernel object keeps its attestation in .rodata, so
                    # compare the code and the relocations, not that record.
                    "kernel": lambda image: (image.text, image.relocations,
                                             image.entry_size)}
        for target, build in encode.items():
            with self.subTest(target=target):
                self.assertEqual(sections[target](build(resolved)),
                                 sections[target](build(inline)))

    def test_build_writes_a_real_user_image_and_reports_its_modules(self):
        done = run("build", "app.html", "--native", "--target", "user",
                   "--out", "app.hke", "--json", cwd=self.root)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual((self.root / "app.hke").read_bytes()[:4], b"HKEX")
        self.assertEqual([Path(entry["file"]).name for entry in report["modules"]],
                         ["math.html", "consts.html"])
        self.assertEqual(report["resolved_sha256"],
                         modules.prepare((self.root / "app.html").read_text(
                             encoding="utf-8"),
                             path=str(self.root / "app.html")).digest)

    def test_check_reports_the_module_files_and_accepts_a_module_alone(self):
        done = subprocess.run([sys.executable, str(CHECK), "app.html", "--json"],
                              cwd=self.root, capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual([Path(entry["file"]).name for entry in report["modules"]],
                         ["math.html", "consts.html"])

        alone = subprocess.run([sys.executable, str(CHECK), "lib/math.html", "--json"],
                               cwd=self.root, capture_output=True, text=True,
                               timeout=60)
        fragment = json.loads(alone.stdout)
        self.assertTrue(fragment["ok"])
        self.assertEqual(fragment["kind"], "module")

    def test_a_module_diagnostic_is_rendered_in_its_own_file(self):
        tree(self.root, {"lib/bad.html": LIB.replace("x * x", "nope(x)"),
                         "bad.html": APP.replace("./lib/math.html", "./lib/bad.html")})
        done = subprocess.run([sys.executable, str(CHECK), "bad.html"],
                              cwd=self.root, capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertIn("lib/bad.html:2:3", done.stderr)
        self.assertIn('<return value="nope(x)"/>', done.stderr)
        self.assertIn("^", done.stderr)

    def test_native_check_predicts_the_resolved_build(self):
        checked = run("check", "app.html", "--native", "--target", "user",
                      "--json", cwd=self.root)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        report = json.loads(checked.stdout)
        self.assertEqual([Path(entry["file"]).name for entry in report["modules"]],
                         ["math.html", "consts.html"])
        built = run("build", "app.html", "--native", "--target", "user",
                    "--out", "app.hke", "--json", cwd=self.root)
        artifact = json.loads(built.stdout)["sha256"]
        self.assertEqual(report["native"]["artifact_sha256"], artifact)

        alone = run("check", "lib/math.html", "--native", "--target", "user",
                    "--json", cwd=self.root)
        self.assertEqual(alone.returncode, 0, alone.stderr)
        self.assertEqual(json.loads(alone.stdout)["kind"], "module")

    def test_building_a_module_file_is_refused(self):
        done = run("build", "lib/math.html", "--native", "--target", "user",
                   "--out", "x.hke", cwd=self.root)
        self.assertEqual(done.returncode, 1)
        self.assertIn("module", done.stderr)

    def test_fmt_preserves_imports_and_formats_module_files(self):
        messy = ('<kernel   arch="x86_64">\n'
                 "  <import   path='./lib/math.html'  />\n"
                 "      <onboot>\n     <print value='sum_squares(3, 4)'/>\n"
                 "        <halt/>\n  </onboot>\n</kernel>\n")
        tree(self.root, {"messy.html": messy})
        preview = run("fmt", "messy.html", cwd=self.root)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn('<import path="./lib/math.html"/>', preview.stdout)
        self.assertEqual(preview.stdout, APP)

        check_done = run("fmt", "--check", "app.html", "lib/math.html",
                         "lib/consts.html", cwd=self.root)
        self.assertEqual(check_done.returncode, 0, check_done.stdout + check_done.stderr)

        written = run("fmt", "--write", "messy.html", "--json", cwd=self.root)
        self.assertEqual(written.returncode, 0, written.stderr)
        self.assertEqual((self.root / "messy.html").read_text(encoding="utf-8"),
                         preview.stdout)
        record = json.loads(written.stdout)["files"][0]
        self.assertEqual([Path(name).name for name in record["modules"]],
                         ["math.html", "consts.html"])

    def test_explain_documents_every_module_code(self):
        for code in (modules.IMPORT_ERROR, modules.CYCLE_ERROR,
                     modules.PATH_ERROR, modules.SYMBOL_ERROR,
                     modules.LIMIT_ERROR):
            with self.subTest(code=code):
                done = run("explain", code, "--json", cwd=ROOT)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertTrue(json.loads(done.stdout)["ok"])


class ModuleExampleTests(unittest.TestCase):
    def test_the_shipped_example_resolves_and_runs_natively(self):
        document = modules.prepare(EXAMPLE.read_text(encoding="utf-8"),
                                   path=str(EXAMPLE))
        self.assertEqual(names(document), ("math.html", "consts.html"))
        done = run("run", str(EXAMPLE), "--native", cwd=ROOT)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "25\n109\n")

    def test_the_shipped_example_is_canonical_and_documented(self):
        done = run("fmt", "--check", str(EXAMPLE), "--json", cwd=ROOT)
        self.assertEqual(done.returncode, 0, done.stdout)
        for relative in ("lib/math.html", "lib/consts.html"):
            path = EXAMPLE.parent / relative
            checked = run("fmt", "--check", str(path), "--json", cwd=ROOT)
            self.assertEqual(checked.returncode, 0, checked.stdout)
        contract = (ROOT / "docs/M2_LANGUAGE_CONTRACT.md").read_text(encoding="utf-8")
        self.assertIn("examples/modules/app.html", contract)


class ModuleEditorAnchorTests(unittest.TestCase):
    """An editor can only mark the document it shows: anchor module errors."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        tree(self.root, {"lib/math.html": LIB, "app.html": APP})

    def tearDown(self):
        self._temp.cleanup()

    def test_an_anchored_diagnostic_points_at_the_import_declaration(self):
        tree(self.root, {
            "lib/bad.html": '<function name="square" params="x:u64" returns="u64">\n'
                            '  <!-- first line -->\n  <!-- second line -->\n'
                            '  <return value="nope(x)"/>\n</function>\n',
            "bad.html": APP.replace("./lib/math.html", "./lib/bad.html")})
        source = (self.root / "bad.html").read_text(encoding="utf-8")
        anchored = check(source, target="linux", file=str(self.root / "bad.html"),
                         anchor=True)
        self.assertFalse(anchored["ok"])
        self.assertEqual(Path(anchored["file"]).name, "bad.html")
        diagnostic = anchored["diagnostics"][0]
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (2, 3))
        self.assertIn("bad.html", diagnostic["message"])
        self.assertIn("undefined function 'nope'", diagnostic["message"])

        precise = check(source, target="linux", file=str(self.root / "bad.html"))
        self.assertEqual(Path(precise["file"]).name, "bad.html")
        self.assertEqual((precise["diagnostics"][0]["line"],
                          precise["diagnostics"][0]["column"]), (4, 3))


class ModuleLayoutTests(unittest.TestCase):
    """Imports anywhere in the root's children, including two on one line."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        tree(self.root, {"lib/math.html": LIB, "lib/consts.html": CONSTS})

    def tearDown(self):
        self._temp.cleanup()

    def test_two_imports_on_one_line_and_an_inline_root_resolve(self):
        source = ('<kernel arch="x86_64"><import path="./lib/math.html"/>'
                  '<import path="./lib/consts.html"/><onboot>'
                  '<print value="sum_squares(3, 4)"/><print value="base(0)"/>'
                  '<halt/></onboot></kernel>\n')
        path = self.root / "inline-root.html"
        path.write_text(source, encoding="utf-8")
        document = modules.prepare(source, path=str(path))
        self.assertEqual(names(document), ("math.html", "consts.html"))
        self.assertIn("void kernel_main", compile_html(document.text,
                                                      target="kernel"))
        done = run("run", "inline-root.html", "--native", cwd=self.root)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "25\n100\n")

    def test_a_duplicate_attribute_is_refused(self):
        source = ('<kernel arch="x86_64">\n'
                  '  <import path="./lib/math.html" path="./lib/consts.html"/>\n'
                  '  <onboot><print value="1"/><halt/></onboot>\n</kernel>\n')
        path = self.root / "duplicate.html"
        path.write_text(source, encoding="utf-8")
        with self.assertRaises(modules.ModuleError) as caught:
            modules.prepare(source, path=str(path))
        self.assertEqual(caught.exception.code, modules.IMPORT_ERROR)
        self.assertIn("duplicate attributes", str(caught.exception))

    def test_an_import_outside_the_root_names_the_top_level_not_None(self):
        source = ('<import path="./lib/math.html"/>\n'
                  '<kernel arch="x86_64">\n'
                  '  <onboot><print value="1"/><halt/></onboot>\n'
                  '</kernel>\n')
        path = self.root / "outside-root.html"
        path.write_text(source, encoding="utf-8")
        with self.assertRaises(modules.ModuleError) as caught:
            modules.prepare(source, path=str(path))
        error = caught.exception
        self.assertEqual(error.code, modules.IMPORT_ERROR)
        self.assertIn("direct child of the <kernel>", str(error))
        self.assertIn("top level of the file", str(error))
        self.assertNotIn("<None>", str(error))
        self.assertEqual((error.line, error.column), (1, 1))
        report = check(source, target="linux", file=str(path))
        self.assertFalse(report["ok"])
        self.assertEqual(report["diagnostics"][0]["code"], modules.IMPORT_ERROR)
        self.assertNotIn("<None>", report["diagnostics"][0]["message"])


class ModuleBomTests(unittest.TestCase):
    """A UTF-8 BOM is refused as an encoding marker, never as stray text."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        tree(self.root, {"lib/math.html": LIB, "app.html": APP})

    def tearDown(self):
        self._temp.cleanup()

    def test_prepare_refuses_a_bom_with_an_actionable_hint(self):
        with self.assertRaises(modules.ModuleError) as caught:
            modules.prepare("\ufeff" + APP, path=str(self.root / "app.html"))
        error = caught.exception
        self.assertEqual(error.code, "HK002_UTF8")
        self.assertIn("UTF-8 BOM", str(error))
        self.assertIn("UTF-8 BOM", error.hint or "")
        self.assertEqual((error.line, error.column), (1, 1))
        self.assertNotIn("only allowed inside <print>", str(error))

    def test_check_and_fmt_refuse_a_program_with_a_bom(self):
        raw = b"\xef\xbb\xbf" + APP.encode("utf-8")
        (self.root / "bom.html").write_bytes(raw)
        for command in (["check", "bom.html", "--json"],
                        ["fmt", "--json", "bom.html"]):
            with self.subTest(command=command[0]):
                if command[0] == "check":
                    done = subprocess.run([sys.executable, str(CHECK), *command[1:]],
                                          cwd=self.root, capture_output=True, text=True,
                                          timeout=60)
                    diagnostic = json.loads(done.stdout)["diagnostics"][0]
                else:
                    done = run(*command, cwd=self.root)
                    diagnostic = json.loads(done.stdout)["files"][0]["diagnostics"][0]
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertEqual(diagnostic["code"], "HK002_UTF8")
                self.assertIn("UTF-8 BOM", diagnostic["message"])
                self.assertIn("UTF-8 BOM", diagnostic["hint"])
        human = run("check", "bom.html", cwd=self.root)
        self.assertEqual(human.returncode, 1)
        self.assertIn("UTF-8 BOM", human.stderr)
        self.assertNotIn("HK105_TEXT", human.stderr)
        self.assertEqual((self.root / "bom.html").read_bytes(), raw)

    def test_an_imported_module_with_a_bom_is_refused_at_the_import(self):
        raw = b"\xef\xbb\xbf" + LIB.encode("utf-8")
        (self.root / "lib" / "math.html").write_bytes(raw)
        report = check(APP, target="linux", file=str(self.root / "app.html"))
        self.assertFalse(report["ok"])
        diagnostic = report["diagnostics"][0]
        self.assertEqual(diagnostic["code"], modules.PATH_ERROR)
        self.assertIn("UTF-8 BOM", diagnostic["message"])
        self.assertIn("UTF-8 BOM", diagnostic["hint"])
        self.assertIn("math.html", diagnostic["message"])
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (2, 3))
        self.assertNotIn("only allowed inside <print>", diagnostic["message"])
        self.assertEqual((self.root / "lib" / "math.html").read_bytes(), raw)

    def test_a_module_file_checked_alone_with_a_bom_is_refused(self):
        (self.root / "lib" / "bom-lib.html").write_bytes(b"\xef\xbb\xbf" + LIB.encode("utf-8"))
        done = subprocess.run([sys.executable, str(CHECK), "lib/bom-lib.html", "--json"],
                              cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        diagnostic = json.loads(done.stdout)["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK002_UTF8")
        self.assertIn("UTF-8 BOM", diagnostic["hint"])


class ModuleCliDiagnosticTests(unittest.TestCase):
    """Every CLI command names the file a module diagnostic really came from.

    `check` (generated C) already translated module diagnostics. `run`,
    `build --native`, `check --native` and `fmt` must give the same answer:
    the failing file's own path, line, caret and hint, and the application
    file's own SHA-256 as `source_sha256` (never the import-expanded text's).
    """

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        tree(self.root, {"lib/math.html": LIB, "lib/consts.html": CONSTS,
                         "app.html": APP})
        (self.root / "lib" / "math.html").write_text(
            '<import path="./consts.html"/>\n' + LIB, encoding="utf-8")
        tree(self.root, {
            # A module error on lib/broken.html line 2, reached from broken.html.
            "lib/broken.html": LIB.replace("x * x", "nope(x)"),
            "broken.html": APP.replace("./lib/math.html", "./lib/broken.html"),
            # A syntax error in a module: fmt's own parse step must translate it.
            "lib/syntax.html": LIB.replace("x * x", "x * "),
            "syntax.html": APP.replace("./lib/math.html", "./lib/syntax.html"),
            # An application error on line 6, after the import is expanded.
            "app_error.html": APP.replace(
                '<print value="sum_squares(3, 4)"/>',
                '<print value="sum_squares(3, 4)"/>\n'
                '    <let name="y" value="7"/>\n'
                '    <print value="y + missing_name"/>'),
            "solo.html": '<kernel arch="x86_64"><onboot>'
                         '<print value="missing_name"/><halt/></onboot></kernel>\n',
        })

    def tearDown(self):
        self._temp.cleanup()

    def app_sha(self, name: str) -> str:
        return hashlib.sha256((self.root / name).read_bytes()).hexdigest()

    def reports(self, name: str) -> dict[str, dict]:
        """The failure document each CLI command gives for one source file."""
        commands = {
            "check": ["check", name, "--json"],
            "check-native": ["check", name, "--native", "--json"],
            "run-native": ["run", name, "--native", "--json"],
            "build-native": ["build", name, "--native", "--target", "user",
                             "--out", name + ".hke", "--json"],
            "fmt": ["fmt", name, "--json"],
        }
        reports: dict[str, dict] = {}
        for label, args in commands.items():
            done = run(*args, cwd=self.root)
            self.assertEqual(done.returncode, 1, (label, done.stdout, done.stderr))
            document = json.loads(done.stdout)
            reports[label] = document["files"][0] if label == "fmt" else document
        return reports

    def test_check_native_reports_the_application_file_hash(self):
        checked = json.loads(run("check", "app.html", "--json", cwd=self.root).stdout)
        native = json.loads(run("check", "app.html", "--native", "--json",
                                cwd=self.root).stdout)
        executed = json.loads(run("run", "app.html", "--native", "--json",
                                  cwd=self.root).stdout)
        self.assertTrue(native["ok"] and executed["ok"])
        self.assertEqual(checked["source_sha256"], self.app_sha("app.html"))
        self.assertEqual(native["source_sha256"], checked["source_sha256"])
        self.assertNotEqual(native["source_sha256"], native["resolved_sha256"])
        # The native record still attests the import-expanded source it encoded.
        self.assertEqual(native["native"]["source_sha256"], native["resolved_sha256"])
        self.assertEqual(executed["native"]["source_sha256"],
                         native["resolved_sha256"])

    def test_a_module_error_is_reported_in_the_module_by_every_command(self):
        reports = self.reports("broken.html")
        expected = reports["check"]["diagnostics"]
        self.assertEqual(reports["check"]["file"], "lib/broken.html")
        self.assertEqual(expected[0]["line"], 2)
        fields = ("severity", "code", "message", "line", "column")
        for label, report in reports.items():
            with self.subTest(command=label):
                self.assertEqual(report["file"], "lib/broken.html")
                diagnostic, = report["diagnostics"]
                self.assertEqual({key: diagnostic[key] for key in fields},
                                 {key: expected[0][key] for key in fields})
                if label == "fmt":
                    # fmt keeps the compiler's hint and adds bundle advice for
                    # an `undefined function` (its documented library case).
                    self.assertTrue(
                        diagnostic["hint"].startswith(expected[0]["hint"]))
                else:
                    self.assertEqual(report["diagnostics"], expected)
                self.assertEqual(report["source_sha256"], self.app_sha("broken.html"))

    def test_human_output_points_into_the_module_for_run_build_and_fmt(self):
        for args in (["run", "broken.html", "--native"],
                     ["build", "broken.html", "--native", "--target", "user",
                      "--out", "human.hke"],
                     ["fmt", "broken.html"]):
            with self.subTest(command=args[0]):
                done = run(*args, cwd=self.root)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertTrue(done.stderr.startswith(
                    "lib/broken.html:2:3: error "), done.stderr)
                self.assertIn('     2 |   <return value="nope(x)"/>', done.stderr)
                self.assertIn("       |   ^", done.stderr)

    def test_a_module_syntax_error_is_placed_in_the_module(self):
        reports = self.reports("syntax.html")
        self.assertEqual(reports["check"]["file"], "lib/syntax.html")
        self.assertEqual(reports["check"]["diagnostics"][0]["line"], 2)
        for label, report in reports.items():
            with self.subTest(command=label):
                self.assertEqual(report["file"], "lib/syntax.html")
                self.assertEqual(report["diagnostics"],
                                 reports["check"]["diagnostics"])

    def test_an_application_error_keeps_the_application_line_and_hash(self):
        reports = self.reports("app_error.html")
        expected = reports["check"]["diagnostics"]
        self.assertEqual(reports["check"]["file"], "app_error.html")
        self.assertEqual(expected[0]["line"], 6)
        for label, report in reports.items():
            with self.subTest(command=label):
                self.assertEqual(report["file"], "app_error.html")
                self.assertEqual(report["diagnostics"], expected)
                self.assertEqual(report["source_sha256"],
                                 self.app_sha("app_error.html"))
        human = run("run", "app_error.html", "--native", cwd=self.root)
        self.assertTrue(human.stderr.startswith("app_error.html:6:5: error "),
                        human.stderr)
        self.assertIn('     6 |     <print value="y + missing_name"/>',
                      human.stderr)

    def test_a_single_file_failure_is_unchanged(self):
        reports = self.reports("solo.html")
        expected = reports["check"]["diagnostics"]
        for label, report in reports.items():
            with self.subTest(command=label):
                self.assertEqual(report["file"], "solo.html")
                self.assertEqual(report["diagnostics"], expected)
                self.assertEqual(report["source_sha256"], self.app_sha("solo.html"))
                self.assertNotIn("resolved_sha256", report)
