"""Range-fact soundness: every interval the native analysis records for a
comparison contains every runtime value that can take that branch, and the
conversions after ``if`` / ``if-else`` / ``while`` agree with the C backend.

Regression guard for #478 (fuzz seed 202612323, case 201): ``_test_range_facts``
claimed ``v > 3`` bounded an unsigned ``u64`` above by ``2**31 - 1``. A value
such as ``6000000000`` still takes the branch, so ``note_exact_u32`` marked
``u32(v)`` exact and the direct backend skipped the ``MOV EAX, EAX`` truncation;
it printed ``6000000000`` where the C backend printed ``1705032704``.

The table below crosses all six comparison operators with both operand orders,
all four integer types and boundary values around ``0``, ``2**31``, ``2**32``
and the type maxima (negative values for the signed types). It pins two
properties:

* **Facts are sound.** A recorded interval covers the exact set of values of
  the type for which the branch is taken (and for the negated branch when the
  negated test records a fact, with and without a previously known interval).
* **Code is right.** A program that converts ``v`` to ``u32``/``i32``/``u64``/
  ``i64`` after ``if``, ``if-else``, an ``if-else`` hull or a ``while`` body
  prints exactly the language's semantics through ``--native`` (the direct
  x86-64 backend) and, when gcc is present, through the generated C oracle as
  well.

Analysis-only checks run everywhere. Execution checks run on Linux x86-64; the
C comparison additionally needs gcc (it is common on CI runners).
"""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler.htmlk import compile_html
from compiler.ir import IfIR, Type, VarIR, lower
from compiler.native_x86 import (
    _PROVEN_LIMIT, _lower_bound_fact, _negated_test_facts, _test_range_facts,
    compile_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
ROOT = Path(__file__).resolve().parents[1]

OPERATORS = ("<", "<=", ">", ">=", "==", "!=")
ORDERS = ("var-first", "const-first")
TYPES = ("u64", "u32", "i64", "i32")
TARGETS = ("u32", "i32", "u64", "i64")
SWAPPED = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "==": "==", "!=": "!="}

DOMAINS = {
    "u64": (0, 2**64 - 1),
    "u32": (0, 2**32 - 1),
    "i64": (-2**63, 2**63 - 1),
    "i32": (-2**31, 2**31 - 1),
}

# Constants for the analysis table: the boundary values named in the design
# note plus the exact neighbours of the 31-bit fact domain limit.
ANALYSIS_BOUNDARIES = {
    "u64": (0, 1, 2, 3, 4, 2**31 - 2, 2**31 - 1, 2**31, 2**32 - 1, 2**32,
            6000000000, 2**63 - 1, 2**64 - 1),
    "u32": (0, 1, 2, 3, 4, 2**31 - 2, 2**31 - 1, 2**31, 2**32 - 2, 2**32 - 1),
    "i64": (-2**63, -2**63 + 1, -2**32, -6000000000, -2**31 - 1, -2**31, -1,
            0, 1, 2, 3, 4, 2**31 - 1, 2**31, 2**32 - 1, 2**32, 6000000000,
            2**63 - 1),
    "i32": (-2**31, -2**31 + 1, -1000, -2, -1, 0, 1, 2, 3, 4, 2**31 - 2,
            2**31 - 1),
}

# Constants and runtime values for the execution table: the values named in
# the brief that the type can hold (a u32 literal cannot spell 2**32 or
# 6000000000; those are covered on u64 and i64).
EXECUTION_BOUNDARIES = {
    "u64": (0, 1, 3, 4, 2**31 - 1, 2**31, 2**32 - 1, 2**32, 6000000000),
    "u32": (0, 1, 3, 4, 2**31 - 1, 2**31, 2**32 - 1),
    "i64": (0, 1, 3, 4, 2**31 - 1, 2**31, 2**32 - 1, 2**32, 6000000000,
            -1, -2**31, -6000000000),
    "i32": (-2**31, -1, 0, 1, 3, 4, 2**31 - 1),
}

# One result struct carries all four conversions of the converted value, so a
# single function (or block) observes u32(v), i32(v), u64(v) and i64(v) at once.
FIELDS = {"u32": "u", "i32": "s", "u64": "w", "i64": "d"}
SENTINELS = {"u32": 3141592653, "i32": -1234567890, "u64": 12345678901234567890,
             "i64": -1234567890123456789}
RESULT_STRUCT = (
    '<struct name="Res"><field name="u" type="u32"/><field name="s" type="i32"/>'
    '<field name="w" type="u64"/><field name="d" type="i64"/></struct>')

SHAPES = ("if", "if-else", "after", "while")
# Each condition block is ~15 source nodes and MAX_NODES is 1024, so the
# boundary constants are chunked into programs of four (48 blocks) each.
CHUNK = 4


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _condition(op: str, order: str, k: int) -> str:
    """The comparison text: ``v OP k`` or ``k OP v``."""
    return f"v {op} {k}" if order == "var-first" else f"{k} {op} v"


def _holds(value: int, op: str, order: str, k: int) -> bool:
    left, right = (value, k) if order == "var-first" else (k, value)
    return {"<": left < right, "<=": left <= right, ">": left > right,
            ">=": left >= right, "==": left == right, "!=": left != right}[op]


def _truth_intervals(type_name: str, op: str, order: str, k: int) -> list[tuple[int, int]]:
    """Exact set of values of the type where the condition is true, as intervals."""
    low, high = DOMAINS[type_name]
    theta = SWAPPED[op] if order == "const-first" else op
    if theta == "<":
        spans = [(low, min(high, k - 1))]
    elif theta == "<=":
        spans = [(low, min(high, k))]
    elif theta == ">":
        spans = [(max(low, k + 1), high)]
    elif theta == ">=":
        spans = [(max(low, k), high)]
    elif theta == "==":
        spans = [(k, k)]
    else:
        spans = [(low, k - 1), (k + 1, high)]
    return [(a, b) for a, b in spans if low <= a <= b <= high]


def _false_intervals(type_name: str, op: str, order: str, k: int) -> list[tuple[int, int]]:
    """Exact set of values of the type where the condition is false."""
    low, high = DOMAINS[type_name]
    result = []
    cursor = low
    for a, b in sorted(_truth_intervals(type_name, op, order, k)):
        if cursor < a:
            result.append((cursor, a - 1))
        cursor = max(cursor, b + 1)
    if cursor <= high:
        result.append((cursor, high))
    return result


def _intersect(spans, known):
    low, high = known
    return [(max(a, low), min(b, high)) for a, b in spans if max(a, low) <= min(b, high)]


def _covers(interval, spans) -> bool:
    """True when the fact interval contains every interval in ``spans``."""
    low, high = interval
    return all(low <= a and b <= high for a, b in spans)


def _pins_lower_bound(op: str, order: str) -> bool:
    """True when the taken test proves only a lower end for ``v``."""
    if order == "var-first":
        return op in (">", ">=")
    return op in ("<", "<=")          # k < v, k <= v


def _pins_upper_bound(op: str, order: str) -> bool:
    """True when the taken test proves only an upper end for ``v``."""
    if order == "var-first":
        return op in ("<", "<=")
    return op in (">", ">=")          # k > v, k >= v


def _lowered_tests(type_name: str) -> dict[tuple[int, str, str], tuple]:
    """Each table condition as the CompareIR test node the analysis receives."""
    entries = [(k, op, order) for k in ANALYSIS_BOUNDARIES[type_name]
               for op in OPERATORS for order in ORDERS]
    body = "".join(
        f'<if test="{_xml(_condition(op, order, k))}"><print value="1"/></if>'
        for k, op, order in entries)
    source = (f'<program><main><let name="v" type="{type_name}" value="0"/>'
              f'<print value="v"/>{body}</main></program>')
    statements = lower(source, target="linux").entry
    ifs = [node for node in statements if isinstance(node, IfIR)]
    if len(ifs) != len(entries):
        raise AssertionError((type_name, len(ifs), len(entries)))
    found = {}
    for (k, op, order), node in zip(entries, ifs):
        test = node.test
        if not (test.left.type == test.right.type == getattr(Type, type_name.upper())):
            raise AssertionError((type_name, k, op, order, test.left.type, test.right.type))
        binding = (test.left.binding.id if isinstance(test.left, VarIR)
                   else test.right.binding.id)
        found[(k, op, order)] = (test, binding)
    return found


# --------------------------------------------------------------------------
# Analysis: every recorded range fact covers every value of its branch
# --------------------------------------------------------------------------

class RangeFactSoundnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tests = {type_name: _lowered_tests(type_name) for type_name in TYPES}

    def assert_fact_sound(self, facts, binding, spans, context):
        if not facts:
            return 0
        self.assertEqual(set(facts), {binding}, context)
        interval = facts[binding]
        self.assertTrue(0 <= interval[0] <= interval[1] < _PROVEN_LIMIT,
                        (context, interval))
        self.assertTrue(_covers(interval, spans), (context, interval, spans))
        return 1

    def test_recorded_facts_contain_every_value_of_their_branch(self):
        recorded = 0
        for type_name in TYPES:
            for (k, op, order), (test, binding) in self.tests[type_name].items():
                truth = _truth_intervals(type_name, op, order, k)
                falsehood = _false_intervals(type_name, op, order, k)
                for facts_for, spans in ((_test_range_facts, truth),
                                         (_negated_test_facts, falsehood)):
                    recorded += self.assert_fact_sound(
                        facts_for(test, {}), binding, spans,
                        (type_name, k, op, order, facts_for.__name__))
        self.assertGreater(recorded, 0)

    def test_recorded_facts_contain_every_value_given_a_known_interval(self):
        known_cases = ((0, 10), (5, 20), (0, _PROVEN_LIMIT - 1), (3, 3), (0, 0))
        recorded = 0
        for type_name in TYPES:
            for (k, op, order), (test, binding) in self.tests[type_name].items():
                truth = _truth_intervals(type_name, op, order, k)
                falsehood = _false_intervals(type_name, op, order, k)
                for known in known_cases:
                    for facts_for, spans in ((_test_range_facts, truth),
                                             (_negated_test_facts, falsehood)):
                        recorded += self.assert_fact_sound(
                            facts_for(test, {binding: known}), binding,
                            _intersect(spans, known),
                            (type_name, k, op, order, known, facts_for.__name__))
        self.assertGreater(recorded, 0)

    def test_unsigned_lower_bound_only_tests_record_no_fact(self):
        # #478: v > k, v >= k and the negations of v < k / v <= k prove only a
        # lower end. The u32/u64 maximum does not fit the fact domain, so with
        # nothing known about v these tests must not record a fact at all.
        checked = 0
        for type_name in ("u64", "u32"):
            for (k, op, order), (test, _) in self.tests[type_name].items():
                if not 0 <= k < _PROVEN_LIMIT:
                    continue
                if _pins_lower_bound(op, order):
                    self.assertEqual(_test_range_facts(test, {}), {},
                                     (type_name, k, op, order))
                    checked += 1
                if _pins_upper_bound(op, order):
                    self.assertEqual(_negated_test_facts(test, {}), {},
                                     (type_name, k, op, order))
                    checked += 1
        self.assertGreater(checked, 0)

    def test_unsigned_upper_bound_tests_still_record_the_refinement(self):
        checked = 0
        for type_name in ("u64", "u32"):
            for (k, op, order), (test, binding) in self.tests[type_name].items():
                if not 0 < k < _PROVEN_LIMIT:
                    continue
                if _pins_upper_bound(op, order):
                    self.assertIn(binding, _test_range_facts(test, {}),
                                  (type_name, k, op, order))
                    checked += 1
                if _pins_lower_bound(op, order):
                    self.assertIn(binding, _negated_test_facts(test, {}),
                                  (type_name, k, op, order))
                    checked += 1
        self.assertGreater(checked, 0)

    def test_signed_comparisons_record_no_fact(self):
        # A signed test has a negative side that satisfies it, and the access
        # guard traps on negatives, so the analysis declines it completely.
        for type_name in ("i64", "i32"):
            for (k, op, order), (test, _) in self.tests[type_name].items():
                self.assertEqual(_test_range_facts(test, {}), {},
                                 (type_name, k, op, order))
                self.assertEqual(_negated_test_facts(test, {}), {},
                                 (type_name, k, op, order))

    def test_lower_bound_fact_declines_without_a_known_interval(self):
        # Every language type's maximum is at or above 2**31, so a bare lower
        # bound has an upper end the fact domain cannot hold.
        for type_ in (Type.U64, Type.U32, Type.I64, Type.I32):
            for low in (0, 1, 4, 2**31, 2**32 - 1):
                self.assertIsNone(_lower_bound_fact(low, type_), (type_, low))
        self.assertIsNone(_lower_bound_fact(-1, Type.U64))
        self.assertIsNone(_lower_bound_fact(-1, Type.U32, (0, 10)))

    def test_lower_bound_fact_only_tightens_a_known_interval(self):
        self.assertEqual(_lower_bound_fact(4, Type.U64, (0, 10)), (4, 10))
        self.assertEqual(_lower_bound_fact(4, Type.U64, (5, 10)), (5, 10))
        self.assertEqual(_lower_bound_fact(4, Type.U64, (4, 4)), (4, 4))
        self.assertEqual(_lower_bound_fact(4, Type.U32, (0, _PROVEN_LIMIT - 1)),
                         (4, _PROVEN_LIMIT - 1))
        self.assertIsNone(_lower_bound_fact(4, Type.U64, (0, 2)))
        self.assertIsNone(_lower_bound_fact(4, Type.U64, (0, 3)))
        self.assertIsNone(_lower_bound_fact(4, Type.U64, (5, 4)))

    def test_truth_interval_oracle_agrees_with_scalar_evaluation(self):
        # The containment assertions rely on the interval oracle, so pin it to
        # the scalar comparison at every boundary and its neighbours.
        for type_name in TYPES:
            low, high = DOMAINS[type_name]
            for k in ANALYSIS_BOUNDARIES[type_name]:
                for op in OPERATORS:
                    for order in ORDERS:
                        spans = _truth_intervals(type_name, op, order, k)
                        for value in {low, high, 0, 1, 3, 4, k - 1, k, k + 1}:
                            if not low <= value <= high:
                                continue
                            inside = any(a <= value <= b for a, b in spans)
                            self.assertEqual(
                                inside, _holds(value, op, order, k),
                                (type_name, k, op, order, value))


# --------------------------------------------------------------------------
# Execution: --native and the generated C oracle agree with the semantics
# --------------------------------------------------------------------------

def _conversion_sets(result: str) -> str:
    return "".join(f'<set name="{result}.{FIELDS[target]}" value="{target}(v)"/>'
                   for target in TARGETS)


def _sentinel_sets(result: str) -> str:
    return "".join(f'<set name="{result}.{FIELDS[target]}" value="{SENTINELS[target]}"/>'
                   for target in TARGETS)


def _prints(result: str) -> str:
    return "".join(f'<print value="{result}.{FIELDS[target]}"/>' for target in TARGETS)


def _block(index: int, op: str, order: str, k: int, shape: str) -> str:
    """One conversion block for the condition ``v OP k`` in the given shape.

    ``if`` converts inside the taken branch, ``if-else`` converts in both
    branches (so the else side uses the negated test's fact), ``after``
    converts after an ``if-else`` that does not write ``v`` (the hull of both
    exits) and ``while`` converts inside a loop body under the test.
    """
    cond = _xml(_condition(op, order, k))
    result = f"r{index}"
    convert = _conversion_sets(result)
    prints = _prints(result)
    if shape == "if":
        return (f'<let name="{result}" type="Res"/>'
                f'<if test="{cond}">{convert}<else>{_sentinel_sets(result)}</else></if>'
                f'{prints}')
    if shape == "if-else":
        return (f'<let name="{result}" type="Res"/>'
                f'<if test="{cond}">{convert}<else>{convert}</else></if>{prints}')
    if shape == "after":
        return (f'<if test="{cond}"><let name="a{index}" type="u64" value="0"/>'
                f'<else><let name="a{index}" type="u64" value="1"/></else></if>'
                f'<let name="{result}" type="Res"/>{convert}{prints}')
    if shape == "while":
        return (f'<let name="{result}" type="Res"/>{_sentinel_sets(result)}'
                f'<let name="i{index}" type="u64" value="0"/>'
                f'<while test="i{index} &lt; 2" max="2">'
                f'<if test="{cond}">{convert}</if>'
                f'<set name="i{index}" value="i{index} + 1"/></while>{prints}')
    raise ValueError(shape)


def _program_source(type_name: str, shape: str, constants: tuple[int, ...]) -> str:
    values = EXECUTION_BOUNDARIES[type_name]
    blocks = []
    index = 0
    for k in constants:
        for op in OPERATORS:
            for order in ORDERS:
                blocks.append(_block(index, op, order, k, shape))
                index += 1
    stores = "".join(f'<store name="vals" index="{i}" value="{value}"/>'
                     for i, value in enumerate(values))
    loop = (f'<array name="vals" type="{type_name}" length="{len(values)}"/>{stores}'
            f'<for name="j" from="0" to="{len(values) - 1}">'
            f'<let name="v" type="{type_name}" value="vals[j]"/>'
            + "".join(blocks) + '</for>')
    return f'<program>{RESULT_STRUCT}<main>{loop}</main></program>'


def _convert(value: int, target: str) -> int:
    """The language's integer conversion: keep the low bits, reinterpret."""
    width = 32 if target.endswith("32") else 64
    bits = value & ((1 << width) - 1)
    if target.startswith("i") and bits >= 1 << (width - 1):
        bits -= 1 << width
    return bits


def _expected_output(type_name: str, shape: str, constants: tuple[int, ...]) -> bytes:
    values = EXECUTION_BOUNDARIES[type_name]
    sentinel = [str(SENTINELS[target]) for target in TARGETS]
    lines: list[str] = []
    for value in values:
        for k in constants:
            for op in OPERATORS:
                for order in ORDERS:
                    if shape in ("if", "while") and not _holds(value, op, order, k):
                        lines.extend(sentinel)
                    else:
                        lines.extend(str(_convert(value, target)) for target in TARGETS)
    return ("\n".join(lines) + "\n").encode()


def _cases():
    for type_name in TYPES:
        bounds = EXECUTION_BOUNDARIES[type_name]
        for shape in SHAPES:
            for start in range(0, len(bounds), CHUNK):
                yield type_name, shape, bounds[start:start + CHUNK]


def _run_cases(use_gcc: bool):
    """Compile, run and record every execution case once for the whole class."""
    results = []
    for type_name, shape, constants in _cases():
        context = (type_name, shape, constants)
        source = _program_source(type_name, shape, constants)
        expected = _expected_output(type_name, shape, constants)
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            executable = work / "native"
            try:
                compile_source(source).write(executable)
            except Exception as error:  # pragma: no cover - reported as failure
                raise AssertionError(f"native build failed for {context}: {error}") from error
            native = subprocess.run([str(executable)], stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=20, check=False)
            built = None
            oracle = None
            if use_gcc:
                c_source = work / "program.c"
                c_source.write_text(compile_html(source, target="linux"), encoding="utf-8")
                binary = work / "oracle"
                built = subprocess.run(
                    [GCC, "-std=c11", "-O0", "-Wall", "-Wextra", "-Werror",
                     str(c_source), "-o", str(binary)],
                    capture_output=True, text=True, timeout=60, check=False)
                if built.returncode == 0:
                    oracle = subprocess.run([str(binary)], stdin=subprocess.DEVNULL,
                                            capture_output=True, timeout=20, check=False)
        results.append((context, expected, native, built, oracle))
    return results


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class RangeConversionExecutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = _run_cases(use_gcc=GCC is not None)

    def test_native_output_matches_the_language_semantics(self):
        for context, expected, native, _, _ in self.results:
            with self.subTest(case=context):
                self.assertEqual(native.returncode, 0, (context, native.stderr))
                self.assertEqual(native.stdout, expected, context)

    @unittest.skipIf(GCC is None, "needs gcc for the C oracle")
    def test_generated_c_oracle_agrees_with_native(self):
        for context, expected, native, built, oracle in self.results:
            with self.subTest(case=context):
                self.assertEqual(built.returncode, 0, (context, built.stderr))
                self.assertEqual(oracle.returncode, 0, (context, oracle.stderr))
                self.assertEqual(oracle.stdout, expected, context)
                self.assertEqual(oracle.stdout, native.stdout, context)

    def test_cli_run_with_native_flag_matches_the_same_semantics(self):
        # The `--native` command-line path calls the same compile_source that
        # every case above uses, so one case through the CLI pins the wiring.
        source = _program_source("u64", "if", (3,))
        expected = _expected_output("u64", "if", (3,))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "case.html"
            path.write_text(source, encoding="utf-8")
            done = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "htmlk.py"), "run", str(path), "--native"],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, expected)


if __name__ == "__main__":
    unittest.main()
