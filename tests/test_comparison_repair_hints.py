"""Targeted hints change only the optional feedback treatment."""
import json
import unittest
from unittest.mock import patch

from compiler.diagnostics import check
from scripts.eval_language_comparison import (
    FEEDBACK_LIMIT, LANGUAGES, Outcome, load_tasks, repair_compile_feedback, run_cell,
)


def failure(body):
    report = check("<program><main>" + body + "</main></program>", target="linux", file="fixture.html")
    assert not report["ok"]
    return Outcome(False, build_output=json.dumps(report))


class RepairHints(unittest.TestCase):
    def test_actual_array_declaration_and_assignment_diagnostics(self):
        for source, expected in [
            ('<let name="a" values="4, 5"/>', '<array name="a"'),
            ('<array name="a" values="4, 5"/><set name="a" index="0" value="9"/>',
             '<store name="a"'),
        ]:
            with self.subTest(source=source):
                result = failure(source)
                self.assertEqual(repair_compile_feedback(result), result.build_output[:FEEDBACK_LIMIT])
                message = repair_compile_feedback(result, targeted=True)
                self.assertIn("Syntax repair hint:", message)
                self.assertIn(expected, message)
                self.assertLessEqual(len(message), FEEDBACK_LIMIT)

    def test_suggested_array_and_scalar_forms_are_accepted(self):
        source = ('<program><main><array name="a" values="4, 5"/>'
                  '<let name="i" value="0"/>'
                  '<store name="a" index="i" value="9"/>'
                  '<set name="i" value="1"/><print value="a[i]"/>'
                  '<halt/></main></program>')
        self.assertTrue(check(source, target="linux", file="fixture.html")["ok"])

    def test_hint_retained_with_long_diagnostic(self):
        result = failure('<let name="a" values="4, 5"/>')
        report = json.loads(result.build_output)
        report["padding"] = "x" * 5000
        result.build_output = json.dumps(report)
        message = repair_compile_feedback(result, targeted=True)
        self.assertIn("Syntax repair hint:", message)
        self.assertIn('<array name="a"', message)
        self.assertLessEqual(len(message), FEEDBACK_LIMIT)

    def test_undefined_function_not_task_solution(self):
        result = failure('<print value="missing(4)"/>')
        msg = repair_compile_feedback(result, targeted=True)
        self.assertIn("Define each called function", msg)
        self.assertNotIn("is_prime", msg)

    def test_unrelated_or_invalid_diagnostic_unchanged(self):
        for result in (failure('<unknown/>'), Outcome(False, build_output="not json"),
                       Outcome(False, build_output='{"diagnostics":[{"code":"HK100_COMPILE","message":null}]}')):
            self.assertEqual(repair_compile_feedback(result, targeted=True), repair_compile_feedback(result))

    def test_first_prompt_and_non_htmlk_unmodified(self):
        class Adapter:
            def __init__(self):
                self.calls = []
            def generate(self, messages, max_new_tokens):
                self.calls.append([m.copy() for m in messages])
                return {"text": "candidate", "prompt_tokens": 10, "completion_tokens": 2}
        tasks = load_tasks()
        task = tasks["tasks"][0]
        invalid = failure('<let name="a" values="4, 5"/>')
        for lang in LANGUAGES:
            control, treatment = Adapter(), Adapter()
            with patch("scripts.eval_language_comparison.run_once", return_value=invalid):
                a = run_cell(lang, task, tasks, control, 2, 300)
                b = run_cell(lang, task, tasks, treatment, 2, 300, targeted_repair=True)
            self.assertEqual(control.calls[0], treatment.calls[0])
            self.assertEqual(a[0]["source"], b[0]["source"])
            self.assertEqual(a[0]["build_output"], b[0]["build_output"])
            if lang.ident == "htmlk":
                self.assertIn("Syntax repair hint:", treatment.calls[1][-1]["content"])
                self.assertNotEqual(control.calls[1][-1], treatment.calls[1][-1])
            else:
                self.assertEqual(control.calls, treatment.calls)


if __name__ == "__main__":
    unittest.main()
