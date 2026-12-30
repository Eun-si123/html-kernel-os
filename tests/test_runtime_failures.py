"""Runtime failure witnesses: compiler/diagnostics.RUNTIME_FAILURES is true.

Every row of ``compiler.diagnostics.RUNTIME_FAILURES`` is a stderr marker and
Linux exit status that a compiled HTMLK program produces at run time. These
tests execute one witness program per row on

  (a) the generated C path (gcc), and
  (b) the direct ``--native`` x86-64 backend (N2),

and require both to emit the documented marker and exit code. They also pin
the table to ``compiler/native_x86.py``'s constants, check that
``describe()`` / ``brief()`` / the published language grammar carry it inside
the 32 KiB cap, and check that ``htmlk explain HTMLK_*`` returns a
``kind: "runtime_failure"`` document instead of the old HK005_EXPLAIN
unknown-code error that suggested HK301_BOUNDS.

Kernel/QEMU codes in the table are documentation evidence only
(``kernel_evidence: "docs"``): these tests do not boot QEMU.
"""
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, native_x86  # noqa: E402
from compiler.diagnostics import RUNTIME_FAILURES  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.native_x86 import compile_source  # noqa: E402
from scripts import htmlk_explain as explain  # noqa: E402
from scripts.build_public_language_grammar import (  # noqa: E402
    MAX_PUBLIC_GRAMMAR_BYTES,
)
from scripts.htmlk_report import UsageError  # noqa: E402

GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"

PROGRAM = "<program><main>{body}</main></program>"

# One witness per RUNTIME_FAILURES row. Each is a valid program (check() ok)
# that reaches its trap only at run time; stdin/argv supply the failing input.
WITNESSES: dict[str, dict[str, Any]] = {
    "HTMLK_DIVIDE_BY_ZERO": {
        "description": "10 / d with the runtime divisor d == 0",
        "source": PROGRAM.format(
            body='<let name="d" value="0"/><let name="q" value="10 / d"/>'
                 '<print value="q"/><halt/>'),
        "stdin": b"",
        "argv": (),
        "stdout": b"",
    },
    "HTMLK_ARRAY_BOUNDS": {
        "description": "a[i] with the runtime index i == 3 on a length-2 array",
        "source": PROGRAM.format(
            body='<array name="a" type="u64" length="2"/>'
                 '<let name="i" value="3"/><print value="a[i]"/><halt/>'),
        "stdin": b"",
        "argv": (),
        "stdout": b"",
    },
    "HTMLK_STACK_OVERFLOW": {
        "description": "count(64) on a max_depth=\"64\" recursive function",
        "source": (
            '<program>'
            '<function name="count" params="n:u64" returns="u64" max_depth="64">'
            '<if test="n == 0"><return value="1"/></if>'
            '<return value="count(n - 1) + 1"/></function>'
            '<main><print value="count(64)"/><halt/></main></program>'),
        "stdin": b"",
        "argv": (),
        "stdout": b"",
    },
    "HTMLK_INPUT_ERROR: EOF": {
        "description": "<input> on an empty stdin",
        "source": PROGRAM.format(
            body='<input name="n" type="u64"/><print value="n"/><halt/>'),
        "stdin": b"",
        "argv": (),
        "stdout": b"",
    },
    "HTMLK_INPUT_ERROR: MISSING_ARG": {
        "description": "<input arg=\"1\"> with no command-line argument",
        "source": PROGRAM.format(
            body='<input name="n" type="u64" arg="1"/><print value="n"/><halt/>'),
        "stdin": b"",
        "argv": (),
        "stdout": b"",
    },
    "HTMLK_INPUT_ERROR: INVALID_TOKEN": {
        "description": "the stdin token abc is not a decimal integer",
        "source": PROGRAM.format(
            body='<input name="n" type="u64"/><print value="n"/><halt/>'),
        "stdin": b"abc\n",
        "argv": (),
        "stdout": b"",
    },
    "HTMLK_INPUT_ERROR: OUT_OF_RANGE": {
        "description": "4294967296 does not fit a u32 <input>",
        "source": PROGRAM.format(
            body='<input name="n" type="u32"/><print value="n"/><halt/>'),
        "stdin": b"4294967296\n",
        "argv": (),
        "stdout": b"",
    },
}

INPUT_MARKERS = tuple(marker for marker in WITNESSES if marker.startswith(
    "HTMLK_INPUT_ERROR:"))


def rows_by_marker() -> dict[str, dict[str, object]]:
    return {row["marker"]: row for row in diagnostics.runtime_failures()}


def run_native(source: str, work: Path, argv: tuple[str, ...] = (),
               stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    compile_source(source).write(binary)
    return subprocess.run([str(binary), *argv], input=stdin,
                          capture_output=True, timeout=30, check=False)


def run_c(source: str, work: Path, argv: tuple[str, ...] = (),
          stdin: bytes = b"") -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary), *argv], input=stdin,
                          capture_output=True, timeout=30, check=False)


def cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/htmlk.py"), *args],
        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=120)


class RuntimeFailureTableTests(unittest.TestCase):
    def test_every_row_has_exactly_one_witness(self):
        markers = [row["marker"] for row in RUNTIME_FAILURES]
        self.assertEqual(len(markers), len(set(markers)), markers)
        self.assertEqual(sorted(WITNESSES), sorted(markers))

    def test_rows_are_well_formed_and_docs_and_related_codes_exist(self):
        catalog_codes = {entry.code for entry in explain.CATALOG}
        for row in RUNTIME_FAILURES:
            with self.subTest(marker=row["marker"]):
                self.assertEqual(set(row), {
                    "marker", "title", "linux_exit", "kernel_exit",
                    "kernel_evidence", "evidence", "causes", "fix",
                    "related_hk", "docs"})
                self.assertIsInstance(row["marker"], str)
                self.assertTrue(row["marker"].startswith("HTMLK_"))
                self.assertGreaterEqual(len(row["title"]), 12)
                self.assertIsInstance(row["linux_exit"], int)
                self.assertTrue(0 < row["linux_exit"] < 256)
                self.assertEqual(row["evidence"], "tested")
                if row["kernel_exit"] is None:
                    self.assertIsNone(row["kernel_evidence"])
                else:
                    self.assertIsInstance(row["kernel_exit"], int)
                    self.assertEqual(row["kernel_evidence"], "docs")
                self.assertGreaterEqual(len(row["causes"]), 1)
                for cause in row["causes"]:
                    self.assertIsInstance(cause, str)
                    self.assertGreaterEqual(len(cause), 20)
                self.assertGreaterEqual(len(row["fix"]), 40)
                self.assertTrue(row["related_hk"])
                for related in row["related_hk"]:
                    self.assertIn(related, catalog_codes)
                self.assertTrue(row["docs"])
                for reference in row["docs"]:
                    self.assertTrue((ROOT / reference).is_file(), reference)

    def test_table_is_derived_from_native_x86_constants(self):
        by_marker = {row["marker"]: row for row in RUNTIME_FAILURES}
        messages = {
            "HTMLK_DIVIDE_BY_ZERO": native_x86.DIVIDE_BY_ZERO_MESSAGE,
            "HTMLK_ARRAY_BOUNDS": native_x86.ARRAY_BOUNDS_MESSAGE,
            "HTMLK_STACK_OVERFLOW": native_x86.STACK_OVERFLOW_MESSAGE,
            "HTMLK_INPUT_ERROR: EOF": native_x86.INPUT_EOF_MESSAGE,
            "HTMLK_INPUT_ERROR: MISSING_ARG":
                native_x86.INPUT_MISSING_ARG_MESSAGE,
            "HTMLK_INPUT_ERROR: INVALID_TOKEN":
                native_x86.INPUT_INVALID_TOKEN_MESSAGE,
            "HTMLK_INPUT_ERROR: OUT_OF_RANGE":
                native_x86.INPUT_OUT_OF_RANGE_MESSAGE,
        }
        self.assertEqual(sorted(messages), sorted(by_marker))
        for marker, message in messages.items():
            with self.subTest(marker=marker):
                self.assertEqual(message.decode("ascii").rstrip("\n"), marker)
                self.assertIn(marker, by_marker)
        self.assertEqual(by_marker["HTMLK_STACK_OVERFLOW"]["linux_exit"],
                         native_x86.STACK_OVERFLOW_EXIT)
        self.assertEqual(diagnostics.STACK_OVERFLOW_EXIT,
                         native_x86.STACK_OVERFLOW_EXIT)
        for marker in INPUT_MARKERS:
            with self.subTest(marker=marker):
                self.assertEqual(by_marker[marker]["linux_exit"],
                                 native_x86.INPUT_ERROR_EXIT)
        self.assertEqual(diagnostics.INPUT_ERROR_EXIT,
                         native_x86.INPUT_ERROR_EXIT)
        # runtime_failures() reads the same constants and keeps the frozen
        # table when native_x86 is absent (browser compiler bundle).
        published = diagnostics.runtime_failures()
        for row, raw in zip(published, RUNTIME_FAILURES):
            expected = {key: (list(value) if isinstance(value, tuple) else value)
                        for key, value in raw.items()}
            self.assertEqual(row, expected)

    def test_kernel_exits_are_documentation_evidence_only(self):
        by_marker = {row["marker"]: row for row in RUNTIME_FAILURES}
        # QEMU isa-debug-exit status 35 / 37 comes from writing 0x11 / 0x12.
        self.assertEqual(by_marker["HTMLK_DIVIDE_BY_ZERO"]["kernel_exit"], 35)
        self.assertEqual(by_marker["HTMLK_ARRAY_BOUNDS"]["kernel_exit"], 37)
        for marker in ("HTMLK_STACK_OVERFLOW", *INPUT_MARKERS):
            with self.subTest(marker=marker):
                self.assertIsNone(by_marker[marker]["kernel_exit"])
                self.assertIsNone(by_marker[marker]["kernel_evidence"])
        n4 = (ROOT / "docs" / "N4_NATIVE_BACKEND.md").read_text(encoding="utf-8")
        self.assertIn("`HTMLK_DIVIDE_BY_ZERO` (QEMU exit 0x11)", n4)
        self.assertIn("`HTMLK_ARRAY_BOUNDS` (0x12)", n4)
        contract = (ROOT / "docs" / "M2_LANGUAGE_CONTRACT.md").read_text(
            encoding="utf-8")
        self.assertIn("test-exit code 35", contract)
        self.assertIn("QEMU non-success exit 37", contract)

    def test_capabilities_describe_and_brief_expose_the_same_table(self):
        expected = diagnostics.runtime_failures()
        self.assertEqual(diagnostics.capabilities()["runtime_failures"], expected)
        self.assertEqual(diagnostics.describe()["capabilities"]["runtime_failures"],
                         expected)
        self.assertEqual(diagnostics.brief()["capabilities"]["runtime_failures"],
                         expected)
        done = cli("describe", "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        published = json.loads(done.stdout)["capabilities"]["runtime_failures"]
        self.assertEqual(published, expected)

    def test_published_language_grammar_carries_the_table_within_the_size_cap(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-grammar-") as directory:
            out = Path(directory) / "language.json"
            done = subprocess.run(
                [sys.executable,
                 str(ROOT / "scripts" / "build_public_language_grammar.py"),
                 "--out", str(out)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            payload = out.read_bytes()
            self.assertLessEqual(len(payload), MAX_PUBLIC_GRAMMAR_BYTES)
            grammar = json.loads(payload.decode("utf-8"))
        self.assertEqual(grammar["capabilities"]["runtime_failures"],
                         diagnostics.runtime_failures())

    def test_generated_c_text_pins_every_marker_and_exit(self):
        for marker, witness in WITNESSES.items():
            row = rows_by_marker()[marker]
            with self.subTest(marker=marker):
                c_text = compile_html(witness["source"], target="linux")
                if marker in INPUT_MARKERS:
                    self.assertIn(
                        '  (void)fputs("HTMLK_INPUT_ERROR: ", stderr);\n'
                        '  (void)fputs(reason, stderr);\n'
                        '  (void)fputs("\\n", stderr);\n'
                        '  exit(67);', c_text)
                    kind = marker.split(": ", 1)[1]
                    self.assertIn(f'"{kind}"', c_text)
                else:
                    self.assertIn(
                        f'(void)fputs("{marker}\\n", stderr);\n'
                        f'  exit({row["linux_exit"]});', c_text)


class RuntimeWitnessExecutionTests(unittest.TestCase):
    def test_every_witness_compiles_before_it_traps(self):
        for marker, witness in WITNESSES.items():
            with self.subTest(marker=marker):
                report = diagnostics.check(witness["source"], target="linux",
                                           file="<runtime witness>")
                self.assertTrue(report["ok"], report["diagnostics"])

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_native_backend_emits_each_documented_marker_and_exit(self):
        rows = rows_by_marker()
        for marker, witness in WITNESSES.items():
            row = rows[marker]
            with self.subTest(marker=marker), tempfile.TemporaryDirectory(
                    prefix="htmlk-runtime-native-") as directory:
                observed = run_native(witness["source"], Path(directory),
                                      witness["argv"], witness["stdin"])
                self.assertEqual(
                    (observed.returncode, observed.stdout, observed.stderr),
                    (row["linux_exit"], witness["stdout"],
                     marker.encode("ascii") + b"\n"))

    @unittest.skipUnless(GCC and HOST,
                         "needs host gcc and x86-64 Linux execution")
    def test_generated_c_emits_each_documented_marker_and_exit(self):
        rows = rows_by_marker()
        for marker, witness in WITNESSES.items():
            row = rows[marker]
            with self.subTest(marker=marker), tempfile.TemporaryDirectory(
                    prefix="htmlk-runtime-c-") as directory:
                observed = run_c(witness["source"], Path(directory),
                                 witness["argv"], witness["stdin"])
                self.assertEqual(
                    (observed.returncode, observed.stdout, observed.stderr),
                    (row["linux_exit"], witness["stdout"],
                     marker.encode("ascii") + b"\n"))

    @unittest.skipUnless(GCC and HOST,
                         "needs host gcc and x86-64 Linux execution")
    def test_generated_c_and_native_agree_on_every_witness(self):
        for marker, witness in WITNESSES.items():
            with self.subTest(marker=marker), tempfile.TemporaryDirectory(
                    prefix="htmlk-runtime-diff-") as directory:
                work = Path(directory)
                native = run_native(witness["source"], work, witness["argv"],
                                    witness["stdin"])
                oracle = run_c(witness["source"], work, witness["argv"],
                               witness["stdin"])
                self.assertEqual(
                    (oracle.returncode, oracle.stdout, oracle.stderr),
                    (native.returncode, native.stdout, native.stderr))


class RuntimeExplainTests(unittest.TestCase):
    def test_resolve_accepts_marker_aliases_exit_suffix_and_case(self):
        for row in diagnostics.runtime_failures():
            marker = row["marker"]
            short = marker[len("HTMLK_"):]
            tokens = (marker, marker.lower(), short, short.lower(),
                      "HK_" + short, f"{marker}/{row['linux_exit']}",
                      f"{short}/{row['linux_exit']}")
            for token in tokens:
                with self.subTest(token=token):
                    resolved = explain.resolve(token)
                    self.assertIsInstance(resolved, explain.RuntimeFailure)
                    self.assertEqual(resolved.marker, marker)
                    self.assertEqual(resolved.exit_code, row["linux_exit"])

    def test_input_error_family_resolves_to_the_four_kinds(self):
        for token in ("HTMLK_INPUT_ERROR", "INPUT_ERROR", "HTMLK_INPUT_ERROR/67",
                      "input_error"):
            with self.subTest(token=token):
                family = explain.resolve(token)
                self.assertIsInstance(family, explain.RuntimeFailure)
                self.assertEqual(family.marker, "HTMLK_INPUT_ERROR")
                self.assertEqual(family.exit_code, 67)
                self.assertEqual(family.variants, INPUT_MARKERS)
                document = explain.runtime_failure_document(family)
                self.assertEqual(document["variants"], list(INPUT_MARKERS))
                self.assertEqual(len(document["causes"]), len(INPUT_MARKERS))
        with self.assertRaises(UsageError) as wrong:
            explain.resolve("HTMLK_INPUT_ERROR/66")
        self.assertEqual(wrong.exception.code, "HK005_EXPLAIN")

    def test_wrong_exit_suffix_and_unknown_marker_use_hk005_with_marker_hint(self):
        with self.assertRaises(UsageError) as wrong:
            explain.resolve("HTMLK_ARRAY_BOUNDS/65")
        self.assertEqual(wrong.exception.code, "HK005_EXPLAIN")
        self.assertIn("exits 66", wrong.exception.hint or "")
        self.assertIn("explain HTMLK_ARRAY_BOUNDS", wrong.exception.hint or "")
        with self.assertRaises(UsageError) as unknown:
            explain.resolve("HTMLK_ARRAY_BOUND")
        self.assertEqual(unknown.exception.code, "HK005_EXPLAIN")
        self.assertIn("HTMLK_ARRAY_BOUNDS", unknown.exception.hint or "")

    def test_runtime_document_shape_and_fields_match_the_table(self):
        expected_keys = {
            "schema_version", "ok", "kind", "code", "title", "exit_code",
            "kernel_exit", "kernel_evidence", "evidence", "meaning", "causes",
            "fix", "related", "docs", "verified_by"}
        for row in diagnostics.runtime_failures():
            marker = row["marker"]
            with self.subTest(marker=marker):
                failure = explain.resolve(marker)
                self.assertIsInstance(failure, explain.RuntimeFailure)
                document = explain.runtime_failure_document(failure)
                self.assertEqual(set(document), expected_keys)
                self.assertEqual(document["schema_version"], 1)
                self.assertIs(document["ok"], True)
                self.assertEqual(document["kind"], "runtime_failure")
                self.assertEqual(document["code"], marker)
                self.assertEqual(document["title"], row["title"])
                self.assertEqual(document["exit_code"], row["linux_exit"])
                self.assertEqual(document["kernel_exit"], row["kernel_exit"])
                self.assertEqual(document["kernel_evidence"],
                                 row["kernel_evidence"])
                self.assertEqual(document["evidence"], "tested")
                self.assertIn(marker, document["meaning"])
                self.assertIn(str(row["linux_exit"]), document["meaning"])
                self.assertEqual(document["causes"], list(row["causes"]))
                self.assertEqual(document["fix"], row["fix"])
                self.assertEqual(document["related"], list(row["related_hk"]))
                self.assertEqual(document["docs"], list(row["docs"]))
                self.assertEqual(document["verified_by"],
                                 "tests/test_runtime_failures.py")
                # The LSP and browser worker call explain_document(resolve(x)).
                self.assertEqual(explain.explain_document(failure), document)

    def test_cli_explain_renders_runtime_marker_text_and_json(self):
        as_json = cli("explain", "HTMLK_ARRAY_BOUNDS", "--json")
        self.assertEqual(as_json.returncode, 0, as_json.stderr)
        document = json.loads(as_json.stdout)
        self.assertEqual(document, explain.runtime_failure_document(
            explain.resolve("HTMLK_ARRAY_BOUNDS")))
        text = cli("explain", "HTMLK_ARRAY_BOUNDS")
        self.assertEqual(text.returncode, 0, text.stderr.decode())
        body = text.stdout.decode()
        self.assertIn("HTMLK_ARRAY_BOUNDS", body)
        self.assertIn("[runtime failure]", body)
        self.assertIn("Linux exit status: 66", body)
        self.assertIn("Kernel QEMU test exit: 37", body)
        self.assertIn("evidence: docs", body)
        self.assertIn("Why it happens:", body)
        self.assertIn("Fix:", body)
        self.assertIn("Related codes: HK301_BOUNDS", body)
        self.assertIn("tests/test_runtime_failures.py", body)
        self.assertNotIn("HK005_EXPLAIN", body)
        self.assertNotIn("Closest", body)
        # The exit-suffixed spelling renders the same explanation.
        suffixed = cli("explain", "HTMLK_ARRAY_BOUNDS/66")
        self.assertEqual(suffixed.returncode, 0, suffixed.stderr.decode())
        self.assertEqual(suffixed.stdout, text.stdout)

    def test_cli_explain_list_adds_the_runtime_failures_section(self):
        listing = cli("explain", "--list")
        self.assertEqual(listing.returncode, 0, listing.stderr.decode())
        text = listing.stdout.decode()
        rows = diagnostics.runtime_failures()
        self.assertIn(f"Runtime failures ({len(rows)})", text)
        section = text.split("Runtime failures (", 1)[1]
        for row in rows:
            with self.subTest(marker=row["marker"]):
                self.assertIn(row["marker"], section)
                self.assertIn(str(row["linux_exit"]), section)
        self.assertIn("explain HTMLK_ARRAY_BOUNDS", section)
        self.assertIn("tests/test_runtime_failures.py", section)
        as_json = cli("explain", "--list", "--json")
        self.assertEqual(as_json.returncode, 0, as_json.stderr.decode())
        document = json.loads(as_json.stdout)
        self.assertEqual(document, explain.catalog_document())
        self.assertEqual(
            [item["code"] for item in document["runtime_failures"]],
            [row["marker"] for row in rows])
        for item, row in zip(document["runtime_failures"], rows):
            self.assertEqual(item["exit_code"], row["linux_exit"])
            self.assertEqual(item["kernel_exit"], row["kernel_exit"])

    def test_hk005_hint_names_the_runtime_marker_entry_form(self):
        done = cli("explain", "HK999", "--json")
        self.assertEqual(done.returncode, 1)
        diagnostic, = json.loads(done.stdout)["diagnostics"]
        self.assertEqual(diagnostic["code"], "HK005_EXPLAIN")
        self.assertIn("--list", diagnostic["hint"])
        self.assertIn("HTMLK_ARRAY_BOUNDS", diagnostic["hint"])
        self.assertIn("HTMLK_ARRAY_BOUNDS/66", diagnostic["hint"])
        quiet = cli("explain", "HK999")
        self.assertEqual(quiet.returncode, 1)
        self.assertIn(b"HTMLK_ARRAY_BOUNDS", quiet.stderr)


if __name__ == "__main__":
    unittest.main()
