"""Explicit reusable source fragments: no imports, same typed compiler."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from compiler.htmlk import compile_html
from compiler.language import CompileError, MAX_SOURCE_BYTES
from scripts.htmlk_bundle import BundleError, bundle
from tests.test_htmlk_developer_cli import cli

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "examples/libraries-app.html"
LIB = ROOT / "examples/libraries/math.html"


class BundleTests(unittest.TestCase):
    def test_same_source_same_native_artifacts_and_multiple_libraries(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            a,b = d/"a.html",d/"b.html"
            for out in (a,b):
                result=cli("bundle",APP,"--library",LIB,"--target","user","--out",out,"--json")
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(json.loads(result.stdout)["sha256"],hashlib.sha256(out.read_bytes()).hexdigest())
            self.assertEqual(a.read_bytes(),b.read_bytes())
            self.assertEqual(cli("run",a).stdout,b"25\n")
            self.assertEqual(cli("run",APP).returncode,1)
            for source, dest in ((a,d/"a.hke"),(b,d/"b.hke")):
                self.assertEqual(cli("build",source,"--target","user","--out",dest).returncode,0)
            self.assertEqual((d/"a.hke").read_bytes(),(d/"b.hke").read_bytes())
        f='<function name="f" params="x:u64" returns="u64"><return value="g(x)"/></function>'
        g='<function name="g" params="x:u64" returns="u64"><return value="x + 1"/></function>'
        src='<kernel><onboot><print value="f(1)"/><halt/></onboot></kernel>'
        self.assertIn("htmlk_fn_g",compile_html(bundle(src,[f,g],target="kernel")))

    def test_exact_root_insertion_and_invalid_fragments(self):
        source=APP.read_text()
        lib=LIB.read_text()
        for prefix in ("","<!-- <program> fake -->\n","<!-- x -->\r\n","<!-- x\u2028y -->\n"):
            text=prefix+source.replace("<program>",'<PROGRAM arch="x86_64">').replace("</program>","</PROGRAM>")
            actual=bundle(text,[lib],target="user")
            self.assertTrue(actual.startswith(prefix+'<PROGRAM arch="x86_64">\n'))
            self.assertEqual(actual.replace("\n"+lib+"\n","",1),text)
        for fragments in ([],[lib]*9,[""],[lib,lib],["<onboot><print>x</print></onboot>"],
                          ["</kernel><kernel>"+lib],["<import path='/etc/passwd'/>"],
                          [lib+"<!--"],["<print>bad</print>"],["x"*MAX_SOURCE_BYTES]):
            with self.subTest(fragment=str(fragments)[:80]),self.assertRaises(CompileError):
                bundle(source,fragments,target="user")
        with self.assertRaisesRegex(CompileError,"explicit <program><main>"):
            bundle(source.replace("<main>","").replace("</main>",""),[lib],target="user")
        with self.assertRaises(CompileError):
            bundle(source,[lib],target="kernel")
        with self.assertRaisesRegex(CompileError,"recursive"):
            bundle(source,[lib.replace("square(x) + square(y)","sum_squares(x, y)")],target="user")

    def test_missing_or_symlinked_library_error_names_that_library(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out = root / "bundle.html"
            missing = root / "missing-lib.html"
            result = cli("bundle", APP, "--library", missing, "--out", out,
                         "--json")
            self.assertEqual(result.returncode, 1)
            report = json.loads(result.stdout)
            diagnostic, = report["diagnostics"]
            self.assertEqual(report["file"], str(missing))
            self.assertEqual(diagnostic["code"], "HK003_FILE")
            self.assertIn(str(missing), diagnostic["message"])
            self.assertFalse(out.exists())
            link = root / "link.html"
            link.symlink_to(LIB)
            linked = cli("bundle", APP, "--library", link, "--out", out, "--json")
            self.assertEqual(linked.returncode, 1)
            linked_report = json.loads(linked.stdout)
            linked_diagnostic, = linked_report["diagnostics"]
            self.assertEqual(linked_report["file"], str(link))
            self.assertEqual(linked_diagnostic["code"], "HK003_FILE")
            self.assertIn(str(link), linked_diagnostic["message"])
            self.assertIn("symlink", linked_diagnostic["hint"])
            self.assertFalse(out.exists())

    def test_fail_closed_cli_and_never_clobber(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            dest=root/"bundle.html"
            dest.write_bytes(b"KEEP")
            self.assertNotEqual(cli("bundle",APP,"--library",LIB,"--out",dest).returncode,0)
            self.assertEqual(dest.read_bytes(),b"KEEP")
            link=root/"link.html"
            link.symlink_to(LIB)
            missing=root/"missing.html"
            for library in (link,missing,"-"):
                self.assertNotEqual(cli("bundle",APP,"--library",library,"--out",missing).returncode,0)
                self.assertFalse(missing.exists())
            outlink=root/"outlink"
            outlink.symlink_to(dest)
            self.assertNotEqual(cli("bundle",APP,"--library",LIB,"--out",outlink).returncode,0)
            self.assertEqual(dest.read_bytes(),b"KEEP")


class BundleDiagnosticTests(unittest.TestCase):
    """A bundled file's diagnostic names that file, its own line and its text.

    The <import> path (M2-UX19) reports every diagnostic in the file it came
    from. `bundle` gives the same answer for the application and for each
    explicitly selected library, and the JSON keeps the application file's
    own SHA-256 as `source_sha256`.
    """

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.app = self.root / "app.html"
        self.app.write_text(APP.read_text(encoding="utf-8"), encoding="utf-8")
        self.good = self.root / "math.html"
        self.good.write_text(LIB.read_text(encoding="utf-8"), encoding="utf-8")
        self.broken = self.root / "broken.html"
        self.broken.write_text(
            LIB.read_text(encoding="utf-8").replace("x * x", "nope(x)"),
            encoding="utf-8")
        self.out = self.root / "bundle.html"

    def tearDown(self):
        self._temp.cleanup()

    def failing_bundle(self, *libraries: Path, source: Path | None = None) -> dict:
        args = ["bundle", source or self.app]
        for library in libraries:
            args += ["--library", library]
        done = cli(*args, "--target", "user", "--out", self.out, "--json")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertFalse(self.out.exists())
        return json.loads(done.stdout)

    def app_sha(self) -> str:
        return hashlib.sha256(self.app.read_bytes()).hexdigest()

    def test_a_library_error_names_the_library_its_line_and_snippet(self):
        report = self.failing_bundle(self.broken)
        diagnostic, = report["diagnostics"]
        self.assertEqual(report["file"], str(self.broken))
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (3, 3))
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(diagnostic["message"], "undefined function 'nope'")
        self.assertEqual(report["source_sha256"], self.app_sha())
        human = cli("bundle", self.app, "--library", self.broken,
                    "--target", "user", "--out", self.out)
        self.assertEqual(human.returncode, 1, human.stdout)
        shown = human.stderr.decode("utf-8")
        self.assertTrue(shown.startswith(f"{self.broken}:3:3: error "), shown)
        self.assertIn('     3 |   <return value="nope(x)"/>', shown)
        self.assertIn("       |   ^", shown)
        self.assertFalse(self.out.exists())

    def test_the_same_library_error_reads_as_it_does_through_import(self):
        importer = self.root / "import-app.html"
        importer.write_text(APP.read_text(encoding="utf-8").replace(
            "<main>", '<import path="./broken.html"/>\n  <main>', 1),
            encoding="utf-8")
        checked = cli("check", importer, "--target", "user", "--json")
        self.assertEqual(checked.returncode, 1)
        expected = json.loads(checked.stdout)
        bundled = self.failing_bundle(self.broken)
        self.assertEqual(expected["file"], str(self.broken))
        self.assertEqual(bundled["file"], expected["file"])
        self.assertEqual(bundled["diagnostics"], expected["diagnostics"])
        # Each report hashes its own application file, never the library.
        self.assertEqual(expected["source_sha256"],
                         hashlib.sha256(importer.read_bytes()).hexdigest())
        self.assertEqual(bundled["source_sha256"], self.app_sha())

    def test_an_application_error_keeps_the_application_line(self):
        broken = self.root / "bad-app.html"
        broken.write_text(APP.read_text(encoding="utf-8").replace(
            '<print value="sum_squares(a, b)"/>',
            '<print value="sum_squares(a, nope)"/>'), encoding="utf-8")
        report = self.failing_bundle(self.good, source=broken)
        diagnostic, = report["diagnostics"]
        self.assertEqual(report["file"], str(broken))
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (16, 5))
        self.assertEqual(diagnostic["message"], "undefined variable 'nope'")
        self.assertEqual(report["source_sha256"],
                         hashlib.sha256(broken.read_bytes()).hexdigest())
        human = cli("bundle", broken, "--library", self.good,
                    "--target", "user", "--out", self.out)
        shown = human.stderr.decode("utf-8")
        self.assertTrue(shown.startswith(f"{broken}:16:5: error "), shown)
        self.assertIn('    16 |     <print value="sum_squares(a, nope)"/>', shown)

    def test_a_one_line_application_keeps_its_own_column(self):
        # The root tag and the program share one line, so the text after the
        # insertion point is shifted in the composed document, not its column.
        text = ('<program><main><print value="sum_squares(3, 4)"/>'
                '<print value="nope"/><halt/></main></program>')
        one_line = self.root / "one-line.html"
        one_line.write_text(text, encoding="utf-8")
        report = self.failing_bundle(self.good, source=one_line)
        diagnostic, = report["diagnostics"]
        self.assertEqual(report["file"], str(one_line))
        self.assertEqual(diagnostic["line"], 1)
        self.assertEqual(diagnostic["column"],
                         text.index('<print value="nope"/>') + 1)
        self.assertEqual(diagnostic["message"], "undefined variable 'nope'")

    def test_each_selected_library_is_named_in_its_own_error(self):
        extra = self.root / "extra.html"
        extra.write_text(
            '<!-- a second fragment with its own function -->\n'
            '<function name="triple" params="x:u64" returns="u64">\n'
            '  <return value="x * 3"/>\n'
            '</function>\n', encoding="utf-8")
        broken_extra = self.root / "broken-extra.html"
        broken_extra.write_text(extra.read_text(encoding="utf-8").replace(
            "x * 3", "nope(x)"), encoding="utf-8")
        for libraries in ([self.broken, extra], [extra, self.broken]):
            with self.subTest(broken_first=libraries[0] is self.broken):
                report = self.failing_bundle(*libraries)
                diagnostic, = report["diagnostics"]
                self.assertEqual(report["file"], str(self.broken))
                self.assertEqual((diagnostic["line"], diagnostic["column"]), (3, 3))
        report = self.failing_bundle(self.good, broken_extra)
        diagnostic, = report["diagnostics"]
        self.assertEqual(report["file"], str(broken_extra))
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (3, 3))
        duplicated = self.failing_bundle(self.good, self.good)
        diagnostic, = duplicated["diagnostics"]
        self.assertEqual(duplicated["file"], str(self.good))
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (2, 1))
        self.assertEqual(diagnostic["message"], "function 'square' already defined")

    def test_a_library_fragment_error_is_positioned_in_the_library(self):
        syntax = self.root / "syntax.html"
        syntax.write_text(LIB.read_text(encoding="utf-8").replace("x * x", "x * "),
                          encoding="utf-8")
        report = self.failing_bundle(syntax)
        diagnostic, = report["diagnostics"]
        self.assertEqual(report["file"], str(syntax))
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (3, 3))
        self.assertIn("invalid expression", diagnostic["message"])
        comment = self.root / "comment.html"
        comment.write_text(LIB.read_text(encoding="utf-8") + "<!--",
                           encoding="utf-8")
        report = self.failing_bundle(comment)
        diagnostic, = report["diagnostics"]
        self.assertEqual(report["file"], str(comment))
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (8, 1))
        self.assertIn("only complete <!-- ... --> comments", diagnostic["message"])
        empty = self.root / "empty.html"
        empty.write_text("<!-- nothing here -->\n", encoding="utf-8")
        report = self.failing_bundle(empty)
        diagnostic, = report["diagnostics"]
        self.assertEqual(report["file"], str(empty))
        self.assertIsNone(diagnostic["line"])
        self.assertEqual(diagnostic["message"],
                         "library must contain at least one function")
        self.assertIn("<function>", diagnostic["hint"])

    def test_a_stdlib_library_is_named_by_its_token(self):
        report = self.failing_bundle(Path("@stdlib/math-app.html"))
        diagnostic, = report["diagnostics"]
        self.assertEqual(report["file"], "@stdlib/math-app.html")
        self.assertEqual((diagnostic["line"], diagnostic["column"]), (9, 3))
        self.assertIn("must not declare <import>", diagnostic["message"])
        self.assertIn("--library", diagnostic["hint"])
        human = cli("bundle", self.app, "--library", "@stdlib/math-app.html",
                    "--target", "user", "--out", self.out)
        shown = human.stderr.decode("utf-8")
        self.assertTrue(shown.startswith("@stdlib/math-app.html:9:3: error "),
                        shown)
        self.assertIn('     9 |   <import path="./math.html"/>', shown)
        bundled = cli("bundle", ROOT / "examples/stdlib/library-app.html",
                      "--library", "@stdlib/bits.html", "--target", "user",
                      "--out", self.out, "--json")
        self.assertEqual(bundled.returncode, 0, bundled.stdout)
        self.assertEqual(json.loads(bundled.stdout)["sha256"],
                         hashlib.sha256(self.out.read_bytes()).hexdigest())

    def test_direct_bundle_call_translates_lines_and_keeps_its_return_type(self):
        text = APP.read_text(encoding="utf-8")
        lib = self.broken.read_text(encoding="utf-8")
        with self.assertRaises(CompileError) as caught:
            bundle(text, [lib], target="user")
        self.assertIs(type(caught.exception), CompileError)
        self.assertEqual(str(caught.exception),
                         "library 1: line 3, column 3: undefined function 'nope'")
        with self.assertRaises(BundleError) as located:
            bundle(text, [lib], target="user",
                   paths=[str(self.app), str(self.broken)])
        self.assertEqual(located.exception.file, str(self.broken))
        self.assertEqual(located.exception.source_text, lib)
        self.assertEqual((located.exception.line, located.exception.column), (3, 3))
        with self.assertRaises(ValueError):
            bundle(text, [lib], target="user", paths=[str(self.app)])

    def test_named_paths_do_not_change_the_bundled_bytes(self):
        text, lib = APP.read_text(encoding="utf-8"), LIB.read_text(encoding="utf-8")
        plain = bundle(text, [lib], target="user")
        named = bundle(text, [lib], target="user",
                       paths=[str(self.app), str(self.good)])
        self.assertEqual(plain, named)
        self.assertEqual(hashlib.sha256(plain.encode("utf-8")).hexdigest(),
                         hashlib.sha256(named.encode("utf-8")).hexdigest())
