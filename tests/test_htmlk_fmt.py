"""Canonical `htmlk fmt` contract: deterministic layout that cannot change meaning.

The formatter is only trusted if the canonical compiler agrees. These tests
compare the typed statement tree and the generated C of every shipped example
before and after formatting, check that formatting is idempotent, and exercise
`--check`/`--write`/`--json`, fail-closed invalid input and the file-system
boundaries. A passing formatting test is not a QEMU boot or a usability study.
"""
from __future__ import annotations

from dataclasses import asdict
import glob
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest

from compiler.htmlk import compile_html
from compiler.ir import lower
from compiler.language import CompileError, parse
from scripts import htmlk_fmt as fmt

ROOT = Path(__file__).resolve().parents[1]
CMD = ROOT / "scripts/htmlk.py"
STANDALONE = ROOT / "scripts/htmlk_fmt.py"
EXAMPLES = sorted(glob.glob(str(ROOT / "examples/**/*.html"), recursive=True))
STARTERS = sorted(glob.glob(str(ROOT / "examples/starters/*.html")))


def cli(*args: str | Path, stdin: str | None = None):
    return subprocess.run([sys.executable, str(CMD), *map(str, args)],
                          cwd=ROOT, input=stdin,
                          stdin=None if stdin is not None else subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=120)


def accepted_targets(source: str) -> tuple[str, ...]:
    found = []
    for target in fmt.TARGETS:
        try:
            compile_html(source, target=target)
        except CompileError:
            continue
        found.append(target)
    return tuple(found)


def ir_fingerprint(source: str, target: str) -> str:
    """Typed IR with source positions and the source hash removed.

    Everything else - types, bindings, scopes, rules, budgets, print bytes -
    must be identical for formatted source, so lowering cannot drift.
    """

    def strip(value):
        if isinstance(value, dict):
            return {key: strip(item) for key, item in value.items()
                    if key not in {"pos", "source_sha256"}}
        if isinstance(value, (list, tuple)):
            return [strip(item) for item in value]
        return value

    return json.dumps(strip(asdict(lower(source, target=target))),
                      sort_keys=True, default=str)


def generated_c(source: str) -> dict[str, str]:
    return {target: compile_html(source, target=target)
            for target in accepted_targets(source)}


MESSY = """\
<!-- one line root, tabs, entities and a nested one-liner -->
<kernel arch="x86_64"><onboot>
\t<let name="a"   value="1" />
  <print>tab &amp; "quote" &lt;tag&gt;</print>
  <array name="items" values="3, 7, 2"/>
      <if test="a &lt; 2"><print value="a"/><else><print>no</print></else></if>
  <repeat times="2"><print value="a"/></repeat>
  <halt/>
</onboot></kernel>
"""


def relayout(source: str, seed: int) -> str:
    """Re-spell attributes and whitespace without changing any program meaning.

    Attribute quoting/entities (`&lt;` vs `<`) and every run of whitespace
    between elements are layout for the canonical parser, so a formatter must
    survive all of them.
    """
    rng = random.Random(seed)

    def swap(match: re.Match) -> str:
        head, value = match.group(1), match.group(2)
        value = value.replace("&lt;", "<").replace("&gt;", ">")
        if rng.random() < 0.5:
            value = value.replace("<", "&lt;").replace(">", "&gt;")
        quote = rng.choice(['"', "'"])
        return f"{head}{quote}{value}{quote}"

    # Protect raw literal output before mutating *layout*. A whitespace-only
    # print, or a print containing attribute-like text, is not layout.
    protected: list[str] = []
    assert "\x00" not in source

    def protect(match: re.Match) -> str:
        protected.append(match.group(2))
        return f"{match.group(1)}\x00{len(protected)-1}\x00{match.group(3)}"

    source = re.sub(r'(<print\s*>)(.*?)(</print\s*>)', protect, source,
                    flags=re.DOTALL | re.IGNORECASE)
    source = re.sub(r'(=\s*)["\']([^"\']*)["\']', swap, source)
    source = re.sub(r'>\s*<', lambda _: ">" + rng.choice(
        ["\n", "\n  ", "  ", "\r\n", "\n\t"]) + "<", source)
    source = re.sub(r'\n\s+(?=<)', lambda _: rng.choice(["", " ", "\n   "]), source)
    return re.sub(r"\x00(\d+)\x00", lambda m: protected[int(m.group(1))], source)


class LayoutTests(unittest.TestCase):
    def test_shipped_examples_are_already_canonical(self):
        """The repository's own sources are formatted by its own tool.

        Pass the file path so module imports resolve, and allow fragments:
        an earlier version skipped any file the bare `parse` rejected, which
        silently dropped every `<import>` example and every library module.
        """
        checked = 0
        for path in EXAMPLES + STARTERS:
            source = Path(path).read_text(encoding="utf-8")
            with self.subTest(example=Path(path).name):
                result = fmt.format_source(source, path=str(path),
                                           require_program=False)
                self.assertFalse(result.changed, path)
                self.assertEqual(result.text, source)
                checked += 1
        self.assertGreaterEqual(checked, 80)

    def test_every_example_reparses_to_the_same_tree_ir_and_c(self):
        checked = 0
        for path in EXAMPLES + STARTERS:
            source = Path(path).read_text(encoding="utf-8")
            try:
                before = parse(source, target="linux")
            except CompileError:
                continue
            if not accepted_targets(source):
                continue  # a library application only compiles after bundling
            with self.subTest(example=Path(path).name):
                result = fmt.format_source(source)
                after = parse(result.text, target="linux")
                self.assertEqual(fmt.ast_fingerprint(before), fmt.ast_fingerprint(after))
                self.assertEqual(result.ast_sha256, fmt.ast_fingerprint(after))
                self.assertEqual(result.targets, accepted_targets(source))
                for target, emitted in generated_c(source).items():
                    self.assertEqual(
                        hashlib.sha256(emitted.encode()).hexdigest(),
                        result.generated_c_sha256[target], target)
                    self.assertEqual(ir_fingerprint(source, target),
                                     ir_fingerprint(result.text, target), target)
                checked += 1
        self.assertGreaterEqual(checked, 25)

    def test_messy_source_becomes_one_element_per_line_and_is_idempotent(self):
        result = fmt.format_source(MESSY)
        lines = result.text.splitlines()
        self.assertEqual(lines[0], '<!-- one line root, tabs, entities and a nested one-liner -->')
        self.assertEqual(lines[1], '<kernel arch="x86_64">')
        self.assertIn("    <let name=\"a\" value=\"1\"/>", lines)
        self.assertIn("      <print value=\"a\"/>", lines)
        self.assertIn("        <print>no</print>", lines)
        self.assertEqual(lines[-1], "</kernel>")
        self.assertTrue(result.text.endswith("\n"))
        self.assertFalse(result.text.endswith("\n\n"))
        self.assertTrue(result.changed)
        self.assertEqual(fmt.canonical_layout(result.text), result.text)

    def test_printed_bytes_are_never_rewrapped_or_normalised(self):
        source = ('<kernel arch="x86_64"><onboot>'
                  '<print>  a & b < c > d  </print>'
                  '<print>line one\nline two</print>'
                  '<halt/></onboot></kernel>')
        text = fmt.format_source(source).text
        self.assertIn("<print>  a &amp; b &lt; c > d  </print>", text)
        self.assertIn("<print>line one\nline two</print>", text)
        reparsed = parse(text).statements
        original = parse(source).statements
        self.assertEqual(["".join(n.text) for n in original],
                         ["".join(n.text) for n in reparsed])
        self.assertEqual("".join(reparsed[0].text), "  a & b < c > d  ")

    def test_attribute_order_values_and_entities_are_preserved(self):
        source = ('<kernel arch="x86_64"><onboot>'
                  '<let value="1" name="a"/>'
                  '<let name="b" value="a" type="u64"/>'
                  '<if test="b &gt; 0"><print value="b"/></if>'
                  '<array name="items" values="3, 7, 2"/>'
                  '<print value="a"/><halt/></onboot></kernel>')
        text = fmt.format_source(source).text
        self.assertIn('<let value="1" name="a"/>', text)
        self.assertIn('<let name="b" value="a" type="u64"/>', text)
        self.assertIn('<if test="b &gt; 0">', text)
        # Attribute whitespace inside a quoted value is source, not layout.
        self.assertIn('<array name="items" values="3, 7, 2"/>', text)
        self.assertEqual(parse(text).statements[0].attrs["name"], "a")

    def test_source_spelling_of_entrypoints_and_aliases_is_preserved(self):
        program = ('<program><main><let name="n" value="0"/>'
                   '<for name="i" from="0" to="2"><set name="n" value="n + i"/></for>'
                   '<print value="n"/><halt/></main></program>')
        text = fmt.format_source(program).text
        for spelling in ("<program>", "<main>", "<for ", "</main>", "</program>"):
            self.assertIn(spelling, text)
        kernel = fmt.format_source(MESSY).text
        self.assertIn("<kernel arch=\"x86_64\">", kernel)
        self.assertIn("<onboot>", kernel)

    def test_comments_and_empty_elements_keep_their_meaning(self):
        source = ('<kernel arch="x86_64"><onboot><!-- keep me -->'
                  '<if test="1 == 1"><print>yes</print><else></else></if>'
                  '<halt/></onboot></kernel>')
        text = fmt.format_source(source).text
        self.assertIn("<!-- keep me -->", text)
        self.assertIn("<else/>", text)
        self.assertEqual(fmt.ast_fingerprint(parse(source)),
                         fmt.ast_fingerprint(parse(text)))

    def test_randomised_layout_preserves_literal_print_payloads(self):
        source = ('<program><main><print>\n</print><print>  </print>'
                  '<print>line one\n  line two</print>'
                  '<print>name="a" &lt; &gt;</print></main></program>')
        expected = generated_c(source)
        self.assertTrue(expected)
        for seed in range(8):
            with self.subTest(seed=seed):
                variant = relayout(source, seed)
                self.assertEqual(generated_c(variant), expected)
                self.assertEqual(generated_c(fmt.format_source(variant).text), expected)

    def test_randomised_layout_never_changes_meaning(self):
        checked = 0
        for path in EXAMPLES + STARTERS:
            original = Path(path).read_text(encoding="utf-8")
            expected = generated_c(original)
            if not expected:
                continue
            for seed in range(4):
                variant = relayout(original, seed)
                self.assertNotEqual(variant, original)
                with self.subTest(example=Path(path).name, seed=seed):
                    before = parse(variant, target="linux")
                    result = fmt.format_source(variant)
                    self.assertEqual(fmt.ast_fingerprint(before),
                                     fmt.ast_fingerprint(parse(result.text, target="linux")))
                    self.assertEqual(generated_c(result.text), expected)
                    self.assertEqual(fmt.canonical_layout(result.text), result.text)
                checked += 1
        self.assertGreaterEqual(checked, 100)

    def test_library_application_needs_the_fragment_flag(self):
        source = (ROOT / "examples/libraries-app.html").read_text(encoding="utf-8")
        with self.assertRaises(fmt.IncompleteProgram):
            fmt.format_source(source)
        result = fmt.format_source(source, require_program=False)
        self.assertEqual(result.targets, ())
        self.assertEqual(parse(source).statements[-1].tag, "halt")
        self.assertFalse(result.changed)

    def test_requested_target_must_compile(self):
        source = ('<program><main><print value="1"/>'
                  '<halt code="3"/></main></program>')
        self.assertNotIn("kernel", accepted_targets(source))
        with self.assertRaises(CompileError):
            fmt.format_source(source, target="kernel")
        self.assertEqual(fmt.format_source(source, target="user").targets,
                         ("linux", "user"))
        with self.assertRaises(CompileError):
            fmt.format_source('<program><main><print stream="stderr">x</print>'
                              '<halt/></main></program>', target="user")

    def test_write_atomic_replaces_regular_files_only(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "app.html"
            path.write_text("OLD", encoding="utf-8")
            path.chmod(0o640)
            digest = hashlib.sha256(b"OLD").hexdigest()
            fmt.write_atomic(path, "NEW\n", expected_sha256=digest)
            self.assertEqual(path.read_text(encoding="utf-8"), "NEW\n")
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            self.assertEqual([entry.name for entry in Path(temp).iterdir()],
                             ["app.html"])

            path.write_text("EDITED", encoding="utf-8")
            with self.assertRaises(fmt.UsageError) as raised:
                fmt.write_atomic(path, "NEW\n", expected_sha256=digest)
            self.assertEqual(raised.exception.code, fmt.WRITE_ERROR)
            self.assertEqual(path.read_text(encoding="utf-8"), "EDITED")

            target = Path(temp) / "target.html"
            target.write_text("TARGET", encoding="utf-8")
            link = Path(temp) / "link.html"
            link.symlink_to(target)
            with self.assertRaises(fmt.UsageError):
                fmt.write_atomic(link, "NEW\n",
                                 expected_sha256=hashlib.sha256(b"TARGET").hexdigest())
            self.assertTrue(link.is_symlink())
            self.assertEqual(target.read_text(encoding="utf-8"), "TARGET")

            directory = Path(temp) / "dir"
            directory.mkdir()
            with self.assertRaises(fmt.UsageError):
                fmt.write_atomic(directory, "NEW\n", expected_sha256=digest)
            self.assertTrue(directory.is_dir())


class CliTests(unittest.TestCase):
    def write(self, temp: str, name: str, text: str) -> Path:
        path = Path(temp) / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_preview_prints_canonical_source_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.write(temp, "app.html", MESSY)
            before = path.read_bytes()
            result = cli("fmt", path)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, fmt.canonical_layout(MESSY))
            self.assertIn('<print>no</print>', result.stdout)
            self.assertEqual(path.read_bytes(), before)

    def test_check_reports_a_diff_and_exits_non_zero(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.write(temp, "app.html", MESSY)
            before = path.read_bytes()
            result = cli("fmt", "--check", path)
            self.assertEqual(result.returncode, 1)
            self.assertIn("--- a/", result.stdout)
            self.assertIn(str(path).lstrip("/"), result.stdout)
            self.assertIn("+  <onboot>", result.stdout)
            self.assertIn("1 of 1 files need formatting", result.stdout)
            self.assertEqual(path.read_bytes(), before)

    def test_check_accepts_a_canonical_file(self):
        result = cli("fmt", "--check", ROOT / "examples/human-agent-hello.html")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already formatted", result.stdout)

    def test_duplicate_file_arguments_are_refused_before_anything_is_written(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.write(temp, "app.html", MESSY)
            before = path.read_bytes()
            result = cli("fmt", "--write", path, path)
            self.assertEqual(result.returncode, 1)
            self.assertIn(fmt.FMT_ERROR, result.stderr)
            self.assertIn("duplicate file argument", result.stderr)
            self.assertIn("same file", result.stderr)
            self.assertEqual(path.read_bytes(), before)
            document = json.loads(cli("fmt", "--write", "--json", path, path).stdout)
            self.assertFalse(document["ok"])
            self.assertEqual(document["diagnostics"][0]["code"], fmt.FMT_ERROR)
            self.assertEqual(document["diagnostics"][0]["severity"], "error")
            self.assertEqual(path.read_bytes(), before)

    def test_another_spelling_or_link_of_one_file_is_also_a_duplicate(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.write(temp, "app.html", MESSY)
            before = path.read_bytes()
            spelled = str(Path(temp) / "." / "app.html")
            result = cli("fmt", "--write", path, spelled)
            self.assertEqual(result.returncode, 1)
            self.assertIn("same file", result.stderr)
            self.assertEqual(path.read_bytes(), before)
            link = Path(temp) / "link.html"
            link.symlink_to(path)
            linked = cli("fmt", "--write", path, link)
            self.assertEqual(linked.returncode, 1)
            self.assertIn("same file", linked.stderr)
            self.assertEqual(path.read_bytes(), before)
            self.assertTrue(link.is_symlink())
            hard = Path(temp) / "hard.html"
            os.link(path, hard)
            hardlinked = cli("fmt", "--write", path, hard)
            self.assertEqual(hardlinked.returncode, 1)
            self.assertIn("same file", hardlinked.stderr)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(hard.read_bytes(), before)

    def test_distinct_files_still_format_together(self):
        with tempfile.TemporaryDirectory() as temp:
            one = self.write(temp, "one.html", MESSY)
            other_source = MESSY.replace("items", "other")
            two = self.write(temp, "two.html", other_source)
            result = cli("fmt", "--write", one, two)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(one.read_text(encoding="utf-8"),
                             fmt.canonical_layout(MESSY))
            self.assertEqual(two.read_text(encoding="utf-8"),
                             fmt.canonical_layout(other_source))

    def test_a_utf8_bom_is_refused_with_a_bom_hint_and_never_rewritten(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bom.html"
            raw = b"\xef\xbb\xbf" + MESSY.encode("utf-8")
            path.write_bytes(raw)
            result = cli("fmt", "--write", path)
            self.assertEqual(result.returncode, 1)
            self.assertIn("UTF-8 BOM", result.stderr)
            self.assertNotIn("HK105_TEXT", result.stderr)
            self.assertEqual(path.read_bytes(), raw)
            entry = json.loads(cli("fmt", "--json", path).stdout)["files"][0]
            self.assertEqual(entry["diagnostics"][0]["code"], "HK002_UTF8")
            self.assertIn("UTF-8 BOM", entry["diagnostics"][0]["hint"])

    def test_write_formats_in_place_and_later_check_passes(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.write(temp, "app.html", MESSY)
            path.chmod(0o600)
            result = cli("fmt", "--write", path)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("formatted", result.stdout)
            self.assertEqual(path.read_text(encoding="utf-8"), fmt.canonical_layout(MESSY))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            again = cli("fmt", "--check", path)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertEqual(cli("fmt", "--write", path).stdout.count("unchanged"), 1)

    def test_write_and_check_together_are_rejected(self):
        result = cli("fmt", "--check", "--write", ROOT / "examples/kernel.html")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not allowed with", result.stderr)

    def test_json_reports_files_hashes_and_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            messy = self.write(temp, "app.html", MESSY)
            clean = ROOT / "examples/human-agent-hello.html"
            result = cli("fmt", "--json", "--check", messy, clean)
            self.assertEqual(result.returncode, 1)
            document = json.loads(result.stdout)
            self.assertEqual(document["schema_version"], 1)
            self.assertEqual(document["command"], "fmt")
            self.assertEqual(document["mode"], "check")
            self.assertFalse(document["ok"])
            self.assertEqual(document["summary"],
                             {"files": 2, "changed": 1, "unchanged": 1, "failed": 0})
            changed, unchanged = document["files"]
            self.assertTrue(changed["changed"])
            self.assertEqual(changed["targets"], ["kernel", "linux"])
            self.assertEqual(changed["file"], str(messy))
            self.assertEqual(changed["source_bytes"], len(MESSY.encode()))
            self.assertEqual(changed["formatted_sha256"],
                             hashlib.sha256(fmt.canonical_layout(MESSY).encode()).hexdigest())
            self.assertEqual(list(changed["generated_c_sha256_by_target"]),
                             ["kernel", "linux"])
            self.assertTrue(changed["semantics_verified"])
            self.assertTrue(changed["idempotent"])
            self.assertTrue(changed["generated_c_verified"])
            self.assertFalse(changed["written"])
            self.assertNotIn("formatted", changed)
            self.assertFalse(unchanged["changed"])

    def test_json_preview_carries_the_formatted_text(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.write(temp, "app.html", MESSY)
            document = json.loads(cli("fmt", "--json", path).stdout)
            self.assertTrue(document["ok"])
            self.assertEqual(document["mode"], "preview")
            self.assertEqual(document["files"][0]["formatted"], fmt.canonical_layout(MESSY))

    def test_failure_document_is_the_check_json_schema(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self.write(temp, "bad.html",
                              '<kernel arch="x86_64"><onboot><prnit>x</prnit>'
                              '</onboot></kernel>')
            mine = json.loads(cli("fmt", "--json", path).stdout)
            self.assertEqual(mine["summary"]["failed"], 1)
            entry = mine["files"][0]
            checked = json.loads(cli("check", path, "--json").stdout)
            self.assertEqual(set(entry), set(checked))
            self.assertEqual(entry["diagnostics"], checked["diagnostics"])
            self.assertEqual(entry["diagnostics"][0]["code"], "HK101_TAG")
            # Preview of invalid source prints nothing at all.
            human = cli("fmt", path)
            self.assertEqual(human.returncode, 1)
            self.assertEqual(human.stdout, "")
            self.assertIn("error HK101_TAG", human.stderr)

    def test_doctype_and_invalid_utf8_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            doctype = self.write(temp, "d.html",
                                 '<!DOCTYPE html>\n<kernel arch="x86_64"><onboot>'
                                 '<print>1</print></onboot></kernel>')
            entry = json.loads(cli("fmt", "--json", doctype).stdout)["files"][0]
            self.assertEqual(entry["diagnostics"][0]["code"], "HK106_DOCUMENT")
            raw = Path(temp) / "raw.html"
            raw.write_bytes(b"\xff\xfe<kernel>")
            bad = json.loads(cli("fmt", "--json", raw).stdout)["files"][0]
            self.assertEqual(bad["diagnostics"][0]["code"], "HK002_UTF8")
            self.assertIsNone(bad["source_sha256"])
            self.assertEqual(raw.read_bytes(), b"\xff\xfe<kernel>")

    def test_missing_file_and_symlink_are_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            link = Path(temp) / "link.html"
            link.symlink_to(ROOT / "examples/kernel.html")
            result = cli("fmt", "--write", link)
            self.assertEqual(result.returncode, 1)
            self.assertIn("symlink", result.stderr)
            self.assertTrue(link.is_symlink())
            missing = cli("fmt", "--json", Path(temp) / "absent.html")
            self.assertEqual(missing.returncode, 1)
            self.assertEqual(json.loads(missing.stdout)["files"][0]["diagnostics"][0]["code"],
                             "HK003_FILE")

    def test_one_bad_file_stops_every_write(self):
        with tempfile.TemporaryDirectory() as temp:
            good = self.write(temp, "good.html", MESSY)
            bad = self.write(temp, "bad.html",
                             '<kernel arch="x86_64"><onboot><print value="1"/></onboot>')
            before = good.read_bytes()
            result = cli("fmt", "--write", "--json", good, bad)
            self.assertEqual(result.returncode, 1)
            document = json.loads(result.stdout)
            self.assertFalse(document["ok"])
            self.assertEqual(document["summary"]["failed"], 1)
            self.assertEqual(document["summary"]["changed"], 1)
            self.assertEqual(good.read_bytes(), before)
            self.assertFalse(any(entry.get("written") for entry in document["files"]))

    def test_preview_of_several_files_and_stdin_rules(self):
        many = cli("fmt", ROOT / "examples/kernel.html", ROOT / "examples/math-kernel.html")
        self.assertEqual(many.returncode, 1)
        self.assertIn(fmt.FMT_ERROR, many.stderr)
        self.assertIn("one formatted source", many.stderr)
        piped = cli("fmt", "-", stdin=MESSY)
        self.assertEqual(piped.returncode, 0, piped.stderr)
        self.assertEqual(piped.stdout, fmt.canonical_layout(MESSY))
        several = cli("fmt", "--json", ROOT / "examples/kernel.html",
                      ROOT / "examples/math-kernel.html")
        self.assertEqual(several.returncode, 0, several.stderr)
        previews = json.loads(several.stdout)["files"]
        self.assertEqual([entry["formatted"][:8] for entry in previews],
                         ["<kernel ", "<kernel "])
        refused = cli("fmt", "--check", "-", stdin=MESSY)
        self.assertEqual(refused.returncode, 1)
        self.assertIn(fmt.FMT_ERROR, refused.stderr)

    def test_compile_failure_keeps_the_compilers_own_hint(self):
        # `fmt` is not a second diagnostic layer: a source that parses but does
        # not compile must report the same code, message, position and hint as
        # `check`. Only the library-application shape (`undefined function`)
        # gets the bundle/--fragment advice; every real mistake keeps the real
        # beginner-friendly repair (#446) that `check` gives.
        cases = {
            "invalid expression": (
                '<program><main><print value="Hello, world!"/>'
                '<halt/></main></program>', "HK201_EXPR",
                "To print text, write <print>Hello, world!</print>"),
            "undefined variable": (
                '<program><main><let name="count" value="3"/>'
                '<print value="cuont"/><halt/></main></program>',
                "HK100_COMPILE", "Did you mean 'count'?"),
            "boolean in number": (
                '<program><main><let name="x" value="1"/>'
                '<let name="big" value="x &gt; 3"/>'
                '<print value="big"/><halt/></main></program>',
                "HK202_TYPE", "A comparison is a condition"),
        }
        for label, (source, code, hint_part) in cases.items():
            with self.subTest(case=label):
                checked = cli("check", "--json", "-", stdin=source)
                self.assertEqual(checked.returncode, 1)
                expected = json.loads(checked.stdout)["diagnostics"][0]
                formatted = cli("fmt", "--json", "-", stdin=source)
                self.assertEqual(formatted.returncode, 1)
                entry = json.loads(formatted.stdout)["files"][0]
                diagnostic = entry["diagnostics"][0]
                for field in ("code", "message", "line", "column", "hint"):
                    self.assertEqual(diagnostic[field], expected[field], field)
                self.assertEqual(diagnostic, expected)
                self.assertEqual(diagnostic["code"], code)
                self.assertNotIn("htmlk bundle", diagnostic["hint"] or "")
                self.assertIn(hint_part, diagnostic["hint"])
                human = cli("fmt", "-", stdin=source)
                self.assertEqual(human.returncode, 1)
                self.assertIn(code, human.stderr)
                self.assertNotIn("htmlk bundle", human.stderr)

    def test_fragment_and_target_flags(self):
        app = ROOT / "examples/libraries-app.html"
        strict = cli("fmt", "--json", app)
        self.assertEqual(strict.returncode, 1)
        entry = json.loads(strict.stdout)["files"][0]
        self.assertIn("htmlk bundle", entry["diagnostics"][0]["hint"])
        loose = cli("fmt", "--json", "--fragment", app)
        self.assertEqual(loose.returncode, 0, loose.stderr)
        fragment = json.loads(loose.stdout)["files"][0]
        self.assertTrue(fragment["fragment"])
        self.assertFalse(fragment["generated_c_verified"])
        self.assertEqual(fragment["targets"], [])
        conflict = cli("fmt", "--fragment", "--target", "linux", app)
        self.assertEqual(conflict.returncode, 1)
        self.assertIn(fmt.FMT_ERROR, conflict.stderr)

    def test_target_flag_requires_a_compiling_target(self):
        with tempfile.TemporaryDirectory() as temp:
            source = '<program><main><print value="1"/><halt/></main></program>'
            path = self.write(temp, "app.html", source)
            result = cli("fmt", "--target", "kernel", path)
            self.assertEqual(result.returncode, 1)
            self.assertIn("<program><main> is for Linux or Ring3 user apps", result.stderr)
            self.assertEqual(path.read_text(encoding="utf-8"), source)
            ok = cli("fmt", "--json", "--target", "user", path)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(json.loads(ok.stdout)["files"][0]["targets"],
                             ["linux", "user"])

    def test_standalone_script_matches_the_htmlk_subcommand(self):
        result = subprocess.run([sys.executable, str(STANDALONE), "--check",
                                 str(ROOT / "examples/human-agent-hello.html")],
                                cwd=ROOT, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        help_text = cli("fmt", "--help").stdout
        for option in ("--check", "--write", "--json", "--fragment", "--target"):
            self.assertIn(option, help_text)


if __name__ == "__main__":
    unittest.main()
