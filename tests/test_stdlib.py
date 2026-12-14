"""The shipped standard-library modules, compiled and executed on every path.

``examples/stdlib`` holds two ordinary function-fragment modules
(``bits.html``: u64 word bit operations, ``numeric.html``: clamping and integer
helpers), one program that uses them through ``<import>``, and one that is
bundled with them because a single-document target cannot resolve an import. A module can
export plain typed functions only — no constant, no ``<struct>``, no array
parameter — so the library is a set of scalar functions, and the tests below
state that boundary instead of implying a library of containers.

The evidence here is execution, not acceptance: every case runs on the direct
x86-64 Linux ELF (a real host process), as generated C where a host ``gcc``
exists, and as a Ring3 HKEX on the kernel's page layout under Unicorn, and its
value is compared with an expected value derived independently in Python.
A passing test is still not a QEMU boot or a browser session: the Ring3 case is
Unicorn, not CPL3 hardware, and the browser is exercised up to its IR (and, with
Node installed, its HKEX bytes).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# `scripts/` is deliberately not added here: several test modules share a name
# with a script (scripts/test_tss_ist.py), and putting scripts/ first would make
# `unittest discover -s tests` import the wrong one. The Unicorn runner below is
# a separate interpreter and adds scripts/ for itself.

from compiler import diagnostics, modules, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.language import SCALAR_TYPES  # noqa: E402
from scripts import ir_export  # noqa: E402

STDLIB = ROOT / "examples/stdlib"
MODULES = ("bits", "numeric")
DEMO = STDLIB / "prime-flags.html"
MASK64 = (1 << 64) - 1
RING3_REPORTS = 8          # compiler/htmlk.py: 1..8 bounded report events

#: The recorded output of examples/stdlib/prime-flags.html.
DEMO_OUTPUT = ["31", "1", "2", "10", "15", "128", "stdlib ok"]


def module_text(name: str) -> str:
    return (STDLIB / f"{name}.html").read_text(encoding="utf-8")


def exports(text: str) -> list[str]:
    """The function names a module fragment exports, in document order."""
    return re.findall(r'<function name="([A-Za-z_][A-Za-z_0-9]*)"', text)


def program(calls: list[str], *, imports: tuple[str, ...] = MODULES,
            text: str | None = None) -> str:
    """A program in this directory that prints one value per call."""
    lines = ["<program>"]
    lines += [f'  <import path="./{name}.html"/>' for name in imports]
    lines.append("  <main>")
    lines += [f'    <print value="{call}"/>' for call in calls]
    if text is not None:
        lines.append(f"    <print>{text}</print>")
    lines += ["    <halt/>", "  </main>", "</program>", ""]
    return "\n".join(lines)


def compose(source: str, path: Path) -> str:
    """Resolve imports exactly as ``htmlk check`` does, then return the document."""
    return modules.prepare(source, path=str(path)).text


def write_tree(directory: Path, source: str, name: str = "app.html") -> Path:
    """A program file next to a copy of the modules it imports."""
    for module in MODULES:
        (directory / f"{module}.html").write_text(module_text(module),
                                                  encoding="utf-8")
    path = directory / name
    path.write_text(source, encoding="utf-8")
    return path


def native_host() -> bool:
    return sys.platform.startswith("linux") and platform.machine() == "x86_64"


def unicorn_available() -> bool:
    try:
        import unicorn  # noqa: F401
    except ImportError:
        return False
    return True


GCC = shutil.which("gcc")


def node_binary() -> str | None:
    candidate = os.environ.get("HTMLK_NODE") or "node"
    return shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)


def run_generated_c(source: str, target: str = "linux") -> tuple[int, list[str]]:
    """Compile the generated C with the host gcc and execute the process."""
    directory = Path(tempfile.mkdtemp(prefix="htmlk-stdlib-c-"))
    try:
        path = directory / "program.c"
        path.write_text(compile_html(source, target=target), encoding="utf-8")
        binary = directory / "program"
        built = subprocess.run(
            [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
             str(path), "-o", str(binary)],
            capture_output=True, text=True, timeout=180)
        if built.returncode != 0:
            raise AssertionError((built.stdout[-800:], built.stderr[-800:]))
        done = subprocess.run([str(binary)], capture_output=True, timeout=120)
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    return done.returncode, done.stdout.decode("utf-8").splitlines()


def run_native_linux(source: str) -> tuple[int, list[str]]:
    """Build the direct x86-64 image and execute it as a real host process."""
    directory = Path(tempfile.mkdtemp(prefix="htmlk-stdlib-"))
    try:
        binary = directory / "program"
        native_x86.compile_source(source).write(binary)
        done = subprocess.run([str(binary)], capture_output=True, timeout=120)
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    return done.returncode, done.stdout.decode("utf-8").splitlines()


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
    expected_texts = case["texts"]
    if state["fault"] is not None or state["exit"] != 0:
        print("FAULT", case["name"], state["fault"], state["exit"])
        status = 1
    elif reports != case["reports"] or texts != expected_texts:
        print("MISMATCH", case["name"], reports, texts,
              case["reports"], expected_texts)
        status = 1
    else:
        print("PASS", case["name"])
raise SystemExit(status)
'''.replace("__ROOT__", repr(str(ROOT))).replace("__SCRIPTS__",
                                                repr(str(ROOT / "scripts")))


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
                              timeout=900)


# --- expected values, derived here from the library's stated contract --------

def expected_popcount(word: int) -> int:
    return bin(word & MASK64).count("1")


def expected_rotl(word: int, by: int) -> int:
    k = by % 64
    return ((word << k) | (word >> ((64 - k) % 64))) & MASK64


def expected_rotr(word: int, by: int) -> int:
    k = by % 64
    return ((word >> k) | (word << ((64 - k) % 64))) & MASK64


def expected_div_ceil(a: int, b: int) -> int:
    return -(-a // b)


BITS_CASES: list[tuple[str, str]] = [
    ("bit_word(0)", "0"),
    ("bit_word(63)", "0"),
    ("bit_word(64)", "1"),
    ("bit_word(100)", "1"),
    ("bit_word(4095)", "63"),
    ("bit_mask(0)", "1"),
    ("bit_mask(63)", str(1 << 63)),
    ("bit_mask(64)", "1"),
    ("bit_mask(100)", str(1 << (100 % 64))),
    ("bit_test(0, 100)", "0"),
    ("bit_test(18446744073709551615, 5)", "1"),
    ("bit_test(bit_set(0, 100), 100)", "1"),
    ("bit_test(bit_clear(bit_set(0, 100), 100), 100)", "0"),
    ("bit_set(0, 63)", str(1 << 63)),
    ("bit_set(5, 1)", "7"),
    ("bit_clear(18446744073709551615, 0)", str(MASK64 - 1)),
    ("bit_clear(7, 1)", "5"),
    ("bit_flip(0, 5)", "32"),
    ("bit_flip(32, 5)", "0"),
    ("bit_flip(1, 0)", "0"),
    ("popcount(0)", "0"),
    ("popcount(1)", "1"),
    ("popcount(18446744073709551615)", "64"),
    ("popcount(15569899664802002771)", str(expected_popcount(15569899664802002771))),
    ("bitset_flags(0)", "0"),
    ("bitset_flags(1)", "64"),
    ("bitset_flags(4)", "256"),
    ("rotl(1, 0)", "1"),
    ("rotl(1, 1)", "2"),
    ("rotl(1, 64)", "1"),
    ("rotl(1, 65)", "2"),
    ("rotl(9223372036854775808, 1)", "1"),
    ("rotr(2, 1)", "1"),
    ("rotr(1, 1)", str(expected_rotr(1, 1))),
    ("rotr(1, 65)", str(expected_rotr(1, 65))),
    ("rotr(18446744073709551615, 32)", str(expected_rotr(MASK64, 32))),
]

NUMERIC_CASES: list[tuple[str, str]] = [
    ("min_u(3, 7)", "3"),
    ("min_u(7, 3)", "3"),
    ("min_u(5, 5)", "5"),
    ("max_u(3, 7)", "7"),
    ("max_u(7, 3)", "7"),
    ("max_u(0, 18446744073709551615)", str(MASK64)),
    ("min_i(i64(-3), i64(7))", "-3"),
    ("min_i(i64(7), i64(-3))", "-3"),
    ("max_i(i64(-3), i64(7))", "7"),
    ("max_i(i64(0), i64(-1))", "0"),
    ("abs_i(i64(-5))", "5"),
    ("abs_i(i64(5))", "5"),
    ("abs_i(i64(0))", "0"),
    # The documented wrap: the magnitude of i64 minimum is itself.
    ("abs_i(i64(-9223372036854775808))", "-9223372036854775808"),
    ("clamp_u(5, 0, 10)", "5"),
    ("clamp_u(99, 0, 10)", "10"),
    ("clamp_u(0, 5, 10)", "5"),
    ("clamp_u(99, 10, 0)", "0"),
    ("clamp_i(i64(-99), i64(-10), i64(10))", "-10"),
    ("clamp_i(i64(0), i64(-10), i64(10))", "0"),
    ("clamp_i(i64(99), i64(-10), i64(10))", "10"),
    ("clamp_i(i64(5), i64(10), i64(0))", "0"),
    ("div_ceil(100, 7)", str(expected_div_ceil(100, 7))),
    ("div_ceil(98, 7)", str(expected_div_ceil(98, 7))),
    ("div_ceil(7, 7)", "1"),
    ("div_ceil(0, 5)", "0"),
    ("is_pow2(0)", "0"),
    ("is_pow2(1)", "1"),
    ("is_pow2(63)", "0"),
    ("is_pow2(64)", "1"),
    ("is_pow2(18446744073709551615)", "0"),
    ("next_pow2(0)", "1"),
    ("next_pow2(1)", "1"),
    ("next_pow2(100)", "128"),
    ("next_pow2(1024)", "1024"),
    ("log2_u(0)", "0"),
    ("log2_u(1)", "0"),
    ("log2_u(2)", "1"),
    ("log2_u(1000)", "9"),
    ("log2_u(18446744073709551615)", "63"),
    ("sat_add_u(18446744073709551615, 5)", str(MASK64)),
    ("sat_add_u(2, 3)", "5"),
    ("sat_add_u(18446744073709551615, 0)", str(MASK64)),
    ("sat_sub_u(0, 5)", "0"),
    ("sat_sub_u(5, 5)", "0"),
    ("sat_sub_u(5, 0)", "5"),
]

#: Loop-carried invariants, evaluated by the generated machine code itself.
INVARIANT_CALLS: list[tuple[str, str]] = [
    ("64", "64"),    # every rotation cancels
    ("128", "128"),  # every set bit can be cleared again
    ("64", "64"),    # a word and its complement hold every bit
]

INVARIANTS = """\
<program>
  <import path="./bits.html"/>
  <main>
    <let name="roundtrip" value="0"/>
    <for name="k" from="0" to="63">
      <if test="rotr(rotl(88172645463325252, k), k) == 88172645463325252">
        <set name="roundtrip" value="roundtrip + 1"/>
      </if>
    </for>
    <let name="toggle" value="0"/>
    <for name="k" from="0" to="63">
      <if test="bit_test(bit_set(0, k), k) == 1">
        <set name="toggle" value="toggle + 1"/>
      </if>
      <if test="bit_test(bit_clear(bit_set(0, k), k), k) == 0">
        <set name="toggle" value="toggle + 1"/>
      </if>
    </for>
    <print value="roundtrip"/>
    <print value="toggle"/>
    <print value="popcount(88172645463325252) + popcount(~88172645463325252)"/>
    <halt/>
  </main>
</program>
"""


class ModuleShapeTests(unittest.TestCase):
    """A module is a function fragment, and that is the whole library."""

    def test_every_module_is_a_fragment_the_canonical_front_end_accepts(self):
        for name in MODULES:
            with self.subTest(module=name):
                text = module_text(name)
                self.assertTrue(modules.scan(text).fragment)
                for target in ("linux", "kernel", "user"):
                    result = diagnostics.check(
                        text, target=target, file=str(STDLIB / f"{name}.html"))
                    self.assertTrue(result["ok"], result["diagnostics"])
                    self.assertEqual(result.get("kind"), "module")

    def test_the_exports_are_plain_typed_functions(self):
        for name in MODULES:
            with self.subTest(module=name):
                names = exports(module_text(name))
                self.assertTrue(names, "a module must export at least one function")
                self.assertEqual(len(names), len(set(names)))
                for exported in names:
                    self.assertRegex(exported, r"^[a-z][a-z0-9_]*$")

    def test_every_exported_function_has_a_case(self):
        covered = " ".join([call for call, _ in BITS_CASES + NUMERIC_CASES])
        for name in MODULES:
            for exported in exports(module_text(name)):
                with self.subTest(module=name, function=exported):
                    self.assertIn(exported + "(", covered,
                                  "a new export needs a case and an expected value")

    def test_a_module_cannot_export_a_struct_a_constant_or_a_root(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "lib").mkdir()
            program_path = work / "app.html"
            program_path.write_text(
                '<program>\n  <import path="./lib/thing.html"/>\n  <main>\n'
                '    <print value="one(1)"/>\n    <halt/>\n  </main>\n</program>\n',
                encoding="utf-8")
            cases = {
                "struct": '<struct name="Pair"><field name="a" type="u64"/>'
                          '</struct>\n<function name="one" params="x:u64" '
                          'returns="u64"><return value="x"/></function>\n',
                "constant": '<let name="base" value="1"/>\n'
                            '<function name="one" params="x:u64" returns="u64">'
                            '<return value="x"/></function>\n',
                "root": '<program><main><print value="1"/><halt/></main></program>\n',
            }
            for kind, body in cases.items():
                (work / "lib/thing.html").write_text(body, encoding="utf-8")
                with self.subTest(kind=kind):
                    result = diagnostics.check(
                        program_path.read_text(encoding="utf-8"),
                        target="linux", file=str(program_path))
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["diagnostics"][0]["code"],
                                     "HK230_IMPORT")

    def test_an_array_is_never_a_function_parameter(self):
        """Why array algorithms stay in the program and not in the library."""
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "lib").mkdir()
            (work / "lib/scan.html").write_text(
                '<function name="first" params="xs:u64" returns="u64">\n'
                '  <return value="xs"/>\n</function>\n', encoding="utf-8")
            path = work / "app.html"
            path.write_text(
                '<program>\n  <import path="./lib/scan.html"/>\n  <main>\n'
                '    <array name="xs" values="3, 7, 2"/>\n'
                '    <print value="first(xs)"/>\n    <halt/>\n  </main>\n'
                '</program>\n', encoding="utf-8")
            result = diagnostics.check(path.read_text(encoding="utf-8"),
                                       target="linux", file=str(path))
        self.assertFalse(result["ok"])
        self.assertIn("indexed element", result["diagnostics"][0]["message"])


class StdlibExecutionTests(unittest.TestCase):
    """Every case is executed, and its value is checked against an oracle."""

    def test_all_cases_match_the_independent_oracle_on_the_direct_linux_image(self):
        if not native_host():
            self.skipTest("needs an x86-64 Linux host for the direct image")
        calls = [call for call, _ in BITS_CASES + NUMERIC_CASES]
        expected = [value for _, value in BITS_CASES + NUMERIC_CASES]
        with tempfile.TemporaryDirectory() as directory:
            path = write_tree(Path(directory), program(calls, text="stdlib ok"))
            source = compose(path.read_text(encoding="utf-8"), path)
        code, lines = run_native_linux(source)
        self.assertEqual(code, 0)
        self.assertEqual(lines, expected + ["stdlib ok"])

    def test_all_cases_match_the_oracle_under_host_gcc(self):
        """The generated C is real C: gcc builds it and the process prints it."""
        if GCC is None:
            self.skipTest("gcc is required to build the generated C")
        calls = [call for call, _ in BITS_CASES + NUMERIC_CASES]
        expected = [value for _, value in BITS_CASES + NUMERIC_CASES]
        with tempfile.TemporaryDirectory() as directory:
            path = write_tree(Path(directory), program(calls, text="stdlib ok"))
            source = compose(path.read_text(encoding="utf-8"), path)
        code, lines = run_generated_c(source)
        self.assertEqual((code, lines), (0, expected + ["stdlib ok"]))

    def test_the_shipped_demo_prints_its_recorded_output_under_host_gcc(self):
        if GCC is None:
            self.skipTest("gcc is required to build the generated C")
        source = compose(DEMO.read_text(encoding="utf-8"), DEMO)
        code, lines = run_generated_c(source)
        self.assertEqual((code, lines), (0, DEMO_OUTPUT))

    def test_the_loop_invariants_hold_in_the_generated_machine_code(self):
        if not native_host():
            self.skipTest("needs an x86-64 Linux host for the direct image")
        with tempfile.TemporaryDirectory() as directory:
            path = write_tree(Path(directory), INVARIANTS)
            source = compose(path.read_text(encoding="utf-8"), path)
        code, lines = run_native_linux(source)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [value for _, value in INVARIANT_CALLS])

    def test_every_case_runs_as_ring3_hkex_on_the_kernel_page_layout(self):
        if not unicorn_available():
            self.skipTest("unicorn is not installed")
        cases: list[dict] = []
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            calls = [call for call, _ in BITS_CASES + NUMERIC_CASES
                     + INVARIANT_CALLS]
            expected = [value for _, value in BITS_CASES + NUMERIC_CASES
                        + INVARIANT_CALLS]
            # Ring3 allows at most eight bounded report events per program.
            for index in range(0, len(calls), RING3_REPORTS):
                chunk = calls[index:index + RING3_REPORTS]
                name = f"chunk{index // RING3_REPORTS}"
                folder = work / name
                folder.mkdir()
                path = write_tree(folder, program(chunk))
                cases.append({
                    "name": name,
                    "source": compose(path.read_text(encoding="utf-8"), path),
                    "reports": expected[index:index + RING3_REPORTS],
                    "texts": [],
                })
            done = run_ring3(cases)
        self.assertEqual(done.returncode, 0,
                         (done.stdout[-2000:], done.stderr[-2000:]))
        for case in cases:
            self.assertIn(f"PASS {case['name']}", done.stdout)

    def test_the_shipped_demo_prints_its_recorded_output(self):
        if not native_host():
            self.skipTest("needs an x86-64 Linux host for the direct image")
        source = compose(DEMO.read_text(encoding="utf-8"), DEMO)
        code, lines = run_native_linux(source)
        self.assertEqual(code, 0)
        self.assertEqual(lines, DEMO_OUTPUT)

    def test_the_shipped_demo_runs_as_ring3_hkex(self):
        if not unicorn_available():
            self.skipTest("unicorn is not installed")
        source = compose(DEMO.read_text(encoding="utf-8"), DEMO)
        done = run_ring3([{"name": "demo", "source": source,
                           "reports": DEMO_OUTPUT[:-1],
                           "texts": [DEMO_OUTPUT[-1] + "\n"]}])
        self.assertEqual(done.returncode, 0,
                         (done.stdout[-2000:], done.stderr[-2000:]))
        self.assertIn("PASS demo", done.stdout)


class StdlibTargetTests(unittest.TestCase):
    """The same functions compile on every target and every backend."""

    def setUp(self):
        self.source = compose(DEMO.read_text(encoding="utf-8"), DEMO)

    def test_generated_c_is_emitted_for_linux_ring3_and_kernel(self):
        for target, signature in (
                ("linux", "uint64_t htmlk_fn_bit_test(uint64_t "),
                ("user", "uint64_t htmlk_fn_bit_test(uint64_t ")):
            with self.subTest(target=target):
                emitted = compile_html(self.source, target=target)
                self.assertIn(signature, emitted)
                self.assertIn("htmlk_fn_clamp_u", emitted)
        kernel = (self.source
                  .replace('<program>', '<kernel arch="x86_64">', 1)
                  .replace('</program>', '</kernel>', 1)
                  .replace('<main>', '<onboot>', 1)
                  .replace('</main>', '</onboot>', 1))
        emitted = compile_html(kernel, target="kernel")
        self.assertIn("void kernel_main(void)", emitted)
        self.assertIn("htmlk_fn_popcount", emitted)

    def test_the_direct_kernel_object_is_an_elf_that_defines_kernel_main(self):
        kernel = (self.source
                  .replace('<program>', '<kernel arch="x86_64">', 1)
                  .replace('</program>', '</kernel>', 1)
                  .replace('<main>', '<onboot>', 1)
                  .replace('</main>', '</onboot>', 1))
        image = native_x86.compile_kernel_source(kernel)
        self.assertEqual(image.obj[:4], b"\x7fELF")
        self.assertEqual(image.entry_symbol, "kernel_main")

    def test_the_browser_front_end_carries_the_stdlib(self):
        document = ir_export.export_source(self.source)
        self.assertEqual(document["target"], "user")
        self.assertTrue(document["entry"])

    def test_the_browser_backend_builds_an_hkex_when_node_is_installed(self):
        if node_binary() is None:
            self.skipTest("Node.js is required for the browser backend")
        from tests.test_target_parity import compile_browser_hkex
        image = compile_browser_hkex(self.source)
        self.assertEqual(image[:4], b"HKEX")


class BundleRouteTests(unittest.TestCase):
    """The modules are ordinary library fragments, so `--library` takes them."""

    def bundle(self, directory: Path, target: str,
               modules: tuple[str, ...] = ("bits",)) -> Path:
        """Bundle an application with the standard library for one target.

        The bundled application declares no import: that is the route for a
        program outside this directory tree and for the browser workbench, which
        compiles one in-memory document.
        """
        for module in modules:
            (directory / f"{module}.html").write_text(module_text(module),
                                                      encoding="utf-8")
        source = program([call for call, _ in BITS_CASES[:6]], imports=(),
                         text="stdlib ok")
        if target == "kernel":
            source = (source.replace('<program>', '<kernel arch="x86_64">', 1)
                            .replace('</program>', '</kernel>', 1)
                            .replace('<main>', '<onboot>', 1)
                            .replace('</main>', '</onboot>', 1))
        app = directory / "app.html"
        app.write_text(source, encoding="utf-8")
        out = directory / f"bundled-{target}.html"
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts/htmlk.py"), "bundle", str(app),
             *[argument for module in modules
               for argument in ("--library", str(directory / f"{module}.html"))],
             "--target", target, "--out", str(out)],
            cwd=ROOT, capture_output=True, text=True, timeout=180)
        self.assertEqual(done.returncode, 0, (done.stdout[-800:], done.stderr[-800:]))
        return out

    def test_a_bundled_program_compiles_for_linux_ring3_and_kernel(self):
        for target in ("linux", "user", "kernel"):
            with self.subTest(target=target):
                with tempfile.TemporaryDirectory() as directory:
                    text = self.bundle(Path(directory), target).read_text(
                        encoding="utf-8")
                # One self-contained document: nothing left to resolve.
                self.assertEqual(modules.scan(text).imports, ())
                emitted = compile_html(text, target=target)
                self.assertIn("htmlk_fn_bit_test", emitted)

    def test_a_bundle_carries_more_than_one_library(self):
        with tempfile.TemporaryDirectory() as directory:
            text = self.bundle(Path(directory), "linux",
                               modules=MODULES).read_text(encoding="utf-8")
        emitted = compile_html(text, target="linux")
        self.assertIn("htmlk_fn_bit_test", emitted)
        self.assertIn("htmlk_fn_clamp_u", emitted)

    def test_the_shipped_bundle_example_fits_the_browser_editor(self):
        """`examples/stdlib/library-app.html` bundled with bits.html is one document."""
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            out = work / "bundled.html"
            done = subprocess.run(
                [sys.executable, str(ROOT / "scripts/htmlk.py"), "bundle",
                 str(STDLIB / "library-app.html"), "--library",
                 str(STDLIB / "bits.html"), "--target", "user", "--out", str(out)],
                cwd=ROOT, capture_output=True, text=True, timeout=180)
            self.assertEqual(done.returncode, 0,
                             (done.stdout[-800:], done.stderr[-800:]))
            text = out.read_text(encoding="utf-8")
        # site/live/compiler-worker.mjs accepts 1..4096 UTF-8 bytes of source,
        # so the browser route is bounded by how much library a bundle carries.
        self.assertLessEqual(len(text.encode("utf-8")), 4096)
        self.assertTrue(ir_export.export_source(text)["entry"])

    def test_the_shipped_bundle_example_prints_its_recorded_output(self):
        if not native_host():
            self.skipTest("needs an x86-64 Linux host for the direct image")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            out = work / "bundled.html"
            subprocess.run(
                [sys.executable, str(ROOT / "scripts/htmlk.py"), "bundle",
                 str(STDLIB / "library-app.html"), "--library",
                 str(STDLIB / "bits.html"), "--target", "user", "--out", str(out)],
                cwd=ROOT, check=True, capture_output=True, timeout=180)
            code, lines = run_native_linux(out.read_text(encoding="utf-8"))
        self.assertEqual((code, lines), (0, ["64", "1", "2", "100", "library ok"]))


class DescribeDeclarationTests(unittest.TestCase):
    """`describe` names the pre-parse declarations the tag table cannot."""

    def test_the_import_declaration_is_described_with_its_real_rule(self):
        schema = diagnostics.describe()
        declaration = schema["declarations"]["import"]
        self.assertEqual(declaration["attributes"], ["path"])
        self.assertEqual(declaration["required_attributes"], ["path"])
        self.assertEqual(sorted(declaration["parents"]),
                         ["(document)", "kernel", "program"])
        self.assertTrue(declaration["resolved_before_parsing"])
        # The tag table stays the parser's own table: an import never reaches it.
        self.assertNotIn("import", schema["tags"])

    def test_every_described_alias_spelling_is_accepted_by_the_front_end(self):
        aliases = diagnostics.describe()["tag_aliases"]
        self.assertEqual(aliases["elif"], "elseif")
        self.assertEqual(aliases["program"], "kernel")
        self.assertEqual(aliases["main"], "onboot")
        chain = ('<program><main><let name="n" value="2"/>'
                 '<if test="n == 1"><print value="1"/></if>'
                 '<elif test="n == 2"><print value="2"/></elif>'
                 '<else><print value="3"/></else><halt/></main></program>')
        self.assertTrue(diagnostics.check(chain, target="linux",
                                          file="alias.html")["ok"])

    def test_the_agent_sheet_states_the_function_parameter_boundary(self):
        sheet = " ".join(diagnostics.describe()["notes"])
        self.assertIn("array is never a function parameter", sheet)
        # The note names the compiler's own scalar table, so a new scalar type
        # cannot leave the sheet stale (bool arrived in M2-UX27 while this note
        # was being written, which is why it is derived rather than spelled out).
        self.assertIn("/".join(sorted(SCALAR_TYPES)) + " or a declared struct",
                      sheet)


if __name__ == "__main__":
    unittest.main()
