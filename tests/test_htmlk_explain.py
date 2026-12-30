"""The error catalog must stay true to the tools it explains.

`htmlk explain` is only worth reading if its examples are real. These tests
prove, for every documented code, that the failing example reproduces that
exact code with the recorded position and hint, and that the fixed example is
accepted by the same tool (the canonical compiler, or the exact command the
entry names). They also prove the catalog covers every code the Python tools
can emit, so a new diagnostic cannot ship without an explanation.

Runtime failure markers (HTMLK_DIVIDE_BY_ZERO, HTMLK_ARRAY_BOUNDS,
HTMLK_STACK_OVERFLOW, HTMLK_INPUT_ERROR: ...) are not compile-time codes and
are not in CATALOG: they are checked by actually executing a witness program
per row on generated C and --native in tests/test_runtime_failures.py, and
rendered from compiler.diagnostics.RUNTIME_FAILURES.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from scripts import htmlk_explain as explain

ROOT = Path(__file__).resolve().parents[1]
CMD = ROOT / "scripts/htmlk.py"
CODE_LITERAL = re.compile(r"""["'](HK[0-9]{3}(?:_[A-Z0-9]+)*)["']""")
# The one deliberately unknown code: it is the input of HK005_EXPLAIN's example.
DELIBERATELY_UNKNOWN = {"HK999"}


def cli(*args: str | Path, cwd: Path | None = None):
    return subprocess.run([sys.executable, str(CMD), *map(str, args)],
                          cwd=cwd or ROOT, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=120)


def slug(heading: str) -> str:
    """The GitHub anchor of a Markdown heading, without the leading '#'s."""
    text = heading.lstrip("#").strip().lower()
    text = re.sub(r"[`*_]", "", text)
    text = re.sub(r"[^a-z0-9 -]", "", text)
    return "-".join(text.split())


class CatalogCoverageTests(unittest.TestCase):
    def test_every_code_the_python_tools_emit_is_explained(self):
        emitted: dict[str, set[str]] = {}
        for folder in ("compiler", "scripts"):
            for path in sorted((ROOT / folder).glob("*.py")):
                for match in CODE_LITERAL.finditer(
                        path.read_text(encoding="utf-8")):
                    emitted.setdefault(match.group(1), set()).add(
                        path.relative_to(ROOT).as_posix())
        documented = {entry.code for entry in explain.CATALOG}
        self.assertEqual(sorted(set(emitted) - DELIBERATELY_UNKNOWN - documented),
                         [], "a code is emitted but has no explanation")
        self.assertEqual(sorted(documented - set(emitted)), [],
                         "the catalog documents a code nothing emits")

    def test_codes_are_unique_sorted_and_well_formed(self):
        codes = [entry.code for entry in explain.CATALOG]
        self.assertEqual(codes, sorted(codes))
        self.assertEqual(len(codes), len(set(codes)))
        known = set(codes)
        for entry in explain.CATALOG:
            with self.subTest(code=entry.code):
                self.assertRegex(entry.code, r"^HK[0-9]{3}_[A-Z0-9_]+$")
                self.assertIn(entry.category, explain.CATEGORIES)
                self.assertGreaterEqual(len(entry.title), 12)
                self.assertGreaterEqual(len(entry.meaning), 60)
                self.assertGreaterEqual(len(entry.causes), 2)
                self.assertGreaterEqual(len(entry.fix), 40)
                self.assertTrue(entry.related or entry.category != "language")
                for related in entry.related:
                    self.assertIn(related, known)
                    self.assertNotEqual(related, entry.code)
                self.assertTrue(entry.docs)
                for reference in entry.docs:
                    path = reference.split("#", 1)[0]
                    self.assertTrue((ROOT / path).is_file(), path)

    def test_every_prose_field_is_a_plain_string(self):
        # HK202_TYPE once stored one of its causes as a tuple, so the JSON
        # document serialized it as a list while `explain <code>` crashed on
        # `"- " + cause`. Keep every prose field a str so both outputs render.
        for entry in explain.CATALOG:
            with self.subTest(code=entry.code):
                for field in ("code", "title", "category", "meaning", "fix"):
                    self.assertIsInstance(getattr(entry, field), str, field)
                for field in ("causes", "related", "docs"):
                    values = getattr(entry, field)
                    self.assertIsInstance(values, tuple, field)
                    for value in values:
                        self.assertIsInstance(value, str, field)
                for example in (entry.failing, entry.fixed):
                    self.assertIsInstance(example.description, str)
                    for field in ("source", "command"):
                        value = getattr(example, field)
                        self.assertTrue(value is None or isinstance(value, str), field)
                    if example.produces is not None:
                        self.assertIsInstance(example.produces.code, str)
                        hint = example.produces.hint
                        self.assertTrue(hint is None or isinstance(hint, str))

    def test_documented_doc_anchors_exist(self):
        section = "docs/LANGUAGE_HUMAN_AGENT.md"
        anchors = {slug(line) for line in
                   (ROOT / section).read_text(encoding="utf-8").splitlines()
                   if line.startswith("#")}
        for entry in explain.CATALOG:
            for reference in entry.docs:
                if "#" not in reference:
                    continue
                path, _, anchor = reference.partition("#")
                if path != section:
                    continue
                with self.subTest(code=entry.code, anchor=anchor):
                    self.assertIn(anchor, anchors)

    def test_source_examples_declare_their_own_code_and_position(self):
        for entry in explain.CATALOG:
            example = entry.failing
            if example.kind != "source":
                self.assertIsNotNone(example.produces, entry.code)
                continue
            with self.subTest(code=entry.code):
                self.assertIsNotNone(example.produces)
                self.assertEqual(example.produces.code, entry.code)
                self.assertIn(example.target, ("kernel", "linux", "user"))
                self.assertTrue((example.source or "").startswith("<"))


class ToolchainExplanationTests(unittest.TestCase):
    """`HK310_TOOLCHAIN` must describe the generated-C path, not `--native`.

    The entry used to say that building or running "a native artifact" needs the
    C toolchain, which stopped being true when PR #191 added `--native`. These
    tests keep the prose, the recorded hint and the demonstrated fix together:
    the entry quotes the hint the CLI really emits, and its fixed example is the
    `--native` escape run on the very PATH that broke the default route.
    """

    def test_prose_names_the_generated_c_path_and_the_native_escape(self):
        from scripts.htmlk_report import toolchain_error

        entry = explain.resolve("HK310_TOOLCHAIN")
        prose = " ".join((entry.title, entry.meaning, entry.fix,
                          *entry.causes))
        self.assertIn("generated C", entry.meaning)
        self.assertIn("--native", prose)
        self.assertIn("no host toolchain", entry.meaning)
        # The kernel object is written without a toolchain; the ISO is not.
        self.assertIn("scripts/build_boot.py", prose)
        self.assertIn("xorriso", entry.meaning)
        self.assertNotIn("a native artifact needs", prose)
        self.assertEqual(entry.failing.produces.hint,
                         toolchain_error("gcc").hint)
        self.assertTrue((entry.fixed.command or "").endswith("--native"))

    def test_fixed_example_runs_on_the_empty_path_that_failed(self):
        evidence = explain.verify(explain.resolve("HK310_TOOLCHAIN"))
        self.assertEqual(evidence, {"code": "HK310_TOOLCHAIN",
                                    "failing": "HK310_TOOLCHAIN",
                                    "fixed": True})

    def test_json_carries_the_real_hint_and_the_native_command(self):
        document = explain.explain_document(explain.resolve("HK310"))
        failing = document["fix_example"]["failing"]
        self.assertEqual(failing["produces"]["code"], "HK310_TOOLCHAIN")
        self.assertIn("--native", failing["produces"]["hint"])
        self.assertIsNone(failing["produces"]["line"])
        fixed = document["fix_example"]["fixed"]
        self.assertIn("--native", fixed["command"])
        self.assertIsNone(fixed["produces"])


class RealToolVerificationTests(unittest.TestCase):
    def test_every_documented_example_reproduces_its_code_and_is_fixed(self):
        for entry in explain.CATALOG:
            with self.subTest(code=entry.code):
                evidence = explain.verify(entry)
                self.assertEqual(evidence["code"], entry.code)
                self.assertEqual(evidence["failing"], entry.code)
                self.assertTrue(evidence["fixed"])

    def test_verification_is_stable_when_repeated(self):
        codes = {"HK101_TAG", "HK210_USER_TARGET", "HK002_UTF8"}
        first = {entry.code: explain.verify(entry) for entry in explain.CATALOG
                 if entry.code in codes}
        second = {entry.code: explain.verify(entry) for entry in explain.CATALOG
                  if entry.code in codes}
        self.assertEqual(first, second)

    def test_verification_leaves_no_files_behind(self):
        before = sorted(p.name for p in ROOT.iterdir())
        explain.verify(explain.resolve("HK004_TEMPLATE"))
        explain.verify(explain.resolve("HK009_FMT_WRITE"))
        self.assertEqual(sorted(p.name for p in ROOT.iterdir()), before)


class ExplainCliTests(unittest.TestCase):
    def test_list_text_names_every_code_and_the_honest_limits(self):
        result = cli("explain", "--list")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = result.stdout.decode()
        for entry in explain.CATALOG:
            self.assertIn(entry.code, text)
            self.assertIn(entry.category, text)
        self.assertIn(f"({len(explain.CATALOG)})", text)
        self.assertIn("explain HK101", text)
        self.assertIn("not a native boot", text)

    def test_list_json_is_the_stable_catalog_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            before = sorted(p.name for p in Path(temp).iterdir())
            result = cli("explain", "--list", "--json", cwd=Path(temp))
            self.assertEqual(result.returncode, 0, result.stderr)
            document = json.loads(result.stdout)
            self.assertEqual(document, explain.catalog_document())
            self.assertEqual(document["schema_version"], 1)
            self.assertEqual(document["count"], len(explain.CATALOG))
            self.assertEqual([item["code"] for item in document["codes"]],
                             [entry.code for entry in explain.CATALOG])
            self.assertEqual(sorted(p.name for p in Path(temp).iterdir()), before)
        self.assertEqual(json.dumps(document, sort_keys=True),
                         json.dumps(explain.catalog_document(), sort_keys=True))

    def test_every_listed_code_renders_in_text_and_json(self):
        listing = cli("explain", "--list")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        listed = [line.split()[0] for line in listing.stdout.decode().splitlines()
                  if line.strip().startswith("HK")]
        self.assertEqual(listed, [entry.code for entry in explain.CATALOG])
        by_code = {entry.code: entry for entry in explain.CATALOG}
        for code in listed:
            entry = by_code[code]
            with self.subTest(code=code, mode="text"):
                text = cli("explain", code)
                self.assertEqual(text.returncode, 0, text.stderr.decode())
                body = text.stdout.decode()
                self.assertIn(code, body)
                self.assertIn(entry.title, body)
                self.assertIn("Why it happens:", body)
                flat = " ".join(body.split())
                for cause in entry.causes:
                    self.assertIn(" ".join(cause.split()), flat)
            with self.subTest(code=code, mode="json"):
                result = cli("explain", code, "--json")
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                document = json.loads(result.stdout)
                self.assertEqual(document, explain.explain_document(entry))
                self.assertEqual(document["code"], code)
                self.assertEqual(document["explain"]["causes"],
                                 list(entry.causes))
                for cause in document["explain"]["causes"]:
                    self.assertIsInstance(cause, str)

    def test_human_explanation_shows_both_examples_and_the_real_hint(self):
        result = cli("explain", "HK101_TAG")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = result.stdout.decode()
        self.assertIn("HK101_TAG", text)
        self.assertIn("<prnit value=\"42\"/>", text)
        self.assertIn("<print value=\"42\"/>", text)
        self.assertIn("Did you mean <print>?", text)
        self.assertIn("line 3, column 5", text)
        self.assertIn("Failing (linux)", text)
        self.assertIn("Fixed (linux)", text)

    def test_prefix_lowercase_and_exact_code_resolve_to_one_document(self):
        exact = cli("explain", "HK101_TAG", "--json")
        for token in ("HK101", "hk101_tag", " hk101 "):
            with self.subTest(token=token):
                resolved = cli("explain", token, "--json")
                self.assertEqual(resolved.returncode, 0, resolved.stderr)
                self.assertEqual(resolved.stdout, exact.stdout)

    def test_explain_json_shape_is_versioned_and_structured(self):
        document = json.loads(cli("explain", "HK301", "--json").stdout)
        self.assertEqual(set(document), {"schema_version", "ok", "code", "title",
                                         "category", "severity", "explain",
                                         "fix_example"})
        self.assertEqual(document["schema_version"], 1)
        self.assertTrue(document["ok"])
        self.assertEqual(document["code"], "HK301_BOUNDS")
        self.assertEqual(set(document["explain"]),
                         {"meaning", "causes", "fix", "related", "docs"})
        examples = document["fix_example"]
        self.assertEqual(set(examples), {"failing", "fixed", "verified_by"})
        self.assertEqual(examples["verified_by"], "tests/test_htmlk_explain.py")
        failing = examples["failing"]
        self.assertEqual(set(failing), {"kind", "description", "target", "source",
                                        "bytes_hex", "command", "produces",
                                        "accepts"})
        self.assertEqual(failing["produces"], {
            "code": "HK301_BOUNDS", "line": 3, "column": 5,
            "hint": ("Reduce input size, nesting, loop count, or static output "
                     "budget.")})
        self.assertIn("<repeat times=\"64\">", failing["source"])
        self.assertIsNone(failing["command"])
        self.assertIsNone(failing["bytes_hex"])
        fixed = examples["fixed"]
        self.assertIsNone(fixed["produces"])
        self.assertIsNone(fixed["command"])
        self.assertIn("<repeat times=\"4\">", fixed["source"])

    def test_unknown_code_fails_through_the_one_document_with_suggestions(self):
        with tempfile.TemporaryDirectory() as temp:
            result = cli("explain", "HK999", "--json", cwd=Path(temp))
        self.assertEqual(result.returncode, 1)
        document = json.loads(result.stdout)
        self.assertEqual(set(document), {"schema_version", "ok", "file", "target",
                                         "source_sha256", "generated_c_sha256",
                                         "diagnostics"})
        self.assertFalse(document["ok"])
        diagnostic, = document["diagnostics"]
        self.assertEqual(diagnostic["code"], "HK005_EXPLAIN")
        self.assertIn("--list", diagnostic["hint"])
        self.assertEqual(diagnostic["line"], None)

    def test_missing_code_and_conflicting_arguments_are_one_document(self):
        empty = cli("explain", "--json")
        self.assertEqual(empty.returncode, 1)
        self.assertEqual(json.loads(empty.stdout)["diagnostics"][0]["code"],
                         "HK005_EXPLAIN")
        both = cli("explain", "HK101", "--list", "--json")
        self.assertEqual(both.returncode, 1)
        self.assertEqual(json.loads(both.stdout)["diagnostics"][0]["code"],
                         "HK005_EXPLAIN")
        quiet = cli("explain", "HK999")
        self.assertEqual(quiet.returncode, 1)
        self.assertIn(b"HK005_EXPLAIN", quiet.stderr)
        self.assertIn(b"explain --list", quiet.stderr)

    def test_explain_command_hints_spell_the_full_invocation(self):
        command = "python3 scripts/htmlk.py explain"
        for entry in explain.CATALOG:
            with self.subTest(code=entry.code):
                self.assertNotIn("`htmlk explain", entry.fix)
        for code in ("HK100_COMPILE", "HK310_TOOLCHAIN"):
            with self.subTest(code=code):
                self.assertIn(f"`{command}", explain.resolve(code).fix)
        for args in (("HK101", "--list"), ()):
            with self.subTest(args=args):
                result = cli("explain", *args, "--json")
                self.assertEqual(result.returncode, 1)
                hint = json.loads(result.stdout)["diagnostics"][0]["hint"]
                self.assertIn(f"{command} HK101", hint)
                self.assertIn(f"{command} --list", hint)
        unknown = cli("explain", "HK999")
        self.assertEqual(unknown.returncode, 1)
        self.assertIn(f"{command} --list".encode(), unknown.stderr)


if __name__ == "__main__":
    unittest.main()
