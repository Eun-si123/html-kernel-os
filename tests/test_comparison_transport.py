"""The comparison gateway shares the existing bounded loopback transport."""
import unittest
from scripts.eval_language_comparison import GatewayAdapter, validate_reply
from scripts.run_function_trials import MAX_RESPONSE, ProviderError
from tests.test_function_trial_runner import FakeServer, completion


class ComparisonTransport(unittest.TestCase):
    def test_only_explicit_http_loopback(self):
        for url in ("http://localhost:9999/v1/chat/completions",
                    "http://example.com:9999/v1/chat/completions",
                    "http://127.0.0.1:9999/v1/chat/completions?x=1",
                    "http://127.0.0.1:9999/other",
                    "https://127.0.0.1:9999/v1/chat/completions"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                GatewayAdapter(url, "fixture", None)

    def test_valid_reply_and_authoritative_usage(self):
        with FakeServer(lambda body: (200, completion("print(1)", {
                "prompt_tokens": 20, "completion_tokens": 5}))) as server:
            result = GatewayAdapter(server.url, "fixture", "test-only").generate([], 300)
            validate_reply(result, 300)
            self.assertEqual(result["text"], "print(1)")
            self.assertEqual(result["prompt_tokens"], 20)
            self.assertEqual(result["completion_tokens"], 5)
            self.assertEqual(result["finish_reason"], "stop")
            self.assertEqual(server.received[0][1], "Bearer test-only")

    def test_error_body_never_recorded_and_no_redirect(self):
        for status, payload in [(302, {}), (401, {"error": "private example"}),
                                (200, b"x" * (MAX_RESPONSE + 1)),
                                (200, {"choices": [{"message": {
                                    "content": "x", "tool_calls": [{}]}}]})]:
            with self.subTest(status=status), FakeServer(
                    lambda body: (status, payload)) as server:
                with self.assertRaises(ProviderError) as error:
                    GatewayAdapter(server.url, "fixture", None).generate([], 300)
                self.assertNotIn("private example", str(error.exception))
                self.assertEqual(len(server.received), 1)

    def test_overbudget_usage_refused(self):
        with FakeServer(lambda body: (200, completion("print(1)", {
                "completion_tokens": 301}))) as server:
            result = GatewayAdapter(server.url, "fixture", None).generate([], 300)
            with self.assertRaises(ValueError):
                validate_reply(result, 300)
