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

The follow-up Low polish pins the remaining published surfaces:

  * `describe()["limits"]["print_text_bytes"]` is read from the owning
    `compiler.parser_core.MAX_PRINT_TEXT_BYTES` constant, the one its `<print>`
    check uses (L2);
  * the 256-byte / 64-AST-node attribute-expression limits are published as
    `describe()["limits"]["expression_bytes"]` and `["expression_ast_nodes"]`
    and as a `describe()` note, all read from
    `compiler.language.MAX_EXPRESSION_BYTES` / `MAX_EXPRESSION_AST_NODES`, the
    constants the parser and the IR struct-value check enforce (L1, the limits
    object itself is rendered into `site/llms.txt`);
  * `docs/LANGUAGE_HUMAN_AGENT.md` calls the 1,000,000 Linux ceiling AST nodes,
    not "elements" (L5).

Each constant is pinned to the parser's real boundary, and changing the
constant alone changes both what compiles and what `describe()` publishes.
The IR struct-value check (`compiler/ir.py` `_lower_struct_value()`) is
pinned to the same constants by struct-valued `<let>` boundary cases.
"""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, ir, language, modules, numeric_types, parser_core  # noqa: E402
from compiler.htmlk import CompileError  # noqa: E402
from compiler.ir import lower  # noqa: E402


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

    def test_agent_doc_states_the_linux_node_ceiling_as_ast_nodes(self):
        doc = " ".join((ROOT / "docs/LANGUAGE_HUMAN_AGENT.md").read_text(
            encoding="utf-8").split())
        self.assertNotIn("1,000,000 elements per program", doc)
        self.assertIn(
            f"up to {language.MAX_LINUX_NODES:,} AST nodes per program", doc)


class ExpressionLimitNoteTests(unittest.TestCase):
    """L1: the 256-byte / 64-node expression bounds are owned by language.py."""

    def test_describe_publishes_the_expression_limits(self):
        self.assertEqual(
            (language.MAX_EXPRESSION_BYTES, language.MAX_EXPRESSION_AST_NODES),
            (256, 64))
        limits = diagnostics.describe()["limits"]
        self.assertEqual(limits["expression_bytes"], language.MAX_EXPRESSION_BYTES)
        self.assertEqual(limits["expression_ast_nodes"],
                         language.MAX_EXPRESSION_AST_NODES)
        note = note_containing("stays within")
        self.assertIn("256 UTF-8 bytes and 64 AST nodes on every target", note)

    def test_describe_and_note_follow_changed_language_constants(self):
        original = (language.MAX_EXPRESSION_BYTES, language.MAX_EXPRESSION_AST_NODES)
        language.MAX_EXPRESSION_BYTES = 1111
        language.MAX_EXPRESSION_AST_NODES = 22
        try:
            schema = diagnostics.describe()
        finally:
            language.MAX_EXPRESSION_BYTES, language.MAX_EXPRESSION_AST_NODES = original
        self.assertEqual(schema["limits"]["expression_bytes"], 1111)
        self.assertEqual(schema["limits"]["expression_ast_nodes"], 22)
        note = note_containing("stays within", schema)
        self.assertIn("1111 UTF-8 bytes and 22 AST nodes on every target", note)

    def test_expression_byte_limit_matches_the_compiler(self):
        limit = language.MAX_EXPRESSION_BYTES
        expression = "1" + " " * (limit - 1)
        self.assertEqual(len(expression.encode("utf-8")), limit)

        def program(expr: str) -> str:
            return ('<program><main><let name="x" value="'
                    f'{expr}"/><print value="x"/><halt/></main></program>')
        self.assertTrue(diagnostics.check(
            program(expression), target="linux", file="e.html")["ok"])
        report = diagnostics.check(
            program(expression + " "), target="linux", file="e.html")
        self.assertFalse(report["ok"])
        self.assertIn(f"expression must contain 1..{limit} UTF-8 bytes",
                      report["diagnostics"][0]["message"])

    def test_expression_ast_node_limit_matches_the_compiler(self):
        limit = language.MAX_EXPRESSION_AST_NODES
        accepted = "-1" + "+1" * 20
        refused = "+".join(["1"] * 22)
        self.assertEqual(
            sum(1 for _ in ast.walk(ast.parse(accepted, mode="eval"))), limit)
        self.assertEqual(
            sum(1 for _ in ast.walk(ast.parse(refused, mode="eval"))), limit + 1)

        def program(expr: str) -> str:
            return ('<program><main><let name="x" value="'
                    f'{expr}"/><print value="x"/><halt/></main></program>')
        self.assertTrue(diagnostics.check(
            program(accepted), target="linux", file="e.html")["ok"])
        report = diagnostics.check(
            program(refused), target="linux", file="e.html")
        self.assertFalse(report["ok"])
        self.assertIn(f"expression too complex (over {limit} AST nodes)",
                      report["diagnostics"][0]["message"])

    def test_changed_expression_constants_move_the_compiler_boundary(self):
        """The parser's scalar expression check reads the language constants.

        The struct-value check is covered by StructValueExpressionLimitTests,
        which also patches the IR module's by-value imports of the constants.
        """

        def program(expr: str) -> str:
            return ('<program><main><let name="x" value="'
                    f'{expr}"/><print value="x"/><halt/></main></program>')
        original_bytes, original_nodes = (language.MAX_EXPRESSION_BYTES,
                                          language.MAX_EXPRESSION_AST_NODES)
        language.MAX_EXPRESSION_BYTES, language.MAX_EXPRESSION_AST_NODES = 11, 11
        try:
            four = "+".join(["1"] * 4)   # 11 AST nodes
            five = "+".join(["1"] * 5)   # 14 AST nodes
            self.assertEqual(sum(1 for _ in ast.walk(ast.parse(four, mode="eval"))), 11)
            self.assertTrue(diagnostics.check(
                program(four), target="linux", file="e.html")["ok"])
            nodes_report = diagnostics.check(
                program(five), target="linux", file="e.html")
            self.assertFalse(nodes_report["ok"])
            self.assertIn("expression too complex (over 11 AST nodes)",
                          nodes_report["diagnostics"][0]["message"])
            self.assertTrue(diagnostics.check(
                program("1" + " " * 10), target="linux", file="e.html")["ok"])
            bytes_report = diagnostics.check(
                program("1" + " " * 11), target="linux", file="e.html")
            self.assertFalse(bytes_report["ok"])
            self.assertIn("expression must contain 1..11 UTF-8 bytes",
                          bytes_report["diagnostics"][0]["message"])
        finally:
            (language.MAX_EXPRESSION_BYTES,
             language.MAX_EXPRESSION_AST_NODES) = original_bytes, original_nodes

    def test_documented_expression_limit_rows_match_the_published_limits(self):
        doc = (ROOT / "docs/M2_SYNTAX_BOUNDARY.md").read_text(encoding="utf-8")
        limits = diagnostics.describe()["limits"]
        for key in ("expression_bytes", "expression_ast_nodes"):
            with self.subTest(limit=key):
                self.assertIn(f"| `{key}` | {limits[key]} | {limits[key]} |", doc)


class StructValueExpressionLimitTests(unittest.TestCase):
    """L1: the IR struct-value check enforces the same expression bounds.

    ``compiler/ir.py`` ``_lower_struct_value()`` re-checks the source text of a
    whole struct value, and ``ir.py`` binds ``MAX_EXPRESSION_BYTES`` and
    ``MAX_EXPRESSION_AST_NODES`` by value at import time, so the mutation test
    patches the IR module's copies alongside the language ones.
    """

    POINT = ('<struct name="Point"><field name="x" type="i64"/>'
             '<field name="y" type="i64"/></struct>')

    def program(self, expr: str) -> str:
        return ('<program>' + self.POINT +
                '<function name="make" params="x:i64,y:i64" returns="Point">'
                '<let name="p" type="Point"/><set name="p.x" value="x"/>'
                '<set name="p.y" value="y"/><return value="p"/></function>'
                '<main><let name="a" type="Point" value="'
                + expr + '"/><print value="a.x"/><halt/></main></program>')

    @staticmethod
    def nodes(expr: str) -> int:
        return sum(1 for _ in ast.walk(ast.parse(expr, mode="eval")))

    def test_ir_binds_the_expression_constants_to_the_language_ones(self):
        self.assertEqual(ir.MAX_EXPRESSION_BYTES, language.MAX_EXPRESSION_BYTES)
        self.assertEqual(ir.MAX_EXPRESSION_AST_NODES,
                         language.MAX_EXPRESSION_AST_NODES)

    def test_struct_value_byte_limit_matches_the_compiler(self):
        limit = language.MAX_EXPRESSION_BYTES
        expression = "make(i64(1), i64(4))"
        accepted = expression + " " * (limit - len(expression))
        self.assertEqual(len(accepted.encode("utf-8")), limit)
        lower(self.program(accepted), target="linux")
        with self.assertRaises(CompileError) as caught:
            lower(self.program(accepted + " "), target="linux")
        self.assertIn(f"expression must contain 1..{limit} UTF-8 bytes",
                      str(caught.exception))

    def test_struct_value_ast_node_limit_matches_the_compiler(self):
        limit = language.MAX_EXPRESSION_AST_NODES
        accepted = "make(" + " + ".join(
            ["-i64(1)", "-i64(1)"] + ["i64(1)"] * 7) + ", i64(4))"
        refused = "make(" + " + ".join(
            ["1", "-i64(1)"] + ["i64(1)"] * 8) + ", i64(4))"
        self.assertEqual(self.nodes(accepted), limit)
        self.assertEqual(self.nodes(refused), limit + 1)
        lower(self.program(accepted), target="linux")
        with self.assertRaises(CompileError) as caught:
            lower(self.program(refused), target="linux")
        self.assertIn(f"expression too complex (over {limit} AST nodes)",
                      str(caught.exception))

    def test_changed_expression_constants_move_the_struct_value_boundary(self):
        original = (language.MAX_EXPRESSION_BYTES,
                    language.MAX_EXPRESSION_AST_NODES,
                    ir.MAX_EXPRESSION_BYTES, ir.MAX_EXPRESSION_AST_NODES)
        language.MAX_EXPRESSION_BYTES, language.MAX_EXPRESSION_AST_NODES = 20, 11
        ir.MAX_EXPRESSION_BYTES, ir.MAX_EXPRESSION_AST_NODES = 20, 11
        try:
            accepted = "make(-1+1, 4)"        # 13 bytes, 11 AST nodes
            refused = "make(-1+1+1, 4)"       # 15 bytes, 14 AST nodes
            self.assertEqual(self.nodes(accepted), 11)
            lower(self.program(accepted), target="linux")
            with self.assertRaises(CompileError) as caught:
                lower(self.program(refused), target="linux")
            self.assertIn("expression too complex (over 11 AST nodes)",
                          str(caught.exception))
            byte_ok = "make(1, 4)" + " " * (20 - len("make(1, 4)"))
            self.assertEqual(len(byte_ok.encode("utf-8")), 20)
            lower(self.program(byte_ok), target="linux")
            with self.assertRaises(CompileError) as caught:
                lower(self.program(byte_ok + " "), target="linux")
            self.assertIn("expression must contain 1..20 UTF-8 bytes",
                          str(caught.exception))
        finally:
            (language.MAX_EXPRESSION_BYTES,
             language.MAX_EXPRESSION_AST_NODES,
             ir.MAX_EXPRESSION_BYTES, ir.MAX_EXPRESSION_AST_NODES) = original


class PrintTextLimitConstantTests(unittest.TestCase):
    """L2: print_text_bytes is owned by parser_core and pinned to its check."""

    def test_describe_publishes_the_named_print_text_constant(self):
        self.assertEqual(parser_core.MAX_PRINT_TEXT_BYTES, 4096)
        self.assertEqual(diagnostics.describe()["limits"]["print_text_bytes"],
                         parser_core.MAX_PRINT_TEXT_BYTES)

    def test_print_text_limit_follows_a_changed_constant(self):
        original = parser_core.MAX_PRINT_TEXT_BYTES
        parser_core.MAX_PRINT_TEXT_BYTES = 1234
        try:
            schema = diagnostics.describe()
        finally:
            parser_core.MAX_PRINT_TEXT_BYTES = original
        self.assertEqual(schema["limits"]["print_text_bytes"], 1234)

    def test_parser_print_text_boundary_matches_the_published_limit(self):
        limit = parser_core.MAX_PRINT_TEXT_BYTES

        def kernel_print(size: int) -> str:
            return ('<kernel arch="x86_64"><onboot><print>'
                    + "a" * size + "</print></onboot></kernel>")
        self.assertTrue(diagnostics.check(
            kernel_print(limit), target="kernel", file="p.html")["ok"])
        report = diagnostics.check(
            kernel_print(limit + 1), target="kernel", file="p.html")
        self.assertFalse(report["ok"])
        self.assertIn(f"<print> must contain 1..{limit} UTF-8 bytes",
                      report["diagnostics"][0]["message"])

    def test_changed_print_text_constant_moves_the_parser_boundary(self):
        original = parser_core.MAX_PRINT_TEXT_BYTES
        parser_core.MAX_PRINT_TEXT_BYTES = 16
        try:
            def kernel_print(size: int) -> str:
                return ('<kernel arch="x86_64"><onboot><print>'
                        + "a" * size + "</print></onboot></kernel>")
            self.assertTrue(diagnostics.check(
                kernel_print(16), target="kernel", file="p.html")["ok"])
            report = diagnostics.check(
                kernel_print(17), target="kernel", file="p.html")
            self.assertFalse(report["ok"])
            self.assertIn("<print> must contain 1..16 UTF-8 bytes",
                          report["diagnostics"][0]["message"])
            self.assertEqual(
                diagnostics.describe()["limits"]["print_text_bytes"], 16)
        finally:
            parser_core.MAX_PRINT_TEXT_BYTES = original


class LinuxOverflowCodeNoteTests(unittest.TestCase):
    """F2: the Linux overflow note names each ceiling's real diagnostic code.

    The PR #602 review found that the `describe()` note for the Linux target
    ended with "Each overflow is a located HK301_BOUNDS compile error." while
    the compiler rejects several of the ceilings it lists with other codes.
    Each test here compiles the over-limit input (patching the owning constant
    where a full-size input is too heavy) and requires the observed code to be
    the one the note states, so a later drift fails the test.
    """

    MARKER = "The Linux target is an ordinary process"

    @staticmethod
    def codes(source: str, target: str = "linux") -> list[str]:
        report = diagnostics.check(source, target=target, file="overflow.html")
        return [item["code"] for item in report["diagnostics"]]

    def test_note_groups_the_ceilings_by_their_real_code(self):
        note = note_containing(self.MARKER)
        self.assertNotIn("Each overflow is a located HK301_BOUNDS compile error.",
                         note)
        self.assertIn("Over-limit counts and memory ceilings are located "
                      "HK301_BOUNDS errors", note)
        self.assertIn("Linux <switch> 4096-case ceiling (HK110_SWITCH)", note)
        self.assertIn("struct nested past 32 levels (HK202_TYPE)", note)
        self.assertIn("<print> text over 1 MiB or <repeat>/<for>/<while max> "
                      "over 2147483647 iterations (HK100_COMPILE)", note)

    def test_print_text_and_loop_ceilings_are_hk100_compile(self):
        limit = parser_core.MAX_PRINT_TEXT_BYTES  # 4096 on kernel, 1 MiB Linux
        linux_print = '<program><main><print>' + "a" * (1048576 + 1) + \
            "</print></main></program>"
        self.assertEqual(self.codes(linux_print), ["HK100_COMPILE"])
        self.assertEqual(parser_core.MAX_LINUX_LOOP_TIMES, 2147483647)
        self.assertEqual(self.codes(
            '<program><main><repeat times="2147483648"><print>x</print>'
            '</repeat></main></program>'), ["HK100_COMPILE"])
        self.assertEqual(self.codes(
            '<program><main><for name="i" from="0" to="2147483647">'
            '<print>x</print></for></main></program>'), ["HK100_COMPILE"])
        self.assertEqual(self.codes(
            '<program><main><let name="i" type="u64" value="0"/>'
            '<while max="2147483648" test="i &lt; 1"><print>x</print></while>'
            '</main></program>'), ["HK100_COMPILE"])
        # The kernel keeps the smaller 4096-byte print ceiling.
        kernel_print = ('<kernel arch="x86_64"><onboot><print>'
                        + "a" * (limit + 1) + "</print></onboot></kernel>")
        self.assertEqual(self.codes(kernel_print, "kernel"), ["HK100_COMPILE"])

    def test_linux_switch_case_ceiling_is_hk110_switch(self):
        self.assertEqual(parser_core.MAX_LINUX_SWITCH_CASES, 4096)
        cases = "".join(f'<case value="{i}"><print>{i}</print></case>'
                        for i in range(4097))
        source = ('<program><main><let name="x" type="u64" value="1"/>'
                  '<switch expr="x">' + cases + "</switch></main></program>")
        self.assertEqual(self.codes(source), ["HK110_SWITCH"])

    def test_struct_nesting_ceiling_is_hk202_type(self):
        self.assertEqual(parser_core.MAX_LINUX_STRUCT_DEPTH, 32)
        defs = '<struct name="S0"><field name="x" type="u64"/></struct>'
        for i in range(1, 34):
            defs += (f'<struct name="S{i}"><field name="p" type="S{i - 1}"/>'
                     "</struct>")
        source = ("<program>" + defs +
                  '<main><print value="1"/></main></program>')
        self.assertEqual(self.codes(source), ["HK202_TYPE"])

    def test_remaining_linux_ceilings_are_hk301_bounds(self):
        def patched(module, name, value, source):
            original = getattr(module, name)
            setattr(module, name, value)
            try:
                return self.codes(source)
            finally:
                setattr(module, name, original)

        cases = []

        # element nesting past 64 levels (real input)
        inner = ('<let name="v" type="u64" value="1"/>' + '<if test="1">' * 70
                 + '<print value="v"/>' + "</if>" * 70)
        cases.append(("nesting", self.codes(
            "<program><main>" + inner + "</main></program>")))
        # struct slots past 4096 fields (real input)
        fields = "".join(f'<field name="f{i}" type="u64"/>' for i in range(4097))
        cases.append(("struct slots", self.codes(
            '<program><struct name="S">' + fields +
            '</struct><main><print value="1"/></main></program>')))

        # The count ceilings below are driven by shrinking the owning constant
        # so the test stays fast; the message names the patched value.
        nodes = ('<program><main><print value="1"/><print value="2"/>'
                 "</main></program>")
        cases.append(("nodes",
                      patched(parser_core, "MAX_LINUX_NODES", 3, nodes)))

        functions = '<program>' + "".join(
            f'<function name="f{i}" params="" returns="u64">'
            '<return value="1"/></function>' for i in range(3)
        ) + '<main><print value="1"/></main></program>'
        cases.append(("functions",
                      patched(parser_core, "MAX_LINUX_FUNCTIONS", 2, functions)))

        structs = '<program>' + "".join(
            f'<struct name="S{i}"><field name="x" type="u64"/></struct>'
            for i in range(3)) + '<main><print value="1"/></main></program>'
        cases.append(("structs",
                      patched(parser_core, "MAX_LINUX_STRUCTS", 2, structs)))

        arrays = '<program><main>' + "".join(
            f'<array name="a{i}" type="u64" length="1"/>' for i in range(3)
        ) + '<print value="1"/></main></program>'
        cases.append(("array declarations",
                      patched(parser_core, "MAX_LINUX_ARRAY_DECLS", 2, arrays)))

        buffers = '<program><main>' + "".join(
            f'<let name="b{i}" type="bytes" length="4"/>' for i in range(3)
        ) + '<print value="1"/></main></program>'
        cases.append(("bytes declarations",
                      patched(parser_core, "MAX_BYTES_DECLS", 2, buffers)))

        big_array = ('<program><main><array name="a" type="u64" length="100"/>'
                     '<print value="1"/></main></program>')
        original_length = parser_core.MAX_LINUX_ARRAY_LENGTH
        parser_core.MAX_LINUX_ARRAY_LENGTH = 1000
        try:
            cases.append(("static budget",
                          patched(parser_core, "MAX_LINUX_STATIC_BYTES", 64,
                                  big_array)))
        finally:
            parser_core.MAX_LINUX_ARRAY_LENGTH = original_length

        local_array = ('<program><function name="f" params="" returns="u64">'
                       '<array name="a" type="u64" length="8"/>'
                       '<return value="1"/></function>'
                       '<main><print value="1"/></main></program>')
        cases.append(("stack array",
                      patched(parser_core, "MAX_LINUX_LOCAL_ARRAY_LENGTH", 4,
                              local_array)))

        chain = ('<program>'
                 '<function name="f2" params="" returns="u64">'
                 '<return value="1"/></function>'
                 '<function name="f1" params="" returns="u64">'
                 '<return value="f2()"/></function>'
                 '<function name="f0" params="" returns="u64">'
                 '<return value="f1()"/></function>'
                 '<main><let name="x" type="u64" value="f0()"/>'
                 '<print value="x"/></main></program>')
        cases.append(("call depth",
                      patched(numeric_types, "MAX_LINUX_FUNCTION_DEPTH", 2,
                              chain)))
        cases.append(("frame path",
                      patched(numeric_types, "MAX_LINUX_CHAIN_STACK", 8,
                              chain)))

        recursion = ('<program><function name="f" params="n:u64" returns="u64" '
                     'max_depth="2"><if test="n &gt; 0">'
                     '<return value="f(n - 1)"/></if>'
                     '<return value="1"/></function>'
                     '<main><let name="x" type="u64" value="f(2)"/>'
                     '<print value="x"/></main></program>')
        original_budget = (language.MAX_STACK_BUDGET,
                           parser_core.MAX_STACK_BUDGET)
        language.MAX_STACK_BUDGET = parser_core.MAX_STACK_BUDGET = 8
        try:
            cases.append(("recursion budget", self.codes(recursion)))
        finally:
            (language.MAX_STACK_BUDGET,
             parser_core.MAX_STACK_BUDGET) = original_budget

        for name, codes in cases:
            with self.subTest(ceiling=name):
                self.assertEqual(codes, ["HK301_BOUNDS"])

    def test_doc_names_the_same_exceptions(self):
        doc = (ROOT / "docs/M2_SYNTAX_BOUNDARY.md").read_text(encoding="utf-8")
        self.assertNotIn("Each ceiling fails with a located `HK301_BOUNDS` "
                         "(or the construct's own code)\nnaming the limit.\n", doc)
        self.assertIn("the Linux `<switch>` 4,096-case cap is `HK110_SWITCH`",
                      doc)
        self.assertIn("nested past 32 levels is `HK202_TYPE`", doc)
        self.assertIn("over 2,147,483,647 iterations is\n`HK100_COMPILE`", doc)


if __name__ == "__main__":
    unittest.main()
