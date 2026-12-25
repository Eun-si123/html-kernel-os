"""u64 integer math helpers in ``examples/stdlib/math.html`` executed on both backends.

The module is an ordinary HTMLK function fragment, not a second language. Its
exports are plain scalar ``u64`` functions whose loops run at most 64 times,
so every target accepts them without a Linux reference parameter:

  * ``gcd_u64`` -- greatest common divisor by Euclidean steps, two steps per
    loop pass so the 64-pass cap covers the 91 steps a u64 pair can need;
    ``gcd(0, 0)`` is 0 and ``gcd(a, 0)`` is a;
  * ``lcm_u64`` -- least common multiple, dividing before multiplying, and
    returning 0 when either operand is 0 or the true answer does not fit u64;
  * ``isqrt_u64`` -- floor square root (there is no float), built one root
    bit at a time; every candidate is at most 2^32 - 1, whose square fits u64;
  * ``mul_mod_u64`` -- ``(a * b) mod m`` by Russian-peasant doubling without
    forming the product; ``m`` must not be 0.

``examples/stdlib/math-app.html`` is the runnable driver: it reads ``x``,
``a``, ``b`` and ``m`` from stdin and prints the deterministic results. Every
case below is checked against an independent Python oracle, and the direct
x86-64 backend (N2) is compared byte-for-byte (stdout, stderr, exit status)
with output built by host gcc from the generated C when gcc is available.
"""
from __future__ import annotations

import json
import math
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, modules, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402

STDLIB = ROOT / "examples/stdlib"
MODULE = STDLIB / "math.html"
DEMO = STDLIB / "math-app.html"
NUMERIC = STDLIB / "numeric.html"
BITS64 = STDLIB / "bits64.html"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
INPUT_EOF = b"HTMLK_INPUT_ERROR: EOF\n"
INPUT_INVALID = b"HTMLK_INPUT_ERROR: INVALID_TOKEN\n"
INPUT_RANGE = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
DIVIDE_ZERO = b"HTMLK_DIVIDE_BY_ZERO\n"
MASK64 = (1 << 64) - 1
BIT63 = 1 << 63
#: Consecutive Fibonacci numbers whose Euclidean chain takes the 91 steps that
#: are the u64 maximum (Lamé's bound); the 64-pass, two-step loop must finish.
FIB_93 = 12200160415121876738
FIB_92 = 7540113804746346429

EXPECTED_EXPORTS = [
    "gcd_u64",
    "lcm_u64",
    "isqrt_u64",
    "mul_mod_u64",
]

#: Representative call spelling for every export, kept next to the tests that
#: execute each one so a new export cannot quietly go untested.
COVERED_CALLS = [
    "gcd_u64(1071, 462)",
    "lcm_u64(1071, 462)",
    "isqrt_u64(1000000)",
    "mul_mod_u64(3, 5, 7)",
]

#: Ring3 allows at most eight bounded report events per program.
RING3_REPORTS = 8


def module_text() -> str:
    return MODULE.read_text(encoding="utf-8")


def exports(text: str) -> list[str]:
    """The function names a module fragment exports, in document order."""
    return re.findall(r'<function name="([A-Za-z_][A-Za-z_0-9]*)"', text)


# --- independent Python oracles derived from the library's stated contract ---

def oracle_gcd(a: int, b: int) -> int:
    return math.gcd(a, b)


def oracle_lcm(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    q = a // math.gcd(a, b)
    if q > MASK64 // b:
        return 0
    return q * b


def oracle_isqrt(x: int) -> int:
    return math.isqrt(x)


def oracle_mul_mod(a: int, b: int, m: int) -> int:
    return (a * b) % m


def euclid_steps(a: int, b: int) -> int:
    steps = 0
    while b:
        a, b = b, a % b
        steps += 1
    return steps


# --- execution helpers -------------------------------------------------------

def run_native(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def run_c(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def result_of(process: subprocess.CompletedProcess) -> tuple[int, bytes, bytes]:
    return process.returncode, process.stdout, process.stderr


def write_app(directory: Path, body: str, *extra_modules: Path) -> Path:
    """A program next to a copy of the modules it imports."""
    for module in (MODULE, *extra_modules):
        shutil.copyfile(module, directory / module.name)
    path = directory / "app.html"
    path.write_text(
        '<program>\n'
        f'  <import path="./{MODULE.name}"/>\n'
        + "".join(f'  <import path="./{extra.name}"/>\n'
                  for extra in extra_modules) +
        '  <main>\n'
        f'{body}\n'
        '    <halt/>\n'
        '  </main>\n'
        '</program>\n',
        encoding="utf-8")
    return path


def compose(path: Path) -> str:
    return modules.prepare(path.read_text(encoding="utf-8"), path=str(path)).text


def source_for(body: str) -> str:
    with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-math-src-") as directory:
        return compose(write_app(Path(directory), body))


def demo_source() -> str:
    return compose(DEMO)


def unicorn_available() -> bool:
    try:
        import unicorn  # noqa: F401
    except ImportError:
        return False
    return True


#: Runs in a fresh interpreter: one Unicorn instance per case, released before
#: the next one reserves its translator buffer.
RING3_RUNNER = '''
import gc, json, pathlib, sys
sys.path.insert(0, __ROOT__)
sys.path.insert(0, __SCRIPTS__)
from compiler import native_x86
from test_browser_hkex_cpu import run
cases = json.loads(pathlib.Path(sys.argv[1]).read_text())
status = 0
for case in cases:
    image = native_x86.compile_user_source(case["source"])
    state = run(image.image)
    gc.collect()
    reports = [str(value) for value, _signed in state["reports"]]
    texts = [payload.decode("latin-1") for payload in state["texts"]]
    if state["fault"] is not None or state["exit"] != 0:
        print("FAULT", case["name"], state["fault"], state["exit"])
        status = 1
    elif reports != case["reports"] or texts != case["texts"]:
        print("MISMATCH", case["name"], reports, texts,
              case["reports"], case["texts"])
        status = 1
    else:
        print("PASS", case["name"])
raise SystemExit(status)
'''.replace("__ROOT__", repr(str(ROOT))).replace(
    "__SCRIPTS__", repr(str(ROOT / "scripts")))


def run_ring3(cases: list[dict]) -> subprocess.CompletedProcess:
    """Execute every case as a Ring3 HKEX in one fresh interpreter."""
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        script = work / "ring3.py"
        script.write_text(RING3_RUNNER, encoding="utf-8")
        payload = work / "cases.json"
        payload.write_text(json.dumps(cases), encoding="utf-8")
        return subprocess.run([sys.executable, str(script), str(payload)],
                              cwd=ROOT, capture_output=True, text=True,
                              timeout=600)


class PairMixin:
    """Run one source on N2 and, when gcc exists, on the generated-C oracle."""

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"", stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-math-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            self.assertEqual(result_of(native), (code, stdout, stderr))
            if GCC:
                oracle = run_c(source, work, stdin)
                self.assertEqual(result_of(oracle), result_of(native))


class ModuleShapeTests(unittest.TestCase):
    """A module is a pure HTMLK function fragment and nothing more."""

    def test_the_module_is_a_pure_function_fragment_accepted_for_every_target(self):
        text = module_text()
        self.assertTrue(modules.scan(text).fragment)
        self.assertEqual(modules.scan(text).imports, ())
        for target in ("linux", "kernel", "user"):
            with self.subTest(target=target):
                checked = diagnostics.check(text, target=target,
                                            file=str(MODULE))
                self.assertTrue(checked["ok"], checked["diagnostics"])
                self.assertEqual(checked.get("kind"), "module")

    def test_exports_are_plain_typed_functions_each_with_a_case(self):
        names = exports(module_text())
        self.assertEqual(names, EXPECTED_EXPORTS)
        self.assertEqual(len(names), len(set(names)))
        covered = " ".join(COVERED_CALLS)
        for name in names:
            with self.subTest(function=name):
                self.assertRegex(name, r"^[a-z][a-z0-9_]*$")
                self.assertIn(name + "(", covered)

    def test_the_worst_case_gcd_pair_really_takes_91_euclidean_steps(self):
        # The module's two-steps-per-pass loop rests on this bound: 64 passes
        # are 128 steps, and the u64 maximum is 91 (a 92-step pair starts at
        # F(94) = 19740274219868223167, above 2^64 - 1). If this assertion
        # changes, the loop cap comment in math.html is stale.
        self.assertEqual(euclid_steps(FIB_93, FIB_92), 91)
        self.assertLessEqual(FIB_93, MASK64)
        self.assertEqual(math.gcd(FIB_93, FIB_92), 1)

    def test_generated_c_keeps_the_u64_signatures(self):
        emitted = compile_html(demo_source(), target="linux")
        for signature in (
                "uint64_t htmlk_fn_gcd_u64(uint64_t htmlk_v_a, "
                "uint64_t htmlk_v_b) {",
                "uint64_t htmlk_fn_lcm_u64(uint64_t htmlk_v_a, "
                "uint64_t htmlk_v_b) {",
                "uint64_t htmlk_fn_isqrt_u64(uint64_t htmlk_v_x) {",
                "uint64_t htmlk_fn_mul_mod_u64(uint64_t htmlk_v_a, "
                "uint64_t htmlk_v_b, uint64_t htmlk_v_m) {"):
            with self.subTest(signature=signature):
                self.assertIn(signature, emitted)


class EveryTargetTests(unittest.TestCase):
    """The pure scalar module compiles for Linux, Ring3 and the kernel."""

    SOURCE_BODY = (
        '    <print value="gcd_u64(1071, 462)"/>\n'
        '    <print value="lcm_u64(1071, 462)"/>\n'
        '    <print value="isqrt_u64(1000000)"/>\n'
        '    <print value="mul_mod_u64(18446744073709551615, '
        '18446744073709551615, 1000000007)"/>'
    )

    def program(self, targets: tuple[str, ...]) -> str:
        source = source_for(self.SOURCE_BODY)
        if "kernel" not in targets:
            return source
        return (source.replace('<program>', '<kernel arch="x86_64">', 1)
                .replace('</program>', '</kernel>', 1)
                .replace('<main>', '<onboot>', 1)
                .replace('</main>', '</onboot>', 1))

    def test_generated_c_is_emitted_for_linux_and_ring3(self):
        source = self.program(("linux", "user"))
        for target in ("linux", "user"):
            with self.subTest(target=target):
                emitted = compile_html(source, target=target)
                self.assertIn("htmlk_fn_gcd_u64", emitted)
                self.assertIn("htmlk_fn_lcm_u64", emitted)
                self.assertIn("htmlk_fn_isqrt_u64", emitted)
                self.assertIn("htmlk_fn_mul_mod_u64", emitted)

    def test_the_direct_kernel_object_is_an_elf_that_defines_kernel_main(self):
        kernel = self.program(("kernel",))
        image = native_x86.compile_kernel_source(kernel)
        self.assertEqual(image.obj[:4], b"\x7fELF")
        self.assertEqual(image.entry_symbol, "kernel_main")

    def test_every_case_runs_as_ring3_hkex_on_the_kernel_page_layout(self):
        if not unicorn_available():
            self.skipTest("unicorn is not installed")
        calls, expected = RING3_CASES
        cases: list[dict] = []
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for index in range(0, len(calls), RING3_REPORTS):
                chunk = calls[index:index + RING3_REPORTS]
                name = f"chunk{index // RING3_REPORTS}"
                folder = work / name
                folder.mkdir()
                body = "\n".join(f'    <print value="{call}"/>' for call in chunk)
                path = write_app(folder, body)
                cases.append({
                    "name": name,
                    "source": compose(path),
                    "reports": expected[index:index + RING3_REPORTS],
                    "texts": [],
                })
            done = run_ring3(cases)
        self.assertEqual(done.returncode, 0,
                         (done.stdout[-2000:], done.stderr[-2000:]))
        for case in cases:
            self.assertIn(f"PASS {case['name']}", done.stdout)


class CoexistenceTests(unittest.TestCase, PairMixin):
    """math.html imports beside numeric.html and bits64.html without a clash."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_importing_the_three_scalar_modules_together_keeps_every_name(self):
        lines = [
            '    <print value="gcd_u64(1071, 462)"/>',
            '    <print value="lcm_u64(1071, 462)"/>',
            '    <print value="isqrt_u64(1000000)"/>',
            '    <print value="mul_mod_u64(7, 9, 10)"/>',
            '    <print value="min_u(3, 7)"/>',
            '    <print value="next_pow2(100)"/>',
            '    <print value="next_pow2_u64(100)"/>',
            '    <print value="popcount_u64(255)"/>',
        ]
        expected = b"21\n23562\n1000\n3\n3\n128\n128\n8\n"
        with tempfile.TemporaryDirectory(prefix="htmlk-stdlib-math-src-") as directory:
            path = write_app(Path(directory), "\n".join(lines), NUMERIC, BITS64)
            source = compose(path)
        self.check_both(source, stdout=expected)


def _pair_calls(fn: str, oracle, pairs: list[tuple[int, int]]
                ) -> list[tuple[str, str]]:
    return [(f"{fn}({a}, {b})", str(oracle(a, b))) for a, b in pairs]


GCD_PAIRS = [
    (0, 0), (0, 1), (1, 0), (0, 5), (5, 0), (0, MASK64), (MASK64, 0),
    (1, 1), (1, MASK64), (MASK64, 1), (5, 5), (MASK64, MASK64),
    (BIT63, BIT63), (1071, 462), (462, 1071), (12, 18), (48, 18),
    (MASK64, MASK64 - 1), (MASK64 - 1, MASK64), (MASK64, BIT63),
    (BIT63, 1 << 32), (1 << 32, 1 << 32), (BIT63 + (1 << 32), 1 << 32),
    (0xDEADBEEF, 0xCAFEBABE), (0xFFFFFFFF, 0xFFFFFFFE),
    (2 * 3 * 5 * 7 * 11 * 13 * 17 * 19 * 23, 3 * 5 * 7 * 29 * 31),
    (FIB_93, FIB_92), (FIB_92, FIB_93), (FIB_92, FIB_93 - FIB_92),
    (FIB_93 - 1, FIB_92 - 1), (FIB_93, FIB_92 - 1),
    (90000000009 * 7, 90000000009 * 3), (12345678901234567890,
                                          9876543210987654321),
]

LCM_PAIRS = [
    (0, 0), (0, 5), (5, 0), (1, 1), (1, MASK64), (MASK64, 1),
    (1071, 462), (462, 1071), (21, 6), (4, 6), (7, 7),
    (MASK64, MASK64), (BIT63, BIT63), (BIT63, 1), (BIT63, 2),
    (4294967296, 4294967295),      # 2^64 - 2^32, the largest such product fits
    (4294967296, 4294967297),      # one above: the true lcm exceeds u64
    (MASK64, MASK64 - 1), (MASK64, 2), (MASK64 - 1, 2),
    (FIB_93, FIB_92), (1 << 32, 1), (12345678901234567890,
                                      9876543210987654321),
]


def isqrt_values() -> list[int]:
    values = [0, 1, 2, 3, 4, 5, 8, 9, 10, 15, 16, 17, 24, 25, 26,
              35, 36, 48, 49, 50, 63, 64, 65, 99, 100, 101,
              255, 256, 257, 65535, 65536, 65537,
              BIT63 - 1, BIT63, BIT63 + 1, MASK64 - 1, MASK64]
    for r in (1, 2, 3, 10, 255, 256, 1000, 65535, 65536, 100000,
              1 << 31, (1 << 32) - 2, (1 << 32) - 1):
        for delta in (-1, 0, 1):
            value = r * r + delta
            if 0 <= value <= MASK64:
                values.append(value)
    return sorted(set(values))


MUL_MOD_TRIPLES = [
    (0, 0, 1), (0, 5, 7), (5, 0, 7), (5, 7, 1), (MASK64, MASK64, 1),
    (1, 1, MASK64), (3, 5, 7), (10, 10, 12), (7, 9, 10),
    (MASK64, MASK64, MASK64), (MASK64, MASK64, MASK64 - 1),
    (MASK64, MASK64, 1000000007), (MASK64, MASK64 - 1, 1000000007),
    (MASK64, 2, MASK64), (BIT63, 2, MASK64), (BIT63, 2, BIT63),
    (MASK64, MASK64, BIT63), (MASK64 - 1, MASK64 - 1, MASK64),
    (MASK64 - 1, MASK64 - 1, MASK64 - 1), (MASK64, MASK64, 2),
    (1000000006, 1000000006, 1000000007),
    (MASK64, MASK64, MASK64 - 2), (BIT63 + 1, BIT63 + 1, BIT63 - 1),
    (12345678901234567890, 9876543210987654321, 1000000007),
    (12345678901234567890, 9876543210987654321, MASK64),
    (2 * 3 * 5 * 7 * 11 * 13 * 17, 19 * 23 * 29 * 31 * 37, 998244353),
    (0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFB),
]


class GcdTests(unittest.TestCase, PairMixin):
    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_gcd_matches_the_oracle_including_the_worst_case_fibonacci_pair(self):
        cases = _pair_calls("gcd_u64", oracle_gcd, GCD_PAIRS)
        lines = [f'    <print value="{call}"/>' for call, _ in cases]
        expected = "\n".join(value for _, value in cases) + "\n"
        self.check_both(source_for("\n".join(lines)), stdout=expected.encode())


class LcmTests(unittest.TestCase, PairMixin):
    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_lcm_matches_the_oracle_and_returns_zero_on_overflow(self):
        cases = _pair_calls("lcm_u64", oracle_lcm, LCM_PAIRS)
        lines = [f'    <print value="{call}"/>' for call, _ in cases]
        expected = "\n".join(value for _, value in cases) + "\n"
        self.check_both(source_for("\n".join(lines)), stdout=expected.encode())
        # The overflow marker is 0 and the documented overflow cases really
        # have an answer above u64 (checked independently of the module).
        self.assertEqual(oracle_lcm(4294967296, 4294967297), 0)
        self.assertGreater(4294967296 * 4294967297, MASK64)
        self.assertEqual(oracle_lcm(4294967296, 4294967295),
                         18446744069414584320)


class IsqrtTests(unittest.TestCase, PairMixin):
    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_isqrt_matches_the_oracle_around_every_perfect_square(self):
        values = isqrt_values()
        lines = [f'    <print value="isqrt_u64({value})"/>' for value in values]
        expected = [str(oracle_isqrt(value)) for value in values]
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())

    def test_the_oracle_values_satisfy_the_floor_contract(self):
        for value in isqrt_values():
            root = oracle_isqrt(value)
            self.assertLessEqual(root * root, value)
            self.assertGreater((root + 1) * (root + 1), value)


class MulModTests(unittest.TestCase, PairMixin):
    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_mul_mod_matches_the_oracle_where_the_product_would_wrap(self):
        lines = []
        expected = []
        for a, b, m in MUL_MOD_TRIPLES:
            lines.append(f'    <print value="mul_mod_u64({a}, {b}, {m})"/>')
            expected.append(str(oracle_mul_mod(a, b, m)))
        self.check_both(source_for("\n".join(lines)),
                        stdout=("\n".join(expected) + "\n").encode())

    def test_every_oracle_result_is_below_the_modulus(self):
        for a, b, m in MUL_MOD_TRIPLES:
            self.assertLess(oracle_mul_mod(a, b, m), m)
        self.assertGreater(MASK64 * MASK64, MASK64)  # the direct product wraps


#: Representative Ring3 subset: every export, small/normal/boundary/overflow
#: inputs. Chunked by RING3_REPORTS inside the test.
RING3_CALLS = [
    "gcd_u64(0, 0)", "gcd_u64(1071, 462)", "gcd_u64(9223372036854775808, 1)",
    "gcd_u64(12200160415121876738, 7540113804746346429)",
    "lcm_u64(1071, 462)", "lcm_u64(4294967296, 4294967295)",
    "lcm_u64(4294967296, 4294967297)", "lcm_u64(0, 5)",
    "isqrt_u64(0)", "isqrt_u64(1)", "isqrt_u64(2)", "isqrt_u64(18446744073709551615)",
    "mul_mod_u64(0, 5, 7)", "mul_mod_u64(3, 5, 7)", "mul_mod_u64(5, 7, 1)",
    "mul_mod_u64(18446744073709551615, 18446744073709551615, 1000000007)",
    "mul_mod_u64(18446744073709551615, 18446744073709551615, 18446744073709551615)",
    "mul_mod_u64(2147483648, 2, 9223372036854775808)",
]
RING3_ORACLES = {
    "gcd_u64": oracle_gcd,
    "lcm_u64": oracle_lcm,
    "isqrt_u64": oracle_isqrt,
    "mul_mod_u64": oracle_mul_mod,
}
RING3_CASES = (
    RING3_CALLS,
    [str(RING3_ORACLES[call.split("(")[0]](
        *[int(x) for x in call.split("(")[1][:-1].split(",")]))
     for call in RING3_CALLS],
)


class DemoAppTests(unittest.TestCase, PairMixin):
    """examples/stdlib/math-app.html is deterministic for a given stdin."""

    @staticmethod
    def expected_output(x: int, a: int, b: int, m: int) -> bytes:
        lines = [
            f"isqrt: {oracle_isqrt(x)}".encode(),
            f"gcd: {oracle_gcd(a, b)}".encode(),
            f"lcm: {oracle_lcm(a, b)}".encode(),
            f"mul_mod: {oracle_mul_mod(a, b, m)}".encode(),
        ]
        return b"\n".join(lines) + b"\n"

    CASES = [
        (b"0 0 0 7\n", 0, 0, 0, 7),
        (b"1000000 1071 462 1000000007\n", 1000000, 1071, 462, 1000000007),
        (b"18446744073709551615 12345678901234567890 9876543210987654321 "
         b"1000000007\n",
         MASK64, 12345678901234567890, 9876543210987654321, 1000000007),
        (b"  1000000\n1071\t462  1000000007\n", 1000000, 1071, 462,
         1000000007),
        (b"1000000 1071 462 1000000007 extra\n", 1000000, 1071, 462,
         1000000007),
    ]

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_reads_x_a_b_m_and_prints_the_oracle_result(self):
        source = demo_source()
        for data, x, a, b, m in self.CASES:
            with self.subTest(stdin=data[:40]):
                self.check_both(source, stdin=data,
                                stdout=self.expected_output(x, a, b, m))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_the_documented_demo_line_prints_the_recorded_output(self):
        source = demo_source()
        self.check_both(
            source,
            stdin=b"18446744073709551615 12345678901234567890 "
                  b"9876543210987654321 1000000007\n",
            stdout=b"isqrt: 4294967295\ngcd: 90000000009\nlcm: 0\n"
                   b"mul_mod: 77470638\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_reports_input_errors_identically_on_both_backends(self):
        source = demo_source()
        for data, stderr in (
                (b"", INPUT_EOF),
                (b"1 2 3\n", INPUT_EOF),
                (b"abc 1 2 3\n", INPUT_INVALID),
                (b"1 2 3 abc\n", INPUT_INVALID),
                (b"-1 2 3 4\n", INPUT_RANGE),
                (b"18446744073709551616 1 2 3\n", INPUT_RANGE)):
            with self.subTest(stdin=data):
                self.check_both(source, stdin=data, code=67, stdout=b"",
                                stderr=stderr)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_demo_traps_a_zero_modulus_after_its_earlier_lines(self):
        # m == 0 is documented as trapping: the lines printed before mul_mod
        # reach stdout, then the zero divisor exits 65 with the marker.
        source = demo_source()
        self.check_both(
            source,
            stdin=b"1000000 1071 462 0\n",
            code=65,
            stdout=b"isqrt: 1000\ngcd: 21\nlcm: 23562\nmul_mod: ",
            stderr=DIVIDE_ZERO)


if __name__ == "__main__":
    unittest.main()
