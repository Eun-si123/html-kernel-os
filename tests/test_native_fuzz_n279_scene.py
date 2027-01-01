"""Round 6 fuzz scene: runtime <input>-bounded leaf loops (N2.79).

The post-#582 audit found the default fuzzer generated zero versioned loops
across 900 programs, so ``_version_bounded_loops`` was never exercised. These
tests pin the new ``scene_loop_versioning`` scene: it must reach the pass in
every program, vary the guard threshold (inclusive/exclusive, index scales,
array lengths), keep boundary ``n`` inputs around ``D * length``, stay
deterministic under a seed, and keep native <-> C parity on both the fast
copy and the slow out-of-bounds fallback.
"""
from pathlib import Path
import platform
import random
import re
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.ir import lower  # noqa: E402
from scripts import test_native_fuzz as fuzz  # noqa: E402

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"

ARRAY = re.compile(r'<array name="(lva\d+)" type="(u64|u32)" length="(\d+)"/>')
INPUT = re.compile(r'<input name="(lvn\d+)" type="(u64|u32)"/>')
WHILE = re.compile(r'<while test="(lvi\d+) (&lt;=|&lt;) (lvn\d+)">')
STORE = re.compile(r'<store name="(lva\d+)" index="([^"]+)"')


def scene_program(generator: fuzz.Generator) -> str:
    decls, functions, main = generator.scene_loop_versioning()
    return (f"<program>{''.join(decls)}{''.join(functions)}<main>"
            f'<let name="v" value="7"/>{"".join(main)}<halt/></main></program>')


def threshold_of(source: str) -> tuple[int, bool]:
    """The N2.79 guard threshold ``D * length`` (+1 for ``<``) of the scene."""
    array = ARRAY.search(source)
    while_case = WHILE.search(source)
    assert array is not None and while_case is not None, source
    name, _type, length = array.group(1), array.group(2), int(array.group(3))
    variable = while_case.group(1)
    inclusive = while_case.group(2) == "&lt;="
    tail = source[while_case.end() - len(while_case.group(0)):]
    store = next(match for match in STORE.finditer(tail)
                 if match.group(1) == name)
    index = store.group(2).strip()
    if index == variable:
        scale = 1
    elif " / " in index:
        scale = int(index.split(" / ")[1])
    else:
        scale = 1 << int(index.split(" >> ")[1])
    threshold = scale * length if inclusive else scale * length + 1
    return threshold, inclusive


class LoopVersioningSceneTests(unittest.TestCase):
    def test_scene_program_reaches_versioning_and_passes_the_checker(self):
        for seed in (20270102, 202612311, 7, 20270210):
            generator = fuzz.Generator(random.Random(seed))
            for index in range(10):
                source = scene_program(generator)
                with self.subTest(seed=seed, index=index):
                    counts = fuzz.features(source)
                    self.assertGreaterEqual(
                        counts["versioned_loops"], 1,
                        "scene did not reach _version_bounded_loops")
                    self.assertTrue(generator.input_data,
                                    "scene did not record stdin")

    def test_every_generated_program_exercises_versioning(self):
        for seed in (20270102, 202612311, 7):
            generator = fuzz.Generator(random.Random(seed))
            for index in range(10):
                source = generator.program()
                with self.subTest(seed=seed, index=index):
                    self.assertGreaterEqual(
                        fuzz.features(source)["versioned_loops"], 1)
                    self.assertTrue(generator.input_data)

    def test_scene_covers_scales_types_and_boundary_n(self):
        generator = fuzz.Generator(random.Random(20270102))
        deltas = set()
        types = set()
        scales = set()
        inclusive_seen = False
        exclusive_seen = False
        for _ in range(250):
            source = scene_program(generator)
            threshold, inclusive = threshold_of(source)
            n = int(generator.input_data.decode().strip())
            deltas.add(n - threshold)
            types.add(INPUT.search(source).group(2))
            index = STORE.search(source[source.index("<while"):]).group(2)
            if " / " in index:
                scales.add(int(index.split(" / ")[1]))
            elif " >> " in index:
                scales.add(1 << int(index.split(" >> ")[1]))
            else:
                scales.add(1)
            inclusive_seen |= inclusive
            exclusive_seen |= not inclusive
        for delta in (-1, 0, 1):
            self.assertIn(delta, deltas, f"n = threshold{delta:+d} never generated")
        self.assertEqual(types, {"u64", "u32"})
        self.assertTrue(inclusive_seen and exclusive_seen)
        self.assertGreater(len(scales), 3, f"index scales too narrow: {scales}")

    def test_scene_is_deterministic_under_the_seed(self):
        first = fuzz.Generator(random.Random(20270202))
        second = fuzz.Generator(random.Random(20270202))
        for _ in range(5):
            a = first.program()
            b = second.program()
            self.assertEqual(a, b)
            self.assertEqual(first.input_data, second.input_data)

    @unittest.skipUnless(HOST and shutil.which("gcc"), "requires x86-64 Linux and GCC")
    def test_scene_matches_the_c_backend_on_fast_and_faulting_inputs(self):
        generator = fuzz.Generator(random.Random(20270102))
        codes = set()
        with tempfile.TemporaryDirectory(prefix="htmlk-fuzz-test-") as directory:
            work = Path(directory)
            for index in range(16):
                source = scene_program(generator)
                native, reference = fuzz.build_and_run(source, work,
                                                       generator.input_data)
                with self.subTest(index=index):
                    self.assertEqual(native, reference, source)
                    codes.add(native[0])
                    if native[0] == 66:
                        self.assertIn(b"HTMLK_ARRAY_BOUNDS", native[2])
        self.assertIn(0, codes, "no fast-path input was executed")
        self.assertIn(66, codes, "no slow-path out-of-bounds input was executed")

    @unittest.skipUnless(HOST and shutil.which("gcc"), "requires x86-64 Linux and GCC")
    def test_generated_programs_with_the_scene_match_the_c_backend(self):
        generator = fuzz.Generator(random.Random(20270202))
        with tempfile.TemporaryDirectory(prefix="htmlk-fuzz-test-") as directory:
            work = Path(directory)
            for index in range(6):
                source = generator.program()
                native, reference = fuzz.build_and_run(source, work,
                                                       generator.input_data)
                with self.subTest(index=index):
                    self.assertEqual(native, reference, source)


if __name__ == "__main__":
    unittest.main()
