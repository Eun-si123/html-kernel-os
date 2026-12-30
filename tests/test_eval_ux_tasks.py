"""Tests for scripts/eval_ux_tasks.py — Issue #104 M2-UX4 task verifier.

The verifier is deterministic oracle plumbing for the usability evaluation
protocol (docs/M2_USABILITY_EVAL_PROTOCOL.md). It does not claim that usability
evidence exists; these tests prove:

  * the embedded reference solutions satisfy the five fixed oracles in HTMLK
    and in the Python baseline (so the oracles are achievable);
  * passing, wrong-output, syntax-error and missing candidates are reported
    with the right status, counts and diagnostic JSON;
  * the CLI writes a JSON summary report and its exit code reflects the oracle;
  * hint helpfulness stays null unless an evaluator supplies ratings.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import eval_ux_tasks  # noqa: E402

SCRIPT = ROOT / "scripts" / "eval_ux_tasks.py"


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=120)


class ReferenceOracleTests(unittest.TestCase):
    def test_five_canonical_tasks_have_fixed_distinct_oracles(self):
        self.assertEqual(eval_ux_tasks.TASK_IDS,
                         ("print", "variables", "branching", "loops", "helpers"))
        self.assertEqual([task["expected_stdout"] for task in eval_ux_tasks.TASKS],
                         ["Hello, HTMLK!\n", "38\n", "big\n", "55\n", "81\n"])
        for task in eval_ux_tasks.TASKS:
            with self.subTest(task=task["id"]):
                self.assertTrue(task["prompt"])
                self.assertTrue(task["expected_stdout"].endswith("\n"))
                self.assertTrue(task["python"].strip())
                self.assertTrue(task["htmlk"].strip())
                # The prompt is a single string shared by both languages.
                self.assertNotIn("htmlk_prompt", task)
                self.assertNotIn("python_prompt", task)

    def test_protocol_doc_and_script_state_the_same_tasks_and_status(self):
        doc = (ROOT / "docs" / "M2_USABILITY_EVAL_PROTOCOL.md").read_text(encoding="utf-8")
        self.assertIn("**Status: NOT RUN.**", doc)
        for task in eval_ux_tasks.TASKS:
            with self.subTest(task=task["id"]):
                oracle_text = task["expected_stdout"][:-1] + "\\n"
                row = f"| `{task['id']}` | {task['prompt']} | `{oracle_text}` |"
                self.assertIn(row, doc)
        readme = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
        self.assertIn("[M2_USABILITY_EVAL_PROTOCOL.md](M2_USABILITY_EVAL_PROTOCOL.md)", readme)
        self.assertIn("Naming note: `M2-UX4`", readme)
        self.assertIn("is **NOT RUN**", readme)

    def test_reference_solutions_pass_both_oracles_for_htmlk_and_python(self):
        for language in ("htmlk", "python"):
            with self.subTest(language=language):
                report = eval_ux_tasks.evaluate(language, reference=True, timeout=30)
                self.assertEqual(report["schema_version"], 1)
                self.assertEqual(report["mode"], "reference")
                self.assertEqual(report["language"], language)
                summary = report["summary"]
                self.assertEqual(summary["tasks_total"], 5)
                self.assertEqual(summary["submitted"], 5)
                self.assertEqual(summary["missing"], 0)
                self.assertEqual(summary["first_attempt_check_passed"], 5)
                self.assertEqual(summary["runtime_oracle_passed"], 5)
                self.assertEqual(summary["runtime_oracle_pass_rate"], 1.0)
                self.assertEqual(summary["total_errors"], 0)
                self.assertEqual(summary["diagnostics_with_hint"], 0)
                self.assertEqual(summary["diagnostics_without_hint"], 0)
                self.assertEqual(summary["hint_helpfulness_rated"], 0)
                for row in report["tasks"]:
                    self.assertEqual(row["status"], "pass")
                    self.assertTrue(row["first_attempt_check_pass"])
                    self.assertTrue(row["runtime_oracle_pass"])
                    self.assertTrue(row["stdout_matches_oracle"])
                    self.assertEqual(row["run"]["exit_code"], 0)
                    self.assertEqual(row["run"]["stdout"], row["expected_stdout"])
                    self.assertIsNone(row["hint_helpfulness"])


class CandidateGradingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="htmlk-ux-eval-test-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.htmlk_dir = self.base / "htmlk"
        self.python_dir = self.base / "python"
        self.htmlk_dir.mkdir()
        self.python_dir.mkdir()
        # HTMLK fixtures: one pass, one wrong output, one hinted error,
        # one hint-less error; loops.html is deliberately absent.
        (self.htmlk_dir / "print.html").write_text(
            eval_ux_tasks.task_by_id("print")["htmlk"], encoding="utf-8")
        (self.htmlk_dir / "variables.html").write_text(
            "<program>\n"
            "  <let name=\"x\" value=\"7\"/>\n"
            "  <let name=\"y\" value=\"5\"/>\n"
            "  <let name=\"total\" value=\"x * y\"/>\n"
            "  <print value=\"total\"/>\n"
            "</program>\n", encoding="utf-8")
        (self.htmlk_dir / "branching.html").write_text(
            "<program>\n"
            "  <let name=\"n\" value=\"7\"/>\n"
            "  <if test=\"n >= \">\n"
            "    <print>big</print>\n"
            "    <else><print>small</print></else>\n"
            "  </if>\n"
            "</program>\n", encoding="utf-8")
        (self.htmlk_dir / "helpers.html").write_text(
            "<program>\n  <print value=\"1\"/>\n  <halt/>\n  <print value=\"2\"/>\n</program>\n",
            encoding="utf-8")
        # Python fixtures mirror the same outcomes; loops.py is absent.
        (self.python_dir / "print.py").write_text(
            eval_ux_tasks.task_by_id("print")["python"], encoding="utf-8")
        (self.python_dir / "variables.py").write_text(
            "x = 7\ny = 5\ntotal = x * y\nprint(total)\n", encoding="utf-8")
        (self.python_dir / "branching.py").write_text(
            "n = 7\nif n >= 5\n    print(\"big\")\nelse:\n    print(\"small\")\n",
            encoding="utf-8")
        (self.python_dir / "helpers.py").write_text(
            eval_ux_tasks.task_by_id("helpers")["python"], encoding="utf-8")

    def test_htmlk_candidates_report_status_counts_and_diagnostic_json(self):
        report = eval_ux_tasks.evaluate("htmlk", self.htmlk_dir, timeout=30)
        summary = report["summary"]
        self.assertEqual(summary["tasks_total"], 5)
        self.assertEqual(summary["submitted"], 4)
        self.assertEqual(summary["missing"], 1)
        self.assertEqual(summary["first_attempt_check_passed"], 2)
        self.assertEqual(summary["first_attempt_check_pass_rate"], 0.4)
        self.assertEqual(summary["runtime_oracle_passed"], 1)
        self.assertEqual(summary["runtime_oracle_pass_rate"], 0.2)
        self.assertEqual(summary["total_errors"], 2)
        self.assertEqual(summary["diagnostics_with_hint"], 1)
        self.assertEqual(summary["diagnostics_without_hint"], 1)
        rows = {row["id"]: row for row in report["tasks"]}
        self.assertEqual([row["id"] for row in report["tasks"]], list(eval_ux_tasks.TASK_IDS))

        passing = rows["print"]
        self.assertEqual(passing["status"], "pass")
        self.assertTrue(passing["runtime_oracle_pass"])
        self.assertEqual(passing["run"]["stdout"], "Hello, HTMLK!\n")

        wrong = rows["variables"]
        self.assertEqual(wrong["status"], "oracle_mismatch")
        self.assertTrue(wrong["first_attempt_check_pass"])
        self.assertFalse(wrong["runtime_oracle_pass"])
        self.assertFalse(wrong["stdout_matches_oracle"])
        self.assertEqual(wrong["run"]["exit_code"], 0)
        self.assertEqual(wrong["run"]["stdout"], "35\n")
        self.assertEqual(wrong["error_count"], 0)

        hinted = rows["branching"]
        self.assertEqual(hinted["status"], "check_failed")
        self.assertFalse(hinted["first_attempt_check_pass"])
        self.assertFalse(hinted["run"]["performed"])
        self.assertEqual(hinted["error_count"], 1)
        self.assertEqual(hinted["diagnostics_with_hint"], 1)
        self.assertEqual(hinted["diagnostics_without_hint"], 0)
        self.assertEqual(hinted["diagnostics"][0]["code"], "HK201_EXPR")
        self.assertTrue(hinted["diagnostics"][0]["hint"])
        self.assertEqual(hinted["check"]["returncode"], 1)
        self.assertFalse(hinted["check"]["ok"])

        unhinted = rows["helpers"]
        self.assertEqual(unhinted["status"], "check_failed")
        self.assertEqual(unhinted["error_count"], 1)
        self.assertEqual(unhinted["diagnostics_with_hint"], 0)
        self.assertEqual(unhinted["diagnostics_without_hint"], 1)
        self.assertEqual(unhinted["diagnostics"][0]["code"], "HK100_COMPILE")
        self.assertIsNone(unhinted["diagnostics"][0]["hint"])

        missing = rows["loops"]
        self.assertEqual(missing["status"], "missing")
        self.assertFalse(missing["first_attempt_check_pass"])
        self.assertFalse(missing["runtime_oracle_pass"])
        self.assertFalse(missing["check"]["performed"])
        self.assertFalse(missing["run"]["performed"])
        self.assertEqual(missing["error_count"], 0)

        for row in report["tasks"]:
            self.assertIsNone(row["hint_helpfulness"])

    def test_python_baseline_candidates_use_the_same_oracles(self):
        report = eval_ux_tasks.evaluate("python", self.python_dir, timeout=30)
        summary = report["summary"]
        self.assertEqual(summary["submitted"], 4)
        self.assertEqual(summary["missing"], 1)
        self.assertEqual(summary["first_attempt_check_passed"], 3)
        self.assertEqual(summary["runtime_oracle_passed"], 2)
        self.assertEqual(summary["total_errors"], 1)
        self.assertEqual(summary["diagnostics_with_hint"], 0)
        self.assertEqual(summary["diagnostics_without_hint"], 1)
        rows = {row["id"]: row for row in report["tasks"]}
        self.assertEqual(rows["print"]["status"], "pass")
        self.assertEqual(rows["helpers"]["status"], "pass")
        self.assertEqual(rows["helpers"]["run"]["stdout"], "81\n")
        self.assertEqual(rows["variables"]["status"], "oracle_mismatch")
        self.assertEqual(rows["variables"]["run"]["stdout"], "35\n")
        self.assertEqual(rows["branching"]["status"], "check_failed")
        self.assertEqual(rows["branching"]["diagnostics"][0]["code"], "SyntaxError")
        self.assertIsNone(rows["branching"]["diagnostics"][0]["hint"])
        self.assertEqual(rows["loops"]["status"], "missing")

    def test_empty_directory_reports_every_task_missing_not_passed(self):
        empty = self.base / "empty"
        empty.mkdir()
        report = eval_ux_tasks.evaluate("htmlk", empty, timeout=30)
        self.assertEqual(report["summary"]["submitted"], 0)
        self.assertEqual(report["summary"]["missing"], 5)
        self.assertEqual(report["summary"]["first_attempt_check_pass_rate"], 0.0)
        self.assertEqual(report["summary"]["runtime_oracle_pass_rate"], 0.0)
        self.assertTrue(all(row["status"] == "missing" for row in report["tasks"]))


class RelativeCandidatePathTests(unittest.TestCase):
    """A relative --candidates path must work exactly like an absolute one.

    Regression for the protocol example (docs/M2_USABILITY_EVAL_PROTOCOL.md):
    the check/run subprocesses use the candidate directory as their cwd, so an
    unresolved relative path was joined twice and every task failed 0/5 with
    HK003_FILE / FileNotFoundError.
    """

    def test_relative_candidates_path_grades_like_an_absolute_one(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-ux-eval-rel-") as directory:
            base = Path(directory)
            htmlk_dir = base / "sessions" / "2026-12-30" / "anon" / "first" / "htmlk"
            python_dir = base / "sessions" / "2026-12-30" / "anon" / "first" / "python"
            htmlk_dir.mkdir(parents=True)
            python_dir.mkdir(parents=True)
            for task in eval_ux_tasks.TASKS:
                (htmlk_dir / f"{task['id']}.html").write_text(task["htmlk"], encoding="utf-8")
                (python_dir / f"{task['id']}.py").write_text(task["python"], encoding="utf-8")
            rel_htmlk = Path("sessions/2026-12-30/anon/first/htmlk")
            rel_python = Path("sessions/2026-12-30/anon/first/python")
            original = Path.cwd()
            try:
                os.chdir(base)
                for language, relative, resolved in (
                        ("htmlk", rel_htmlk, htmlk_dir),
                        ("python", rel_python, python_dir)):
                    with self.subTest(language=language):
                        report = eval_ux_tasks.evaluate(language, relative, timeout=30)
                        summary = report["summary"]
                        self.assertEqual(summary["runtime_oracle_passed"], 5)
                        self.assertEqual(summary["first_attempt_check_passed"], 5)
                        self.assertEqual(summary["total_errors"], 0)
                        self.assertEqual(report["candidates"], str(resolved.resolve()))
                done = subprocess.run(
                    [sys.executable, str(SCRIPT), "--language", "htmlk",
                     "--candidates", str(rel_htmlk), "--out", "report.json"],
                    cwd=base, capture_output=True, text=True, timeout=120)
            finally:
                os.chdir(original)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("5/5 runtime oracle pass", done.stdout)
            written = json.loads((base / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(written["summary"]["runtime_oracle_passed"], 5)
            self.assertEqual(written["summary"]["total_errors"], 0)
            self.assertEqual(written["candidates"], str(htmlk_dir.resolve()))


class CliAndRatingsTests(unittest.TestCase):
    def test_cli_writes_report_and_exit_code_reflects_oracle(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-ux-eval-cli-") as directory:
            base = Path(directory)
            candidates = base / "htmlk"
            candidates.mkdir()
            for task in eval_ux_tasks.TASKS:
                (candidates / f"{task['id']}.html").write_text(task["htmlk"], encoding="utf-8")
            out = base / "reports" / "summary.json"
            done = _cli("--language", "htmlk", "--candidates", str(candidates),
                        "--out", str(out))
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("5/5 runtime oracle pass", done.stdout)
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(report["summary"]["runtime_oracle_passed"], 5)
            self.assertEqual(report["mode"], "candidates")

            (candidates / "print.html").write_text(
                "<program>\n  <print>Hello!</print>\n</program>\n", encoding="utf-8")
            failed = _cli("--language", "htmlk", "--candidates", str(candidates),
                          "--out", str(out))
            self.assertEqual(failed.returncode, 1)
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(report["summary"]["runtime_oracle_passed"], 4)
            rows = {row["id"]: row for row in report["tasks"]}
            self.assertEqual(rows["print"]["status"], "oracle_mismatch")
            self.assertEqual(rows["print"]["run"]["stdout"], "Hello!\n")
            self.assertEqual(rows["print"]["expected_stdout"], "Hello, HTMLK!\n")

    def test_cli_reference_mode_reports_json_without_out_file(self):
        for language in ("htmlk", "python"):
            with self.subTest(language=language):
                done = _cli("--language", language, "--reference")
                self.assertEqual(done.returncode, 0, done.stderr)
                report = json.loads(done.stdout)
                self.assertEqual(report["language"], language)
                self.assertEqual(report["summary"]["runtime_oracle_passed"], 5)

    def test_ratings_are_applied_without_inventing_unrated_values(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-ux-eval-ratings-") as directory:
            base = Path(directory)
            candidates = base / "python"
            candidates.mkdir()
            (candidates / "branching.py").write_text("n = 7\nif n >= 5\n  print(1)\n",
                                                     encoding="utf-8")
            (candidates / "print.py").write_text('print("wrong")\n', encoding="utf-8")
            ratings = base / "ratings.json"
            ratings.write_text(json.dumps({"branching": "helpful",
                                           "print": "not_applicable"}), encoding="utf-8")
            report = eval_ux_tasks.evaluate("python", candidates, timeout=30,
                                            ratings=eval_ux_tasks.load_ratings(ratings))
            summary = report["summary"]
            self.assertEqual(summary["hint_helpfulness_rated"], 2)
            self.assertEqual(summary["hint_helpfulness_helpful"], 1)
            rows = {row["id"]: row for row in report["tasks"]}
            self.assertEqual(rows["branching"]["hint_helpfulness"], "helpful")
            self.assertEqual(rows["print"]["hint_helpfulness"], "not_applicable")
            self.assertIsNone(rows["variables"]["hint_helpfulness"])

    def test_unknown_task_or_rating_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-ux-eval-bad-") as directory:
            base = Path(directory)
            for payload in ({"unknown": "helpful"}, {"print": "pretty helpful"}, ["helpful"]):
                path = base / "ratings.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.subTest(payload=payload):
                    with self.assertRaises(ValueError):
                        eval_ux_tasks.load_ratings(path)
            candidates = base / "cand"
            candidates.mkdir()
            bad_ratings = base / "bad-ratings.json"
            bad_ratings.write_text(json.dumps({"print": "pretty helpful"}), encoding="utf-8")
            out = base / "out.json"
            done = _cli("--language", "htmlk", "--candidates", str(candidates),
                        "--ratings", str(bad_ratings), "--out", str(out))
            self.assertEqual(done.returncode, 2)
            self.assertIn("unknown hint rating", done.stderr)
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
