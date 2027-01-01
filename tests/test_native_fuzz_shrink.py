"""Tests for the differential fuzzer's mismatch shrinker.

``scripts/test_native_fuzz.py`` prints a mismatching program whole. The
shrinker removes one element at a time -- a top-level struct or function, or a
statement inside <main>, a function body or a nested block -- while the direct
and C builds still disagree, so a failure is reported as a smaller program that
reproduces it. These tests pin the element parser, the deterministic removal
order, the budget cap, the checker-refusal rule and the size decrease, without
needing gcc: they pass a synthetic mismatch predicate instead of the two
backends.
"""
from pathlib import Path
import platform
import random
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.ir import lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402
from scripts import test_native_fuzz as fuzz  # noqa: E402

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MARKER = '<print value="61"/>'
SAMPLE = ('<program><struct name="S"><field name="a" type="u64"/></struct>'
          '<function name="helper" params="x:u64" returns="u64">'
          '<return value="x + 1"/></function>'
          '<main><let name="v" value="5"/><let name="w" value="9"/>'
          '<print value="v + w"/><print value="helper(v)"/>'
          '<if test="v &gt; 2"><print value="61"/></if>'
          '<print value="v"/><halt/></main></program>')


def compiles(candidate: str) -> bool:
    try:
        lower(candidate, target="linux")
    except CompileError:
        return False
    return True


class ShrinkSourceTests(unittest.TestCase):
    def test_shrinks_to_a_strictly_smaller_program_that_keeps_the_mismatch(self):
        shrunk, used = fuzz.shrink_source(SAMPLE, lambda source: MARKER in source)
        self.assertLess(len(shrunk), len(SAMPLE))
        self.assertIn(MARKER, shrunk)
        self.assertGreater(used, 0)

    def test_shrink_is_deterministic(self):
        first = fuzz.shrink_source(SAMPLE, lambda source: MARKER in source)
        second = fuzz.shrink_source(SAMPLE, lambda source: MARKER in source)
        self.assertEqual(first, second)

    def test_budget_caps_the_predicate_calls(self):
        calls = 0

        def predicate(source: str) -> bool:
            nonlocal calls
            calls += 1
            return MARKER in source

        shrunk, used = fuzz.shrink_source(SAMPLE, predicate, budget=3)
        self.assertLessEqual(used, 3)
        self.assertEqual(calls, used)
        self.assertIn(MARKER, shrunk)
        self.assertLess(len(shrunk), len(SAMPLE))

    def test_zero_budget_returns_the_original(self):
        shrunk, used = fuzz.shrink_source(SAMPLE, lambda source: True, budget=0)
        self.assertEqual(shrunk, SAMPLE)
        self.assertEqual(used, 0)

    def test_returns_the_original_when_no_candidate_matches(self):
        shrunk, used = fuzz.shrink_source(SAMPLE, lambda source: False)
        self.assertEqual(shrunk, SAMPLE)
        self.assertGreater(used, 0)

    def test_a_checker_refusal_is_not_a_mismatch(self):
        def predicate(source: str) -> bool:
            raise CompileError("refused")

        shrunk, used = fuzz.shrink_source(SAMPLE, predicate, budget=10)
        self.assertEqual(shrunk, SAMPLE)
        self.assertLessEqual(used, 10)

    def test_removal_candidates_remove_exactly_one_element(self):
        candidates = list(fuzz.removal_candidates(SAMPLE))
        self.assertTrue(candidates)
        self.assertTrue(all(len(candidate) < len(SAMPLE) for candidate in candidates))
        # a top-level function can go while <main> stays ...
        self.assertTrue(any('<function name="helper"' not in candidate
                            and "<main>" in candidate for candidate in candidates))
        # ... and so can a statement inside <main> while the function stays.
        self.assertTrue(any('<print value="v"/>' not in candidate
                            and '<function name="helper"' in candidate
                            for candidate in candidates))

    def test_parser_covers_every_generated_program(self):
        generator = fuzz.Generator(random.Random(20261214))
        for index in range(6):
            source = generator.program()
            roots = fuzz.parse_elements(source)
            with self.subTest(index=index):
                self.assertEqual([root.tag for root in roots], ["program"])
                self.assertEqual(roots[0].start, 0)
                self.assertEqual(roots[0].end, len(source))
                # every child span lies inside its parent and is well ordered
                stack = list(roots)
                while stack:
                    element = stack.pop()
                    previous_end = element.start
                    for child in element.children:
                        self.assertGreaterEqual(child.start, previous_end)
                        self.assertLessEqual(child.end, element.end)
                        previous_end = child.end
                        stack.append(child)

    def test_shrinking_a_generated_program_stays_compilable(self):
        generator = fuzz.Generator(random.Random(20261214))
        source = generator.program()
        shrunk, used = fuzz.shrink_source(source, compiles, budget=60)
        self.assertLess(len(shrunk), len(source))
        self.assertTrue(compiles(shrunk), "the shrunk program must still pass the checker")
        self.assertGreater(used, 0)


class MismatchCheckerTests(unittest.TestCase):
    def test_a_checker_refusal_is_not_a_mismatch(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-shrink-test-") as directory:
            checker = fuzz.mismatch_checker(Path(directory))
            self.assertFalse(checker('<program><main><print value="nope"/></main></program>'))

    @unittest.skipUnless(HOST and shutil.which("gcc"), "requires x86-64 Linux and GCC")
    def test_agreeing_backends_are_not_a_mismatch(self):
        source = ('<program><main><let name="v" value="5"/>'
                  '<print value="v"/><halt/></main></program>')
        with tempfile.TemporaryDirectory(prefix="htmlk-shrink-test-") as directory:
            checker = fuzz.mismatch_checker(Path(directory))
            self.assertFalse(checker(source))

    def test_shrink_budget_flag_exists(self):
        import inspect
        self.assertIn("--shrink-budget", inspect.getsource(fuzz.main))
        self.assertEqual(fuzz.SHRINK_BUDGET, 200)


if __name__ == "__main__":
    unittest.main()
