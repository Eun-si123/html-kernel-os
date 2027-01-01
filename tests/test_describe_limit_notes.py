"""`describe()` notes, the array-limit hint and two docs match the real constants.

The 2027-01-02 consistency audit found Medium drift between the compiler and
what it publishes to agents:

  * the module note said "more than 16 modules or nesting deeper than 4" while
    `compiler/modules.py` enforces 256 modules and depth 32 (M1);
  * the array-reference note said Linux top-level numeric arrays allow "up to
    65536 elements, 64 declarations" while the limits are 134217728 and 65536
    (M2);
  * the array-limit hint named "the three patterns" while `BRIEF_PATTERNS` has
    four (M3);
  * `docs/M2_SYNTAX_BOUNDARY.md` said "at most 16 buffers" while
    `MAX_BYTES_DECLS` is 65536 (M4);
  * `docs/M2_SWITCH_STRUCTS.md` and `docs/LANGUAGE_HUMAN_AGENT.md` still said
    the browser exporter rejects struct parameters and struct arrays, which
    M2-UX28 added, and gave kernel/Ring3 struct-array limits unqualified (M5).

Each note is now read from the compiler constants, so these tests change a
constant, ask `describe()` again, and require the published text to follow.
"""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, language, modules  # noqa: E402


def note_containing(marker: str, schema: dict | None = None) -> str:
    schema = diagnostics.describe() if schema is None else schema
    notes = [note for note in schema["notes"] if marker in note]
    if len(notes) != 1:
        raise AssertionError(f"expected one note with {marker!r}, got {len(notes)}")
    return notes[0]


class ModuleLimitNoteTests(unittest.TestCase):
    def test_module_note_states_the_module_resolver_constants(self):
        self.assertEqual((modules.MAX_MODULES, modules.MAX_MODULE_DEPTH), (256, 32))
        note = note_containing("Circular imports")
        self.assertIn(
            f"more than {modules.MAX_MODULES} modules or nesting deeper than "
            f"{modules.MAX_MODULE_DEPTH} are rejected", note)
        self.assertNotIn("16 modules", note)
        self.assertNotIn("deeper than 4 are rejected", note)
        # The same payload's limits and declarations block agree with the note.
        schema = diagnostics.describe()
        self.assertEqual(schema["limits"]["module_files"], modules.MAX_MODULES)
        self.assertEqual(schema["limits"]["module_depth"], modules.MAX_MODULE_DEPTH)
        self.assertEqual(schema["declarations"]["import"]["max_files"],
                         modules.MAX_MODULES)
        self.assertEqual(schema["declarations"]["import"]["max_depth"],
                         modules.MAX_MODULE_DEPTH)

    def test_module_note_follows_a_changed_resolver_limit(self):
        original = (modules.MAX_MODULES, modules.MAX_MODULE_DEPTH)
        modules.MAX_MODULES, modules.MAX_MODULE_DEPTH = 7, 3
        try:
            schema = diagnostics.describe()
        finally:
            modules.MAX_MODULES, modules.MAX_MODULE_DEPTH = original
        note = note_containing("Circular imports", schema)
        self.assertIn("more than 7 modules or nesting deeper than 3 are rejected", note)
        self.assertEqual(schema["limits"]["module_files"], 7)
        self.assertEqual(schema["limits"]["module_depth"], 3)
        self.assertEqual(schema["declarations"]["import"]["max_files"], 7)
        self.assertEqual(schema["declarations"]["import"]["max_depth"], 3)


class ArrayReferenceLimitNoteTests(unittest.TestCase):
    def test_array_reference_note_states_the_linux_array_constants(self):
        self.assertEqual(language.MAX_LINUX_ARRAY_LENGTH, 134217728)
        self.assertEqual(language.MAX_LINUX_ARRAY_DECLS, 65536)
        self.assertEqual(language.MAX_ARRAY_LENGTH, 64)
        note = note_containing("top-level Linux numeric arrays")
        self.assertIn(
            f"up to {language.MAX_LINUX_ARRAY_LENGTH} elements, "
            f"{language.MAX_LINUX_ARRAY_DECLS} declarations, above "
            f"{language.MAX_ARRAY_LENGTH} in static .bss", note)
        self.assertNotIn("65536 elements, 64 declarations", note)
        limits = diagnostics.describe()["limits"]
        self.assertEqual(limits["linux_array_length"], language.MAX_LINUX_ARRAY_LENGTH)
        self.assertEqual(limits["linux_array_declarations"],
                         language.MAX_LINUX_ARRAY_DECLS)

    def test_array_reference_note_follows_changed_constants(self):
        names = ("MAX_LINUX_ARRAY_LENGTH", "MAX_LINUX_ARRAY_DECLS", "MAX_ARRAY_LENGTH")
        probes = {"MAX_LINUX_ARRAY_LENGTH": 9999, "MAX_LINUX_ARRAY_DECLS": 8888,
                  "MAX_ARRAY_LENGTH": 4242}
        originals = {name: getattr(diagnostics, name) for name in names}
        try:
            for name in names:
                setattr(diagnostics, name, probes[name])
            schema = diagnostics.describe()
        finally:
            for name, value in originals.items():
                setattr(diagnostics, name, value)
        note = note_containing("top-level Linux numeric arrays", schema)
        self.assertIn(
            "up to 9999 elements, 8888 declarations, above 4242 in static .bss", note)
        self.assertEqual(schema["limits"]["linux_array_length"], 9999)
        self.assertEqual(schema["limits"]["linux_array_declarations"], 8888)
        self.assertEqual(schema["limits"]["array_length"], 4242)


class ArrayLimitHintPatternCountTests(unittest.TestCase):
    def test_hint_names_the_four_brief_patterns(self):
        self.assertEqual(len(diagnostics.BRIEF_PATTERNS), 4)
        hint = diagnostics._array_limit_hint("")
        self.assertIn("the four patterns", hint)
        self.assertNotIn("three patterns", hint)

    def test_real_array_limit_diagnostic_carries_the_four_pattern_hint(self):
        values = ", ".join(str(value) for value in range(1, 102))
        report = diagnostics.check(
            '<program><main><array name="items" values="'
            f'{values}"/><halt/></main></program>',
            target="kernel", file="hint.html")
        self.assertFalse(report["ok"])
        diagnostic = report["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
        self.assertIn("the four patterns", diagnostic["hint"])
        self.assertNotIn("three patterns", diagnostic["hint"])


class DocumentedLimitAndExporterClaimsTests(unittest.TestCase):
    def test_syntax_boundary_doc_bytes_limit_matches_the_compiler(self):
        doc = " ".join(
            (ROOT / "docs/M2_SYNTAX_BOUNDARY.md").read_text(encoding="utf-8").split())
        self.assertNotIn("16 buffers", doc)
        self.assertIn(f"at most {language.MAX_BYTES_DECLS} buffers are allowed "
                      "per program", doc)
        self.assertEqual(diagnostics.describe()["limits"]["bytes_declarations"],
                         language.MAX_BYTES_DECLS)

    def test_switch_structs_doc_qualifies_struct_array_limits_per_target(self):
        doc = " ".join(
            (ROOT / "docs/M2_SWITCH_STRUCTS.md").read_text(encoding="utf-8").split())
        self.assertNotIn("at most 16 arrays, at most 64", doc)
        self.assertIn("on kernel/Ring3 at most 16 arrays of at most 64 elements each",
                      doc)
        self.assertIn("on Linux at most 65,536 arrays of at most 65,536 elements each",
                      doc)

    def test_docs_no_longer_say_the_browser_exporter_rejects_structs(self):
        switch_doc = (ROOT / "docs/M2_SWITCH_STRUCTS.md").read_text(encoding="utf-8")
        agent_doc = (ROOT / "docs/LANGUAGE_HUMAN_AGENT.md").read_text(encoding="utf-8")
        self.assertNotIn("browser IR exporter still rejects", switch_doc)
        self.assertNotIn("It supports ordinary local structs", switch_doc)
        self.assertNotIn("accepts only local structs", agent_doc)
        self.assertIn("Since M2-UX28 the browser IR exporter", switch_doc)
        self.assertIn("The browser exporter carries local structs", agent_doc)

    def test_documented_struct_array_limits_match_the_parser(self):
        def struct_array(length: int) -> str:
            return ('<program><struct name="P"><field name="x" type="u64"/>'
                    '</struct><main>'
                    f'<array name="pts" type="P" length="{length}"/>'
                    '<print value="pts[0].x"/><halt/></main></program>')
        self.assertTrue(diagnostics.check(
            struct_array(language.MAX_ARRAY_LENGTH), target="user",
            file="s.html")["ok"])
        self.assertFalse(diagnostics.check(
            struct_array(language.MAX_ARRAY_LENGTH + 1), target="kernel",
            file="s.html")["ok"])
        self.assertTrue(diagnostics.check(
            struct_array(language.MAX_LINUX_LOCAL_ARRAY_LENGTH), target="linux",
            file="s.html")["ok"])
        self.assertFalse(diagnostics.check(
            struct_array(language.MAX_LINUX_LOCAL_ARRAY_LENGTH + 1), target="linux",
            file="s.html")["ok"])


if __name__ == "__main__":
    unittest.main()
