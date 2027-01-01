"""Regression tests for the native differential fuzz generator's scoping.

The generator used to hand one ``names`` list to nested loop and branch
bodies, so a <let> declared inside a block stayed visible to sibling
statements after the block and the checker rejected roughly a quarter of all
generated programs. Typed u32/i32 <let> names were also reused within a
scope, and the unguarded division arm used literal-zero divisors that the
checker rejects at compile time, so the runtime fault-parity path was rarely
reached. These tests pin the scoping, naming and zero-divisor behaviour.
"""
from pathlib import Path
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from compiler.ir import ConvertIR, Type, lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402
from scripts import test_native_fuzz as fuzz  # noqa: E402
from test_typed_ir import _Interpreter  # noqa: E402  (reference IR evaluator)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
AUDIT_SEEDS = (202612301, 202612302, 202612303)
GENERATED_LET = re.compile(r'<let name="((?:t|c)\d+)"')
FAULT_DIVISOR = re.compile(r"[/%] \((?:v|w|t\d+) - (?:v|w|t\d+)\)")
SCENE_KINDS = ("struct", "array", "bytes", "switch", "six", "signed", "bool",
               "narrowing", "control")
REQUIRED_COVERAGE = (
    "struct_defs", "struct_locals", "struct_copies", "struct_reads", "struct_writes",
    "struct_arrays", "struct_compares", "struct_param_functions", "struct_return_functions",
    "struct_param_calls", "struct_return_calls",
    "arrays", "array_loads", "array_stores", "array_ref_functions", "array_ref_calls",
    "bytes_buffers", "bytes_stores", "bytes_prints", "bytes_ref_functions", "bytes_ref_calls",
    "switches", "switch_cases", "switch_defaults", "switch_negative_cases",
    "switch_call_subjects",
    "six_param_functions", "six_arg_calls",
    "signed_boundary_literals", "signed_negations", "signed_division_ops",
    "bool_lets", "bool_sets", "bool_logic", "bool_not", "bool_compares",
    "bool_param_functions", "bool_return_functions", "bool_param_calls", "bool_return_calls",
    "narrowing_conversions", "widening_conversions", "narrowing_in_branches",
    "narrowing_after_branches",
    "elseif_chains", "elseif_links", "break_statements", "continue_statements",
    "loop_returns", "elseif_return_arms", "switch_in_loops",
    "case_break_arms", "case_continue_arms",
    "guard_call_tests", "guard_short_circuit_tests", "guard_struct_temps",
    "narrowing_control_merges",
)
CHAIN = re.compile(r"</if>(?:<elseif [^>]*>.*?</elseif>)+")


def scene_program(generator: fuzz.Generator, kind: str) -> str:
    decls, functions, main = getattr(generator, f"scene_{kind}")()
    body = "".join(main)
    return (f"<program>{''.join(decls)}{''.join(functions)}<main>"
            f'<let name="v" value="7"/>{body}<halt/></main></program>')


class GeneratorScopeTests(unittest.TestCase):
    def test_nested_blocks_do_not_mutate_the_outer_name_list(self):
        generator = fuzz.Generator(random.Random(202612301))
        outer = ["v", "w"]
        for kind in ("branch", "loop"):
            inner_lets = 0
            for _ in range(200):
                before = list(outer)
                if kind == "branch":
                    text = generator.branch(outer, 1)
                else:
                    text = generator.loop(outer, 1)
                self.assertEqual(outer, before,
                                 f"{kind} leaked a <let> into the outer name list")
                inner_lets += text.count('<let name="t')
            self.assertGreater(inner_lets, 0,
                               f"{kind} never generated a <let> in its body")

    def test_generated_let_names_are_unique_within_a_program(self):
        for seed in AUDIT_SEEDS:
            generator = fuzz.Generator(random.Random(seed))
            total = 0
            for index in range(50):
                names = GENERATED_LET.findall(generator.program())
                total += len(names)
                with self.subTest(seed=seed, index=index):
                    self.assertEqual(len(names), len(set(names)))
            self.assertGreater(total, 0, f"seed {seed} generated no local lets")

    def test_audit_seed_programs_pass_the_checker(self):
        for seed in AUDIT_SEEDS:
            generator = fuzz.Generator(random.Random(seed))
            for index in range(120):
                source = generator.program()
                with self.subTest(seed=seed, index=index):
                    try:
                        lower(source, target="linux")
                    except CompileError as error:
                        self.fail(f"seed {seed} case {index} was rejected by the "
                                  f"checker: {error}\n{source}")

    def test_fault_arm_uses_a_variable_zero_divisor(self):
        generator = fuzz.Generator(random.Random(7))
        self.assertIn(generator.zero_divisor(["v", "w"]), ("(v - v)", "(w - w)"))

    def test_generator_emits_fault_arms(self):
        generator = fuzz.Generator(random.Random(202612301))
        matches = sum(len(FAULT_DIVISOR.findall(generator.program()))
                      for _ in range(100))
        self.assertGreater(matches, 0, "no unguarded zero-divisor arm was generated")

    @unittest.skipUnless(HOST and shutil.which("gcc"), "requires x86-64 Linux and GCC")
    def test_zero_divisor_faults_at_runtime_on_both_backends(self):
        generator = fuzz.Generator(random.Random(7))
        divisor = generator.zero_divisor(["v"])
        source = (f'<program><main><let name="v" value="5"/>'
                  f'<print value="v / {divisor}"/><halt/></main></program>')
        with tempfile.TemporaryDirectory(prefix="htmlk-fuzz-test-") as directory:
            native, reference = fuzz.build_and_run(source, Path(directory))
        self.assertEqual(native, reference)
        self.assertEqual(native[0], 65)
        self.assertIn(b"HTMLK_DIVIDE_BY_ZERO", native[2])


class Round2SceneTests(unittest.TestCase):
    def test_every_scene_program_passes_the_checker(self):
        for kind in SCENE_KINDS:
            generator = fuzz.Generator(random.Random(202612311))
            for index in range(12):
                source = scene_program(generator, kind)
                with self.subTest(kind=kind, index=index):
                    try:
                        lower(source, target="linux")
                    except CompileError as error:
                        self.fail(f"scene {kind} case {index} was rejected: {error}\n{source}")

    def test_scenes_exercise_every_round2_feature(self):
        generator = fuzz.Generator(random.Random(202612311))
        totals = {key: 0 for key in REQUIRED_COVERAGE}
        for index in range(80):
            source = generator.program()
            with self.subTest(index=index):
                ir = lower(source, target="linux")
            counts = fuzz.coverage(ir, source)
            for key in totals:
                totals[key] += counts[key]
        missing = [key for key, value in totals.items() if value == 0]
        self.assertEqual(missing, [], f"Round 2 features never generated: {missing}")

    def test_generated_main_scope_let_names_are_unique(self):
        # 202612335 generated sx33 twice before scene_six's struct local was
        # renamed off the "sx" prefix (scene_signed owns "sx3" + uid).
        for seed in (202612311, 202612335, 7):
            generator = fuzz.Generator(random.Random(seed))
            for index in range(60):
                source = generator.program()
                main = source[source.index("<main>") + 6:source.index("</main>")]
                names = re.findall(r'<let name="([^"]+)"', main)
                with self.subTest(seed=seed, index=index):
                    self.assertEqual(len(names), len(set(names)),
                                     f"duplicate main-scope <let>: {source}")

    def test_generated_programs_compile_on_the_native_backend(self):
        # Guards against constructs the direct backend cannot lower yet.
        generator = fuzz.Generator(random.Random(202612311))
        for index in range(40):
            source = generator.program()
            with self.subTest(index=index):
                try:
                    fuzz.compile_source(source)
                except CompileError as error:
                    self.fail(f"case {index} was rejected: {error}\n{source}")

    def test_bool_field_structs_are_compared(self):
        # PR #471 fixed bool-slot whole-struct ==/!= on the native backend, so
        # scene_struct compares bool-field structs again (both == and !=, plus
        # a copy that differs only in its bool slot).
        generator = fuzz.Generator(random.Random(202612311))
        bool_compared = numeric_compared = 0
        for index in range(60):
            decls, _functions, main = generator.scene_struct()
            text = "".join(decls)
            body = "".join(main)
            has_compare = re.search(
                r'<if test="(?:sp\w+|sq\w+|sa\w*\[\d+\]) (?:==|!=) ', body)
            with self.subTest(index=index):
                if 'type="bool"' in text:
                    self.assertIsNotNone(
                        has_compare,
                        "bool-field struct equality was not generated")
                    self.assertIn(' != ', body)
                    self.assertIn(' == ', body)
                    bool_compared += 1
                elif has_compare:
                    numeric_compared += 1
        self.assertGreater(bool_compared, 0,
                           "bool-field structs were never compared")
        self.assertGreater(numeric_compared, 0, "numeric structs were never compared")

    @unittest.skipUnless(HOST and shutil.which("gcc"), "requires x86-64 Linux and GCC")
    def test_round2_programs_match_the_c_backend(self):
        generator = fuzz.Generator(random.Random(202612311))
        with tempfile.TemporaryDirectory(prefix="htmlk-fuzz-test-") as directory:
            work = Path(directory)
            for index in range(4):
                source = generator.program()
                with self.subTest(index=index):
                    native, reference = fuzz.build_and_run(source, work)
                    self.assertEqual(native, reference, f"mismatch\n{source}")


class Round4NarrowingSceneTests(unittest.TestCase):
    """scene_narrowing must cover every 64<->32 cast direction at the edges."""

    def narrowing_programs(self, seed, count):
        generator = fuzz.Generator(random.Random(seed))
        return [scene_program(generator, "narrowing") for _ in range(count)]

    def test_narrowing_scene_emits_every_cast_direction(self):
        # #478 was a u64 -> u32 truncation dropped after a comparison fact;
        # the scene must generate all four explicit cast pairs, including the
        # signed ones and the widening pairs that trust u32 canonical form.
        pairs = set()
        for source in self.narrowing_programs(202612334, 20):
            ir = lower(source, target="linux")
            for expr in ir.expressions():
                if isinstance(expr, ConvertIR):
                    pairs.add((expr.source_type, expr.type))
        self.assertTrue({(Type.U64, Type.U32), (Type.I64, Type.I32),
                         (Type.U32, Type.U64), (Type.I32, Type.I64)} <= pairs,
                        f"missing cast directions: {pairs}")

    def test_narrowing_scene_uses_edge_values_and_every_branch_form(self):
        text = "".join(self.narrowing_programs(202612334, 30))
        for needle in ("4294967296", "2147483648",
                       "i64(-4294967296)", "i32(-2147483648)"):
            self.assertTrue(needle in text, f"edge value {needle} never generated")
        # Comparisons above 2**32 and at 2**31, with if, if/else, while, for
        # and switch (the forms whose range facts are merged).
        for needle in ("&gt; 4294967296", "&gt;= u32(2147483648)",
                       "<while ", "<else>", "<for ", "<switch "):
            self.assertTrue(needle in text, f"{needle!r} never generated")

    def test_narrowing_scene_counts_branches_and_after_merge_casts(self):
        totals = {"narrowing_conversions": 0, "widening_conversions": 0,
                  "narrowing_in_branches": 0, "narrowing_after_branches": 0}
        for source in self.narrowing_programs(202612334, 20):
            counts = fuzz.coverage(lower(source, target="linux"), source)
            for key in totals:
                totals[key] += counts[key]
        for key, value in totals.items():
            self.assertGreater(value, 0, f"{key} was never generated")

    @unittest.skipUnless(HOST and shutil.which("gcc"), "requires x86-64 Linux and GCC")
    def test_narrowing_programs_match_the_c_backend(self):
        generator = fuzz.Generator(random.Random(202612334))
        with tempfile.TemporaryDirectory(prefix="htmlk-fuzz-test-") as directory:
            work = Path(directory)
            for index in range(4):
                source = scene_program(generator, "narrowing")
                with self.subTest(index=index):
                    native, reference = fuzz.build_and_run(source, work)
                    self.assertEqual(native, reference, f"mismatch\n{source}")


class Round5ControlFlowSceneTests(unittest.TestCase):
    """scene_control must reach <elseif> chains and nested break/continue."""

    def control_programs(self, seed, count):
        generator = fuzz.Generator(random.Random(seed))
        return [scene_program(generator, "control") for _ in range(count)]

    def test_control_scene_emits_two_to_four_branch_chains(self):
        text = "".join(self.control_programs(202612334, 30))
        chains = CHAIN.findall(text)
        self.assertGreater(len(chains), 0, "no <elseif> chain was generated")
        links = [chain.count("<elseif ") for chain in chains]
        self.assertGreaterEqual(min(links), 1)
        self.assertLessEqual(max(links), 3)
        self.assertTrue(any(count >= 2 for count in links),
                        "no chain had two or more <elseif> links")
        self.assertIn("<else>", text)

    def test_control_scene_keeps_loop_control_inside_loops_and_last_in_branch(self):
        for source in self.control_programs(202612334, 20):
            roots = fuzz.parse_elements(source)
            self.assertEqual([root.tag for root in roots], ["program"])
            seen = {"break": 0, "continue": 0}

            def walk(element, ancestors):
                for index, child in enumerate(element.children):
                    if child.tag in seen:
                        seen[child.tag] += 1
                        self.assertTrue(
                            {"repeat", "while"} & set(ancestors + [element.tag]),
                            f"<{child.tag}> is not inside <repeat>/<while>")
                        self.assertEqual(
                            index, len(element.children) - 1,
                            f"<{child.tag}> is not the last statement of "
                            f"<{element.tag}>")
                    walk(child, ancestors + [element.tag])

            for root in roots:
                walk(root, [])
            self.assertGreater(seen["break"], 0, "<break/> was never generated")
            self.assertGreater(seen["continue"], 0, "<continue/> was never generated")

    def test_control_scene_uses_boundary_loop_counts(self):
        text = "".join(self.control_programs(202612334, 60))
        for needle in ('times="0"', 'times="1"', 'times="2"', 'max="1"', 'max="2"'):
            self.assertTrue(needle in text, f"loop boundary {needle} never generated")

    def test_control_scene_counts_chains_and_loop_control(self):
        totals = {"elseif_chains": 0, "elseif_links": 0,
                  "break_statements": 0, "continue_statements": 0}
        for source in self.control_programs(202612334, 20):
            counts = fuzz.coverage(lower(source, target="linux"), source)
            for key in totals:
                totals[key] += counts[key]
        for key, value in totals.items():
            self.assertGreater(value, 0, f"{key} was never generated")

    def test_control_scene_counts_round5_expansion_counters(self):
        totals = {"loop_returns": 0, "elseif_return_arms": 0,
                  "switch_in_loops": 0, "case_break_arms": 0,
                  "case_continue_arms": 0, "guard_call_tests": 0,
                  "guard_short_circuit_tests": 0, "guard_struct_temps": 0,
                  "narrowing_control_merges": 0}
        for source in self.control_programs(202612334, 20):
            counts = fuzz.coverage(lower(source, target="linux"), source)
            for key in totals:
                totals[key] += counts[key]
        for key, value in totals.items():
            self.assertGreater(value, 0, f"{key} was never generated")

    def test_control_scene_reaches_round5_blind_spot_shapes(self):
        programs = self.control_programs(202612334, 20)
        seen = {"loop_return": 0, "elseif_return": 0, "switch_in_loop": 0,
                "case_break": 0, "case_continue": 0}
        for source in programs:
            roots = fuzz.parse_elements(source)
            self.assertEqual([root.tag for root in roots], ["program"])

            def walk(element, ancestors):
                for index, child in enumerate(element.children):
                    if (child.tag in ("break", "continue")
                            and element.tag in ("case", "default")):
                        self.assertEqual(
                            index, len(element.children) - 1,
                            "case-arm break/continue is not the arm's last statement")
                        seen["case_" + child.tag] += 1
                    walk(child, ancestors + [element.tag])
                if element.tag == "return":
                    if {"while", "repeat", "for"} & set(ancestors):
                        self.assertIn("function", ancestors,
                                      "a <return> inside a loop escaped its function")
                        seen["loop_return"] += 1
                    if ancestors and ancestors[-1] == "elseif":
                        self.assertIn("function", ancestors,
                                      "an <elseif> return was counted outside a function")
                        seen["elseif_return"] += 1
                if (element.tag == "switch"
                        and {"while", "repeat", "for"} & set(ancestors)):
                    seen["switch_in_loop"] += 1

            for root in roots:
                walk(root, [])
        for key, value in seen.items():
            self.assertGreater(value, 0, f"{key} shape was never generated")

    def test_control_scene_expansion_passes_checker_across_seeds(self):
        for seed in (202612334, 202612311, 7, 20270102):
            generator = fuzz.Generator(random.Random(seed))
            for index in range(25):
                source = scene_program(generator, "control")
                with self.subTest(seed=seed, index=index):
                    try:
                        ir = lower(source, target="linux")
                    except CompileError as error:
                        self.fail(f"seed {seed} case {index} was rejected: {error}\n{source}")
                    counts = fuzz.coverage(ir, source)
                    for key in ("loop_returns", "elseif_return_arms",
                                "switch_in_loops", "case_break_arms",
                                "case_continue_arms", "guard_call_tests",
                                "guard_short_circuit_tests", "guard_struct_temps",
                                "narrowing_control_merges"):
                        self.assertGreater(counts[key], 0, f"{key} missing in case {index}")
                    tests = re.findall(r'test="([^"]*)"', source)
                    self.assertTrue(
                        any(re.search(r"\b(?:cfb|cfq)\d+\(", test)
                            and (" and " in test or " or " in test) for test in tests),
                        f"no array-mutating helper under a short-circuit guard in case {index}")

    @unittest.skipUnless(HOST, "requires x86-64 Linux to execute the native image")
    def test_control_programs_match_the_ir_interpreter(self):
        generator = fuzz.Generator(random.Random(202612334))
        with tempfile.TemporaryDirectory(prefix="htmlk-fuzz-test-") as directory:
            work = Path(directory)
            for index in range(8):
                source = scene_program(generator, "control")
                with self.subTest(index=index):
                    expected = _Interpreter(lower(source, target="linux")).run()
                    image = work / f"case{index}"
                    fuzz.compile_source(source).write(image)
                    done = subprocess.run([str(image)], stdin=subprocess.DEVNULL,
                                          capture_output=True, timeout=20, check=False)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertEqual(done.stdout.decode(), expected,
                                     f"native output differs from the IR\n{source}")

    @unittest.skipUnless(HOST and shutil.which("gcc"), "requires x86-64 Linux and GCC")
    def test_control_programs_match_the_c_backend(self):
        generator = fuzz.Generator(random.Random(202612334))
        with tempfile.TemporaryDirectory(prefix="htmlk-fuzz-test-") as directory:
            work = Path(directory)
            for index in range(4):
                source = scene_program(generator, "control")
                with self.subTest(index=index):
                    native, reference = fuzz.build_and_run(source, work)
                    self.assertEqual(native, reference, f"mismatch\n{source}")


if __name__ == "__main__":
    unittest.main()
