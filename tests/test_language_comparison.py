"""The five-language comparison harness: extraction, feedback and accounting.

These tests use a stub adapter, so they measure the harness and never a model.
A harness that silently drops a failed attempt, mixes up the repair message or
counts an unavailable toolchain as a language failure would make the real run's
numbers meaningless, which is what this file guards.
"""
from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.eval_language_comparison import (  # noqa: E402
    LANGUAGES, extract_block, load_tasks, normalise, plan_document, run_cell, summarise)


class StubAdapter:
    """Deterministic replies; no network, no model."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def generate(self, messages, max_new_tokens):
        self.calls.append([dict(message) for message in messages])
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return {"text": reply, "prompt_tokens": 100, "completion_tokens": 50, "model": "stub"}


PYTHON = next(language for language in LANGUAGES if language.ident == "python")
HTMLK = next(language for language in LANGUAGES if language.ident == "htmlk")
TASKS = load_tasks()
SUM = next(task for task in TASKS["tasks"] if task["id"] == "sum-1-to-42")


class Extraction(unittest.TestCase):
    def test_fenced_block_with_language(self):
        self.assertEqual(extract_block("Here:\n```python\nprint(1)\n```\nDone."), "print(1)\n")

    def test_bare_fence(self):
        self.assertEqual(extract_block("```\nprint(2)\n```"), "print(2)\n")

    def test_no_fence_keeps_the_text(self):
        self.assertEqual(extract_block("print(3)\n"), "print(3)\n")

    def test_normalise_ignores_trailing_space(self):
        self.assertEqual(normalise("1 \n2\t\n"), "1\n2\n")


class Plan(unittest.TestCase):
    def test_plan_makes_no_request_and_names_unavailable_toolchains(self):
        document = plan_document(TASKS, LANGUAGES, attempts=2, max_tokens=256)
        self.assertEqual(document["attempts_per_cell"], 2)
        self.assertEqual(len(document["groups"]), len(LANGUAGES) * len(TASKS["tasks"]))
        for group in document["groups"]:
            self.assertEqual(group["available"], group["toolchain"] is not None)


class RepairLoop(unittest.TestCase):
    def test_correct_first_answer_uses_one_attempt(self):
        adapter = StubAdapter(["```python\ntotal = 0\nfor i in range(1, 43):\n    total += i\nprint(total)\n```"])
        records = run_cell(PYTHON, SUM, TASKS, adapter, attempts=2, max_tokens=256)
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0]["compiled"])
        self.assertTrue(records[0]["functional"])
        self.assertEqual(records[0]["prompt_tokens"], 100)

    def test_compile_failure_feeds_back_the_real_compiler_output(self):
        adapter = StubAdapter([
            "```python\ntotal = 0\nfor i in range(1, 43)\n    total += i\nprint(total)\n```",
            "```python\ntotal = 0\nfor i in range(1, 43):\n    total += i\nprint(total)\n```",
        ])
        records = run_cell(PYTHON, SUM, TASKS, adapter, attempts=2, max_tokens=256)
        self.assertEqual(len(records), 2)
        self.assertFalse(records[0]["compiled"])
        self.assertIn("SyntaxError", records[0]["build_output"])
        self.assertTrue(records[1]["compiled"])
        self.assertTrue(records[1]["functional"])
        self.assertEqual(len(adapter.calls[1]), 4)  # system, prompt, answer, repair
        self.assertIn("did not compile", adapter.calls[1][3]["content"])

    def test_wrong_output_is_repaired_with_the_expected_text(self):
        adapter = StubAdapter([
            "```python\nprint(0)\n```",
            "```python\ntotal = 0\nfor i in range(1, 43):\n    total += i\nprint(total)\n```",
        ])
        records = run_cell(PYTHON, SUM, TASKS, adapter, attempts=2, max_tokens=256)
        self.assertTrue(records[0]["compiled"])
        self.assertFalse(records[0]["functional"])
        self.assertIn("not the expected result", adapter.calls[1][3]["content"])
        self.assertIn("903", adapter.calls[1][3]["content"])

    def test_provider_error_is_recorded_not_raised(self):
        adapter = StubAdapter([RuntimeError("gateway refused")])
        records = run_cell(PYTHON, SUM, TASKS, adapter, attempts=2, max_tokens=256)
        self.assertEqual(records[0]["status"], "provider_error")
        self.assertIn("gateway refused", records[0]["error"])

    def test_attempt_budget_is_respected(self):
        adapter = StubAdapter(["```python\nprint(1)\n```", "```python\nprint(2)\n```",
                               "```python\nprint(3)\n```"])
        records = run_cell(PYTHON, SUM, TASKS, adapter, attempts=2, max_tokens=256)
        self.assertEqual(len(records), 2)
        self.assertEqual(len(adapter.calls), 2)

    @unittest.skipUnless(HTMLK.available(), "HTMLK native backend needs linux x86-64")
    def test_htmlk_compile_failure_shows_a_stable_code_and_hint(self):
        adapter = StubAdapter([
            ('```html\n<program><main><array name="a" type="u64" length="101"/>'
             '<print value="a[0]"/><halt/></main></program>\n```'),
            ('```html\n<program><main><array name="a" type="u64" length="64"/>'
             '<print value="a[0]"/><halt/></main></program>\n```'),
        ])
        records = run_cell(HTMLK, TASKS["tasks"][0], TASKS, adapter, attempts=2, max_tokens=256)
        self.assertFalse(records[0]["compiled"])
        self.assertIn("HK301_BOUNDS", records[0]["build_output"])
        self.assertTrue(records[1]["compiled"])


class Accounting(unittest.TestCase):
    def test_summary_counts_first_attempts_and_repairs(self):
        cells = [
            {"language": "python", "task": "a", "solved": True, "attempts": [
                {"compiled": True, "functional": True, "prompt_tokens": 10,
                 "completion_tokens": 5, "seconds": 1.0}]},
            {"language": "python", "task": "b", "solved": True, "attempts": [
                {"compiled": False, "functional": False, "prompt_tokens": 10,
                 "completion_tokens": 5, "seconds": 1.0},
                {"compiled": True, "functional": True, "prompt_tokens": 10,
                 "completion_tokens": 5, "seconds": 1.0}]},
            {"language": "python", "task": "c", "solved": False, "attempts": [
                {"compiled": True, "functional": False, "prompt_tokens": 10,
                 "completion_tokens": 5, "seconds": 1.0},
                {"compiled": True, "functional": False, "prompt_tokens": 10,
                 "completion_tokens": 5, "seconds": 1.0}]},
        ]
        summary = summarise(cells, (PYTHON,))["per_language"]["python"]
        self.assertEqual(summary["cells"], 3)
        self.assertEqual(summary["first_attempt_compiled"], 2)
        self.assertEqual(summary["first_attempt_functional"], 1)
        self.assertEqual(summary["solved"], 2)
        self.assertEqual(summary["repair_rounds"], 2)
        self.assertEqual(summary["prompt_tokens"], 50)
        self.assertEqual(summary["tokens_per_solved_cell"], 37.5)

    def test_tasks_file_is_self_consistent(self):
        ids = [task["id"] for task in TASKS["tasks"]]
        self.assertEqual(len(ids), len(set(ids)))
        for task in TASKS["tasks"]:
            self.assertTrue(task["expected_stdout"].endswith("\n"))
            self.assertTrue(task["prompt"])
        for language in LANGUAGES:
            for task in TASKS["tasks"]:
                path = ROOT / "agent-evals" / "comparison" / "reference" / language.ident / (
                    task["id"] + language.suffix)
                self.assertTrue(path.exists(), path)


if __name__ == "__main__":
    unittest.main()
