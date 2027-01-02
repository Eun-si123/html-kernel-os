"""First-run starter templates are compiler-verified, byte-exact and honest.

`htmlk new` must give a beginner or coding agent a file that already compiles
and prints the values the catalog declares. These tests check the shipped
templates against the one canonical compiler, not a copied grammar.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from compiler.diagnostics import brief, check
from scripts import htmlk_starters as starters

ROOT = Path(__file__).resolve().parents[1]
CMD = ROOT / "scripts/htmlk.py"
GCC = shutil.which("gcc")


def cli(*args: str | Path, cwd: Path | None = None):
    return subprocess.run([sys.executable, str(CMD), *map(str, args)],
                          cwd=cwd or ROOT, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=60)


class StarterCatalogTests(unittest.TestCase):
    def test_every_template_compiles_for_every_declared_target(self):
        for starter in starters.STARTERS:
            with self.subTest(template=starter.id):
                _, source = starters.read(starter)
                for target in starter.targets:
                    report = check(source, target=target, file=str(starter.path))
                    self.assertTrue(report["ok"], (target, report["diagnostics"]))
                    self.assertEqual(len(report["generated_c_sha256"]), 64)
                starters.verify(starter)

    def test_helper_starter_shows_a_function_with_an_argument_and_return(self):
        starter = starters.find("helper")
        self.assertEqual(starter.targets, ("linux", "user"))
        self.assertEqual(starter.expected, ("6",))
        _, source = starters.read(starter)
        self.assertIn('<function name="double" params="x:u64" returns="u64">', source)
        self.assertIn('<return value="x * 2"/>', source)
        self.assertIn('<print value="double(3)"/>', source)

    def test_stdlib_starter_shows_a_stdlib_module_import(self):
        starter = starters.find("stdlib")
        self.assertEqual(starter.targets, ("linux", "user"))
        self.assertEqual(starter.expected, ("12",))
        _, source = starters.read(starter)
        self.assertIn('<import path="@stdlib/math.html"/>', source)
        self.assertIn('<print value="gcd_u64(84, 36)"/>', source)
        for target in starter.targets:
            report = check(source, target=target, file=str(starter.path))
            self.assertTrue(report["ok"], (target, report["diagnostics"]))
            self.assertEqual([module["file"] for module in report["modules"]],
                             ["@stdlib/math.html"])

    def test_brief_lists_the_helper_function_pattern(self):
        patterns = brief()["patterns"]
        helper = [p for p in patterns if p["name"] == "function-helper"]
        self.assertEqual(len(helper), 1)
        self.assertEqual(helper[0]["expected_stdout"], "6\n")
        self.assertIn("<function", helper[0]["source"])
        report = check(helper[0]["source"], target="linux", file="brief.html")
        self.assertTrue(report["ok"], report["diagnostics"])

    def test_catalog_is_deterministic_and_matches_shipped_files(self):
        first = starters.catalog()
        self.assertEqual(first, starters.catalog())
        self.assertEqual(first["schema_version"], 1)
        self.assertEqual(first["default"], starters.DEFAULT_TEMPLATE)
        self.assertEqual([e["id"] for e in first["templates"]],
                         [s.id for s in starters.STARTERS])
        for entry, starter in zip(first["templates"], starters.STARTERS):
            with self.subTest(template=starter.id):
                raw = (ROOT / entry["path"]).read_bytes()
                self.assertEqual(entry["source_bytes"], len(raw))
                self.assertEqual(entry["source_sha256"],
                                 hashlib.sha256(raw).hexdigest())
                self.assertEqual(entry["expected_values"], list(starter.expected))
                self.assertGreaterEqual(len(entry["summary"]), 20)

    def test_declarations_stay_inside_the_real_grammar_and_limits(self):
        seen = set()
        for starter in starters.STARTERS:
            with self.subTest(template=starter.id):
                self.assertNotIn(starter.id, seen)
                seen.add(starter.id)
                self.assertTrue(starter.targets)
                self.assertTrue(set(starter.targets) <= set(starters.TARGETS))
                raw, source = starters.read(starter)
                self.assertLessEqual(len(raw), 2048)
                self.assertEqual(len(raw), len(source.encode("utf-8")))
                self.assertTrue(1 <= len(starter.expected) <= 8,
                                "Ring3 allows at most eight report events")
                for value in starter.expected:
                    self.assertRegex(value, r"^-?[0-9]+$")

    def test_total_starter_comment_states_the_no_main_short_form_rule(self):
        _, source = starters.read(starters.find("total"))
        comment = source.splitlines()[0]
        self.assertTrue(comment.startswith("<!--") and comment.endswith("-->"),
                        comment)
        self.assertIn("no <main>", comment)
        self.assertIn("do not mix this short form with <main> or <function>",
                      comment)
        # The rule the comment states is the compiler's own: adding <main> or a
        # <function> to these direct statements is refused.
        mixed_main = source.replace(
            "</program>", '<main><print value="0"/></main></program>')
        mixed_function = source.replace(
            "</program>", '<function name="f" params="" returns="u64">'
                          '<return value="1"/></function></program>')
        for label, mixed in (("main", mixed_main), ("function", mixed_function)):
            with self.subTest(mixed_with=label):
                report = check(mixed, target="linux", file="total-mixed.html")
                self.assertFalse(report["ok"])
                self.assertEqual(
                    report["diagnostics"][0]["message"],
                    "implicit program statements cannot mix with <main> or <function>")

    def test_shipped_template_tampering_is_reported_not_repaired(self):
        broken = starters.STARTERS[0]
        with self.assertRaises(starters.UsageError) as raised:
            starters.verify(broken, broken.path.read_text().replace(
                "<print value=\"answer\"/>", "<prnit value=\"answer\"/>"))
        self.assertEqual(raised.exception.code, starters.TEMPLATE_ERROR)
        self.assertIn("never relax compiler validation",
                      raised.exception.hint)


class StarterCliTests(unittest.TestCase):
    def test_starters_json_is_agent_readable_and_writes_nothing(self):
        before = sorted(p.name for p in starters.STARTER_DIR.iterdir())
        result = cli("starters", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertEqual(document, starters.catalog())
        self.assertEqual(sorted(p.name for p in starters.STARTER_DIR.iterdir()),
                         before)
        code = {entry["id"]: entry for entry in document["templates"]}
        self.assertEqual(code["hello"]["targets"], ["linux", "user"])
        self.assertEqual(code["hello"]["expected_values"], ["42"])

    def test_starters_text_lists_every_template_and_its_values(self):
        result = cli("starters")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = result.stdout.decode()
        for starter in starters.STARTERS:
            self.assertIn(starter.id, text)
            self.assertIn(" ".join(starter.expected), text)
        self.assertIn("htmlk.py new", text)
        self.assertIn("not a QEMU boot", text)

    def test_new_writes_the_checked_template_bytes_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "hello.html"
            result = cli("new", "hello", "--out", out, "--json", cwd=Path(temp))
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            shipped = ROOT / "examples/starters/hello.html"
            self.assertEqual(out.read_bytes(), shipped.read_bytes())
            self.assertEqual(data["sha256"],
                             hashlib.sha256(shipped.read_bytes()).hexdigest())
            self.assertEqual(data["bytes"], shipped.stat().st_size)
            self.assertEqual(data["template"], "hello")
            self.assertEqual(data["targets"], ["linux", "user"])
            self.assertEqual(data["expected_values"], ["42"])
            self.assertIn("check", data["next_commands"])
            for name in ("check", "run", "build"):
                tokens = shlex.split(data["next_commands"][name])
                self.assertEqual(tokens[:2], ["python3", str(CMD)])
                self.assertIn(str(out), tokens)
            for target in ("linux", "user"):
                checked = cli("check", out, "--target", target, "--json")
                self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_new_writes_the_stdlib_starter_and_it_runs_natively(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "stdlib.html"
            result = cli("new", "stdlib", "--out", out, "--json", cwd=Path(temp))
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            shipped = ROOT / "examples/starters/stdlib.html"
            self.assertEqual(out.read_bytes(), shipped.read_bytes())
            self.assertEqual(data["sha256"],
                             hashlib.sha256(shipped.read_bytes()).hexdigest())
            self.assertEqual(data["template"], "stdlib")
            self.assertEqual(data["targets"], ["linux", "user"])
            self.assertEqual(data["expected_values"], ["12"])
            ran = cli("run", out, "--native", "--json")
            self.assertEqual(ran.returncode, 0, ran.stderr)
            self.assertEqual(json.loads(ran.stdout)["stdout"], "12\n")

    def test_next_commands_work_from_another_working_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            out = work / "hello.html"
            result = cli("new", "hello", "--out", out, "--json", cwd=work)
            self.assertEqual(result.returncode, 0, result.stderr)
            commands = json.loads(result.stdout)["next_commands"]
            for name in ("check", "run", "build"):
                tokens = shlex.split(commands[name])
                self.assertTrue(Path(tokens[1]).is_absolute())
                self.assertEqual(Path(tokens[1]), CMD)
                self.assertIn(str(out), tokens)
            checked = subprocess.run(
                [sys.executable, *shlex.split(commands["check"])[1:]],
                cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, timeout=60)
            self.assertEqual(checked.returncode, 0, checked.stderr)

    @unittest.skipUnless(GCC, "needs a host gcc for the emitted run/build commands")
    def test_emitted_run_and_build_commands_work_outside_the_repository(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            out = work / "hello.html"
            result = cli("new", "hello", "--out", out, "--json", cwd=work)
            self.assertEqual(result.returncode, 0, result.stderr)
            commands = json.loads(result.stdout)["next_commands"]
            ran = subprocess.run(
                [sys.executable, *shlex.split(commands["run"])[1:]],
                cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, timeout=60)
            self.assertEqual(ran.returncode, 0, ran.stderr)
            self.assertEqual(ran.stdout, b"42\n")
            built = subprocess.run(
                [sys.executable, *shlex.split(commands["build"])[1:]],
                cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, timeout=60)
            self.assertEqual(built.returncode, 0, built.stderr)
            self.assertTrue((work / "app.hke").read_bytes().startswith(b"HKEX"))

    def test_new_defaults_to_the_hello_template(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "first.html"
            result = cli("new", "--out", out)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(out.read_bytes(),
                             (ROOT / "examples/starters/hello.html").read_bytes())
            self.assertIn("next_commands", json.loads(
                cli("new", "count", "--out", Path(temp) / "second.html",
                    "--json").stdout))

    def test_new_never_replaces_an_existing_file_or_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "mine.html"
            out.write_bytes(b"KEEP_MY_EDIT")
            result = cli("new", "--out", out, "--json")
            self.assertEqual(result.returncode, 1)
            self.assertEqual(out.read_bytes(), b"KEEP_MY_EDIT")
            self.assertEqual(json.loads(result.stdout)["diagnostics"][0]["code"],
                             starters.DESTINATION_ERROR)
            target = Path(temp) / "victim.html"
            target.write_bytes(b"VICTIM")
            link = Path(temp) / "link.html"
            link.symlink_to(target)
            linked = cli("new", "--out", link)
            self.assertEqual(linked.returncode, 1)
            self.assertTrue(link.is_symlink())
            self.assertEqual(target.read_bytes(), b"VICTIM")
            self.assertIn(b"never replaced", linked.stderr)

    def test_new_unknown_template_lists_the_real_choices(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "x.html"
            result = cli("new", "prnit", "--out", out, "--json")
            self.assertEqual(result.returncode, 1)
            self.assertFalse(out.exists())
            data = json.loads(result.stdout)
            self.assertFalse(data["ok"])
            self.assertIsNone(data["source_sha256"])
            diagnostic, = data["diagnostics"]
            self.assertEqual(diagnostic["code"], starters.TEMPLATE_ERROR)
            for starter in starters.STARTERS:
                self.assertIn(starter.id, diagnostic["hint"])

    def test_new_never_creates_missing_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "absent" / "app.html"
            result = cli("new", "--out", out, "--json")
            self.assertEqual(result.returncode, 1)
            self.assertFalse(out.parent.exists())
            self.assertEqual(json.loads(result.stdout)["diagnostics"][0]["code"],
                             starters.DESTINATION_ERROR)

    @unittest.skipUnless(GCC, "needs a host gcc for the native Linux run")
    def test_created_files_run_natively_with_the_declared_values(self):
        with tempfile.TemporaryDirectory() as temp:
            for starter in starters.STARTERS:
                with self.subTest(template=starter.id):
                    out = Path(temp) / f"{starter.id}.html"
                    self.assertEqual(cli("new", starter.id, "--out", out).returncode, 0)
                    executed = cli("run", out, "--json")
                    self.assertEqual(executed.returncode, 0, executed.stderr)
                    data = json.loads(executed.stdout)
                    expected = "".join(value + "\n" for value in starter.expected)
                    self.assertEqual(data["stdout"], expected)

    @unittest.skipUnless(GCC, "needs a host gcc to build the Ring3 HKEX")
    def test_created_app_template_builds_a_ring3_image(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "hello.html"
            image = Path(temp) / "hello.hke"
            self.assertEqual(cli("new", "hello", "--out", out).returncode, 0)
            built = cli("build", out, "--target", "user", "--out", image, "--json")
            self.assertEqual(built.returncode, 0, built.stderr)
            self.assertEqual(image.read_bytes()[:4], b"HKEX")
            self.assertEqual(json.loads(built.stdout)["target"], "user")


if __name__ == "__main__":
    unittest.main()
