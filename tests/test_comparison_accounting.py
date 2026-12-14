"""Token accounting and static-check-only mode for the comparison harness.

Two things are guarded here.

1. Token counts. The pilot in docs/AGENT_LANGUAGE_COMPARISON.md section 5.3 was
   wrong about tokens: the old adapter cut the echoed prompt out of the CLI
   output by exact string matching and then retokenized what remained. When the
   CLI re-rendered the prompt the cut missed, prompt and role text were counted
   as completion (up to 1,482 against a 300-token budget). The adapter now reads
   the runtime's own counters, so `usage_from_stderr` is the whole accounting
   surface and it is tested on captured stderr, including the case where a
   counter is missing (unknown stays None, never zero).

2. Static-check-only mode. On a host without bubblewrap the harness refuses to
   build or run candidates. This mode runs `htmlk check --json` and nothing
   else; the tests assert that no candidate is ever built or executed in it and
   that the summary never reports functional correctness.
"""
from pathlib import Path
import importlib.util
import io
import json
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import eval_language_comparison as harness  # noqa: E402

ADAPTER = ROOT / "agent-evals" / "adapters" / "local_llama_gguf.py"
HTMLK = next(language for language in harness.LANGUAGES if language.ident == "htmlk")
PYTHON = next(language for language in harness.LANGUAGES if language.ident == "python")
TASKS = harness.load_tasks()
PRINT = next(task for task in TASKS["tasks"] if task["id"] == "print-1-2-3")

# Captured from llama.cpp b13171 (this run's binary) for one 40-token budget and
# a 25-token prompt: 80 generated tokens, 79 decode passes, 105 sampler calls.
STDERR = """\
0.11.649.802 I sampler params:
0.13.444.447 I common_perf_print:    sampling time =     208.16 ms
0.13.444.449 I common_perf_print:    samplers time =       3.70 ms /   105 tokens
0.13.444.497 I common_perf_print: prompt eval time =     793.83 ms /    25 tokens (   31.75 ms per token)
0.13.444.499 I common_perf_print:        eval time =    1583.45 ms /    79 runs   (   17.12 ms per token)
0.13.444.499 I common_perf_print:       total time =    1801.07 ms /   104 tokens
"""


def _adapter():
    spec = importlib.util.spec_from_file_location("local_llama_gguf_under_test", ADAPTER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class UsageFromRuntime(unittest.TestCase):
    def setUp(self):
        self.adapter = _adapter()

    def test_generated_tokens_come_from_the_runtime_counters(self):
        usage = self.adapter.usage_from_stderr(STDERR)
        self.assertEqual(usage["prompt_tokens"], 25)
        self.assertEqual(usage["completion_tokens"], 80)  # 105 sampler calls - 25 prompt
        self.assertEqual(usage["samplers_tokens"], 105)
        self.assertEqual(usage["decode_runs"], 79)

    def test_a_reported_budget_overrun_is_not_silently_trimmed(self):
        usage = self.adapter.usage_from_stderr(STDERR)
        self.assertGreater(usage["completion_tokens"], 40)  # the budget in the capture
        with self.assertRaises(ValueError):
            harness.validate_reply({"text": "x", "prompt_tokens": 25,
                                    "completion_tokens": usage["completion_tokens"]}, 40)

    def test_missing_counters_stay_unknown(self):
        partial = "0.13 I common_perf_print: prompt eval time = 1.00 ms / 7 tokens"
        self.assertEqual(self.adapter.usage_from_stderr(partial)["completion_tokens"], None)
        self.assertEqual(self.adapter.usage_from_stderr("")["prompt_tokens"], None)
        self.assertEqual(self.adapter.usage_from_stderr("")["completion_tokens"], None)

    def test_prompt_text_can_never_be_counted_as_completion(self):
        # The old bug: a prompt echoed into the reply inflated the count. The
        # adapter refuses that reply instead of measuring it.
        adapter = self.adapter
        adapter.CLI = "/bin/true"
        adapter.GGUF = str(ADAPTER)
        adapter.GRAMMAR = None
        echoed = "<|im_start|>system\nhi<|im_end|>\n<|im_start|>assistant\n```html\n<program/>\n```"
        with patch.object(adapter.subprocess, "run") as run:
            run.return_value = type("Done", (), {"returncode": 0,
                                                 "stdout": echoed.encode(),
                                                 "stderr": STDERR.encode()})()
            with self.assertRaises(RuntimeError):
                adapter.generate([{"role": "system", "content": "hi"}], 40)

    def test_a_grammar_file_is_passed_through_unchanged(self):
        adapter = self.adapter
        grammar = ROOT / "agent-evals" / "comparison" / "htmlk.gbnf"
        adapter.CLI = "/bin/true"
        adapter.GGUF = str(ADAPTER)
        adapter.configure_grammar(str(grammar))
        try:
            with patch.object(adapter.subprocess, "run") as run:
                run.return_value = type("Done", (), {"returncode": 0,
                                                     "stdout": b"```html\n```",
                                                     "stderr": STDERR.encode()})()
                reply = adapter.generate([{"role": "user", "content": "x"}], 40)
                command = run.call_args[0][0]
                self.assertEqual(command[command.index("--grammar-file") + 1], str(grammar))
                self.assertEqual(reply["grammar_sha256"], adapter.grammar_sha256(str(grammar)))
                self.assertNotIn("--no-perf", command)
        finally:
            adapter.configure_grammar(None)


class StaticCheckOnly(unittest.TestCase):
    VALID = '<program>\n<main>\n<print value="1"/>\n<halt/>\n</main>\n</program>\n'
    INVALID = '<program>\n<main>\nlet x = 1;\n</main>\n</program>\n'

    def test_static_check_reports_the_compiler_verdict(self):
        with harness._tempdir() as directory:
            good = harness.static_check(self.VALID, Path(directory) / "good")
            bad = harness.static_check(self.INVALID, Path(directory) / "bad")
        self.assertTrue(good.ok)
        self.assertFalse(bad.ok)
        self.assertIn("HK", bad.build_output)

    def test_run_cell_never_builds_or_runs_a_candidate(self):
        calls = []

        def forbidden(*args, **kwargs):
            calls.append(args)
            raise AssertionError("static-check-only must not build or run a candidate")

        class Stub:
            def generate(self, messages, max_new_tokens):
                return {"text": "```html\n" + StaticCheckOnly.VALID + "```",
                        "prompt_tokens": 10, "completion_tokens": 5, "model": "stub"}

        with patch.object(harness, "run_once", forbidden), \
                patch.object(harness, "isolated", forbidden):
            records = harness.run_cell(HTMLK, PRINT, TASKS, Stub(), attempts=2,
                                       max_tokens=64, static_only=True)
        self.assertEqual(calls, [])
        self.assertEqual(len(records), 1)          # first static pass stops the cell
        self.assertTrue(records[0]["static_ok"])
        self.assertFalse(records[0]["functional"])  # unknown, not claimed

    def test_a_failed_static_check_gets_the_compiler_feedback(self):
        class Stub:
            def __init__(self):
                self.calls = []

            def generate(self, messages, max_new_tokens):
                self.calls.append([dict(message) for message in messages])
                return {"text": "```html\n" + StaticCheckOnly.INVALID + "```",
                        "prompt_tokens": None, "completion_tokens": None, "model": "stub"}

        stub = Stub()
        records = harness.run_cell(HTMLK, PRINT, TASKS, stub, attempts=2,
                                   max_tokens=64, static_only=True)
        self.assertEqual(len(records), 2)
        self.assertFalse(records[0]["static_ok"])
        self.assertIn("did not compile", stub.calls[1][-1]["content"])
        self.assertIn("HK", stub.calls[1][-1]["content"])

    def test_static_summary_has_no_correctness_field(self):
        cells = [{"language": "htmlk", "task": "print-1-2-3", "solved": False,
                  "attempts": [{"attempt": 1, "static_ok": True, "functional": False,
                                "prompt_tokens": 10, "completion_tokens": 5, "seconds": 1.5},
                               {"attempt": 2, "static_ok": True, "functional": False,
                                "prompt_tokens": 12, "completion_tokens": 6, "seconds": 1.0}]}]
        summary = harness.summarise_static(cells, (HTMLK,))["per_language"]["htmlk"]
        self.assertEqual(summary["mode"], "static-check-only")
        self.assertEqual(summary["first_attempt_static_pass"], 1)
        self.assertEqual(summary["prompt_tokens"], 22)
        self.assertNotIn("solved", summary)
        self.assertNotIn("first_attempt_functional", summary)

    def test_the_cli_refuses_static_mode_for_another_language(self):
        argv = ["eval_language_comparison.py", "--static-check-only", "--language", "python",
                "--adapter", str(ADAPTER), "--out", "/tmp/never-used"]
        with patch.object(sys, "argv", argv), \
                patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as raised:
                harness.main()
        self.assertEqual(raised.exception.code, 2)

    def test_the_cli_refuses_static_mode_without_an_adapter(self):
        argv = ["eval_language_comparison.py", "--static-check-only", "--language", "htmlk",
                "--out", "/tmp/never-used"]
        with patch.object(sys, "argv", argv), \
                patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as raised:
                harness.main()
        self.assertEqual(raised.exception.code, 2)

    def test_grammar_file_needs_an_adapter(self):
        argv = ["eval_language_comparison.py", "--grammar-file",
                str(ROOT / "agent-evals" / "comparison" / "htmlk.gbnf"),
                "--language", "htmlk", "--out", "/tmp/never-used"]
        with patch.object(sys, "argv", argv), \
                patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as raised:
                harness.main()
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
