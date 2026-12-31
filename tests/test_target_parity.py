"""M2-UX22: one HTML-shaped language, four targets — a tested parity matrix.

The repository compiles one checked language into four deliveries:

* **Linux** (``target="linux"``) — userspace C, stdout, ``int main(void)``;
* **Kernel** (``target="kernel"``) — freestanding C, port I/O, ``kernel_main``;
* **Ring3 HKEX** (``target="user"``) — the ``int 0x80`` register ABI image;
* **Browser /live/** — the *same* canonical Python front end inside Pyodide,
  then the bounded typed IR through ``site/live/x86.mjs`` to a real HKEX.

The matrix itself lives once, in ``compiler/target_matrix.py``:
``docs/TARGET_PARITY.md`` renders it and this test *drives the real front ends*
for every cell. A hand-written claim drifts (LLVM deleted its own target
feature matrix for exactly that reason), so the document, the canonical module
and the emitters must agree. "Not supported" is only acceptable as a named,
coded refusal — never a silent lowering.
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, modules, native_x86, target_matrix  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.target_matrix import (  # noqa: E402
    BOUNDED_CODES, BOUNDED_REASONS, FEATURES, FEATURE_SUPPORT, REFUSALS,
    REJECTION_CODES, STATES, TARGETS,
)
from compiler.language import CompileError  # noqa: E402
from scripts import ir_export  # noqa: E402
from scripts.build_public_browser_compiler import COMPILER_FILES, build  # noqa: E402

PARITY_DOC = ROOT / 'docs/TARGET_PARITY.md'
WORKER = ROOT / 'site/live/compiler-worker.mjs'
EDITOR = ROOT / 'site/live/editor.mjs'
#: The canonical matrix is compiler/target_matrix.py (FEATURE_SUPPORT); this
#: test only re-derives it through the real front ends and compares it with
#: docs/TARGET_PARITY.md. Keep the local alias short for the table-driven loops.
MATRIX = FEATURE_SUPPORT

DECLARATIONS = {
    'functions': ('<function name="twice" params="x:u64" returns="u64">'
                  '<return value="x * 2"/></function>'),
    'struct_equality': ('<struct name="Point"><field name="x" type="i64"/>'
                        '<field name="y" type="i64"/></struct>'),
    'bool': ('<struct name="Flag"><field name="on" type="bool"/></struct>'
             '<function name="big" params="v:u64" returns="bool">'
             '<return value="v &gt; 10"/></function>'),
    'struct_values': ('<struct name="Point"><field name="x" type="i64"/>'
                      '<field name="y" type="i64"/></struct>'
                      '<function name="make" params="x:i64,y:i64" returns="Point">'
                      '<let name="p" type="Point"/><set name="p.x" value="x"/>'
                      '<set name="p.y" value="y"/><return value="p"/></function>'
                      '<function name="sum2" params="p:Point" returns="i64">'
                      '<return value="p.x + p.y"/></function>'),
    'structs': ('<struct name="Point"><field name="x" type="i64"/>'
                '<field name="y" type="i64"/></struct>'
                '<function name="norm1" params="v:i64" returns="i64">'
                '<let name="p" type="Point"/><set name="p.x" value="v"/>'
                '<set name="p.y" value="i64(1)"/>'
                '<if test="p.x &lt; i64(0)"><return value="i64(0) - p.x + p.y"/></if>'
                '<return value="p.x + p.y"/></function>'),
    'recursion': ('<function name="fact" params="n:u64" returns="u64">'
                  '<if test="n &lt; 2"><return value="1"/></if>'
                  '<return value="n * fact(n - 1)"/></function>'),
}

BODIES = {
    'int_types': ('<let name="a" type="u32" value="u32(4294967295)"/>'
                  '<let name="b" type="i64" value="i64(-7)"/>'
                  '<print value="a"/><print value="b"/>'),
    'arithmetic': ('<print value="i64(-7) / i64(2)"/>'
                   '<print value="u64(7) % u64(3)"/>'
                   '<print value="i64(-3) * i64(4)"/>'),
    'bitwise': ('<print value="u64(6) &amp; u64(3)"/>'
                '<print value="u64(1) &lt;&lt; u64(5)"/>'
                '<print value="u64(255) &gt;&gt; u64(3)"/>'),
    'logic': ('<let name="a" value="1"/><let name="b" value="0"/>'
              '<if test="a == 1 and not (b == 1) or b == 2"><print value="7"/></if>'),
    'branches': ('<let name="n" value="2"/><if test="n == 1"><print value="11"/>'
                 '<else><print value="22"/></else></if>'),
    'branch_chain': ('<let name="n" value="2"/><if test="n == 1"><print value="11"/>'
                     '</if><elseif test="n == 2"><print value="22"/></elseif>'
                     '<elif test="n == 3"><print value="33"/></elif>'
                     '<else><print value="44"/></else>'),
    'switch': ('<let name="n" value="2"/><switch expr="n * 2">'
               '<case value="4"><print value="40"/></case>'
               '<case value="6"><print value="60"/></case>'
               '<default><print value="0"/></default></switch>'),
    'loops': ('<let name="n" type="u64" value="0"/><let name="acc" type="u64" value="0"/>'
              '<repeat times="3"><set name="acc" value="acc + 1"/></repeat>'
              '<for name="i" from="1" to="3"><set name="acc" value="acc + i"/></for>'
              '<while test="n &lt; 5" max="6"><set name="n" value="n + 1"/>'
              '<if test="n == 2"><continue/></if>'
              '<if test="n == 4"><break/></if></while>'
              '<print value="acc"/><print value="n"/>'),
    'arrays': ('<array name="xs" type="u64" length="3"/>'
               '<store name="xs" index="0" value="5"/>'
               '<store name="xs" index="1" value="9"/>'
               '<print value="xs[0] + xs[1]"/>'),
    'functions': '<print value="twice(21)"/>',
    'structs': ('<let name="p" type="Point"/><set name="p.x" value="i64(-7)"/>'
                '<set name="p.y" value="i64(3)"/>'
                '<print value="p.x * p.y"/><print value="norm1(i64(-5))"/>'),
    # A return, a by-value parameter, a whole copy, one array element and a
    # nested member read: one program every target compiles and runs.
    'struct_values': ('<let name="a" type="Point" value="make(i64(3), i64(4))"/>'
                      '<print value="sum2(a)"/>'
                      '<let name="b" type="Point" value="a"/>'
                      '<set name="b.x" value="i64(10)"/><print value="sum2(b)"/>'
                      '<array name="pts" type="Point" length="2"/>'
                      '<set name="pts[1]" value="b"/><print value="pts[1].y"/>'),
    'struct_equality': ('<let name="a" type="Point"/><let name="b" type="Point"/>'
                        '<let name="flag" type="u64" value="0"/>'
                        '<if test="a == b"><set name="flag" value="1"/></if>'
                        '<set name="b.x" value="i64(4)"/>'
                        '<if test="a != b"><set name="flag" value="2"/></if>'
                        '<print value="flag"/>'),
    'bool': ('<let name="f" type="Flag"/><set name="f.on" value="true"/>'
             '<let name="hit" type="bool" value="big(11)"/>'
             '<if test="hit and f.on"><print value="1"/></if>'
             '<if test="f.on == true"><print value="2"/></if>'),
    'text_output': '<print>bounded ascii text</print>',
    'numeric_report': '<print value="4294967296"/>',
    'input': '<input name="v" type="u64" arg="1"/><print value="v"/>',
    'read': ('<let name="buf" type="bytes" length="8"/>'
             '<let name="n" type="u64" value="0"/>'
             '<let name="done" type="bool" value="false"/>'
             '<read into="buf" count="n" mode="line" eof="done"/>'
             '<print value="n"/>'),
    'bytes': ('<let name="buf" type="bytes" length="8"/>'
              '<store name="buf" index="0" value="65"/>'
              '<print value="buf[0]"/>'
              '<print value="buf" length="1"/>'),
    'recursion': '<print value="fact(5)"/>',
}


def wrap(body: str, target: str, declarations: str = '') -> str:
    """One body, the entrypoint root that target requires.

    Every fixture ends with a text report and ``<halt/>`` so the Ring3/browser
    cells (which require a final unconditional report) are exercised by the very
    same source the kernel and Linux cells compile.
    """
    if target == 'kernel':
        return (f'<kernel arch="x86_64">{declarations}<onboot>{body}'
                '<print>ok</print><halt/></onboot></kernel>')
    return (f'<program>{declarations}<main>{body}'
            '<print>ok</print><halt/></main></program>')


def check(source: str, target: str, file: str = 'fixture.html') -> dict:
    return diagnostics.check(source, target=target, file=file)


def browser_source(feature: str) -> str:
    return wrap(BODIES[feature], 'user', DECLARATIONS.get(feature, ''))


def node_binary() -> str | None:
    candidate = os.environ.get('HTMLK_NODE') or 'node'
    return shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)


def compile_browser_hkex(source: str) -> bytes:
    """Run the shipped Node driver exactly as the Pages Worker lowers an image."""
    node = node_binary()
    if node is None:
        raise unittest.SkipTest('Node.js is required for the browser backend')
    document = ir_export.export_source(source)
    with tempfile.TemporaryDirectory() as directory:
        ir_path = Path(directory) / 'program.ir.json'
        out_path = Path(directory) / 'program.hke'
        ir_path.write_text(ir_export.to_json(document), encoding='utf-8')
        done = subprocess.run([node, str(ROOT / 'scripts/build_browser_hkex.mjs'),
                               '--ir', str(ir_path), '--out', str(out_path)],
                              cwd=ROOT, capture_output=True, text=True, timeout=120)
        if done.returncode != 0:
            raise AssertionError((done.stdout[-800:], done.stderr[-800:]))
        return out_path.read_bytes()


class MatrixDocumentTests(unittest.TestCase):
    """docs/TARGET_PARITY.md renders one matrix: compiler.target_matrix."""

    ROW = re.compile(r'^\|\s*`?([a-z_]+)`?\s*\|(.+)\|\s*$')
    HEADER = re.compile(r'^\|\s*기능\s*\|(.+)\|\s*$')
    CELLS = set(STATES)

    def documented(self) -> dict[str, dict[str, str]]:
        text = PARITY_DOC.read_text(encoding='utf-8')
        found: dict[str, dict[str, str]] = {}
        for line in text.splitlines():
            match = self.ROW.match(line.strip())
            if not match:
                continue
            cells = [cell.strip().strip('`') for cell in match.group(2).split('|')]
            if len(cells) != len(TARGETS) or not set(cells) <= self.CELLS:
                continue
            found[match.group(1)] = dict(zip(TARGETS, cells))
        return found

    def documented_header(self) -> list[str] | None:
        for line in PARITY_DOC.read_text(encoding='utf-8').splitlines():
            match = self.HEADER.match(line.strip())
            if match:
                return [cell.strip().strip('`') for cell in match.group(1).split('|')]
        return None

    def test_document_exists_and_covers_every_feature(self):
        self.assertTrue(PARITY_DOC.is_file(), 'docs/TARGET_PARITY.md is missing')
        self.assertEqual(set(self.documented()), set(FEATURE_SUPPORT),
                         'the document and compiler/target_matrix.py must list '
                         'the same features')

    def test_document_header_lists_the_canonical_targets_in_order(self):
        # documented() zips columns by TARGETS position; the header pins that
        # order so a reordered document cannot silently pass with swapped cells.
        self.assertEqual(self.documented_header(), list(TARGETS))

    def test_document_cells_match_the_canonical_matrix(self):
        documented = self.documented()
        for feature, cells in FEATURE_SUPPORT.items():
            with self.subTest(feature=feature):
                self.assertEqual(documented.get(feature), cells)

    def test_the_document_names_its_targets_codes_and_this_test(self):
        text = PARITY_DOC.read_text(encoding='utf-8')
        for token in ('Linux', 'Kernel', 'Ring3', 'Browser', 'HKEX',
                      'tests/test_target_parity.py', 'HK230_IMPORT', 'HK211_TARGET',
                      'HK210_USER_TARGET', 'HK214_USER_TEXT', 'HK203_ARRAY_SCALAR'):
            self.assertIn(token, text)


class TargetMatrixModuleTests(unittest.TestCase):
    """compiler/target_matrix.py is the single source of truth for the table."""

    def test_module_is_dependency_free(self):
        # diagnostics.py (and the browser bundle) must be able to import it
        # without a cycle: the module declares its own constants and imports
        # nothing at all.
        source = (ROOT / 'compiler/target_matrix.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = [node for node in ast.walk(tree)
                    if isinstance(node, (ast.Import, ast.ImportFrom))
                    and getattr(node, 'module', None) != '__future__']
        self.assertEqual(imported, [])
        self.assertIs(target_matrix.FEATURE_SUPPORT, FEATURE_SUPPORT)

    def test_every_row_covers_exactly_the_four_targets_and_known_states(self):
        self.assertEqual(TARGETS, ('linux', 'kernel', 'ring3', 'browser'))
        self.assertEqual(FEATURES, tuple(FEATURE_SUPPORT))
        self.assertEqual(len(FEATURES), 24)
        self.assertEqual(set(STATES), {'full', 'bounded', 'none', 'ring3'})
        for feature, cells in FEATURE_SUPPORT.items():
            with self.subTest(feature=feature):
                self.assertEqual(tuple(cells), TARGETS)
                self.assertTrue(set(cells.values()) <= set(STATES))
        # Every state the table claims is actually used somewhere.
        used = {state for cells in FEATURE_SUPPORT.values()
                for state in cells.values()}
        self.assertEqual(used, set(STATES))

    def test_target_support_returns_the_whole_table(self):
        table = target_matrix.target_support()
        self.assertEqual(table['targets'], list(TARGETS))
        self.assertEqual(table['states'], STATES)
        self.assertEqual(table['features'], FEATURE_SUPPORT)
        self.assertEqual(table['refusals'], REFUSALS)
        self.assertEqual(table['bounded_codes'],
                         {cell: list(codes) for cell, codes in BOUNDED_CODES.items()})
        self.assertEqual(table['aliases'], target_matrix.ALIASES)
        self.assertEqual(table['aliases']['ring3'], 'user')
        self.assertIn('not a compiler target', table['aliases']['browser'])
        # The result is a copy: mutating it cannot change the canonical table.
        table['features']['bytes']['linux'] = 'none'
        self.assertEqual(FEATURE_SUPPORT['bytes']['linux'], 'full')

    def test_target_support_answers_one_column_and_one_cell(self):
        for column in TARGETS:
            with self.subTest(column=column):
                self.assertEqual(target_matrix.target_support(column),
                                 {name: cells[column]
                                  for name, cells in FEATURE_SUPPORT.items()})
        self.assertEqual(target_matrix.target_support('linux', 'bytes'), 'full')
        self.assertEqual(target_matrix.target_support('kernel', 'bytes'), 'none')
        self.assertEqual(target_matrix.target_support('ring3', 'text_output'),
                         'bounded')
        self.assertEqual(target_matrix.target_support('browser', 'numeric_report'),
                         'bounded')
        self.assertEqual(target_matrix.target_support('ring3', 'halt_code'), 'ring3')
        self.assertEqual(target_matrix.target_support('browser', 'halt_code'), 'ring3')
        self.assertEqual(target_matrix.target_support('browser', 'modules'), 'none')

    def test_user_is_the_compiler_alias_of_the_ring3_column(self):
        self.assertEqual(target_matrix.canonical_target('user'), 'ring3')
        self.assertEqual(target_matrix.canonical_target('ring3'), 'ring3')
        self.assertEqual(target_matrix.canonical_target('LINUX'), 'linux')
        self.assertEqual(target_matrix.canonical_target('browser'), 'browser')
        self.assertEqual(target_matrix.target_support('user'),
                         target_matrix.target_support('ring3'))
        for feature in FEATURES:
            with self.subTest(feature=feature):
                self.assertEqual(target_matrix.support(feature, 'user'),
                                 target_matrix.support(feature, 'ring3'))
        # The alias never invents a fifth column, and an unknown target fails
        # loudly instead of returning a wrong row.
        for bad in ('', 'ring0', 'wasm', 'user2', 'browser/x'):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    target_matrix.canonical_target(bad)
        with self.assertRaises(ValueError):
            target_matrix.support('no_such_feature', 'linux')

    def test_refusals_cover_exactly_the_none_cells(self):
        none_cells = {f'{feature}.{column}'
                      for feature, cells in FEATURE_SUPPORT.items()
                      for column, state in cells.items() if state == 'none'}
        self.assertEqual(set(REFUSALS), none_cells)
        self.assertEqual(len(REFUSALS), 14)
        for key, code in REFUSALS.items():
            feature, column = key.split('.')
            with self.subTest(cell=key):
                self.assertEqual(FEATURE_SUPPORT[feature][column], 'none')
                self.assertEqual(target_matrix.refusal_code(feature, column), code)
                self.assertIn(code, REJECTION_CODES)
        # Accepted cells have no refusal code.
        self.assertIsNone(target_matrix.refusal_code('bytes', 'linux'))
        self.assertIsNone(target_matrix.refusal_code('halt_code', 'ring3'))

    def test_bounded_cells_name_their_codes_and_reasons(self):
        bounded = {f'{feature}.{column}'
                   for feature, cells in FEATURE_SUPPORT.items()
                   for column, state in cells.items() if state == 'bounded'}
        self.assertEqual(set(BOUNDED_CODES), bounded)
        self.assertEqual(set(BOUNDED_REASONS), bounded)
        for cell, codes in BOUNDED_CODES.items():
            with self.subTest(cell=cell):
                for code in codes:
                    self.assertIn(code, REJECTION_CODES)
        # #484's dedicated text-bound code names the Ring3/browser text cells.
        self.assertIn('HK214_USER_TEXT', BOUNDED_CODES['text_output.ring3'])
        self.assertIn('HK214_USER_TEXT', BOUNDED_CODES['text_output.browser'])
        # The browser bundle bound is the editor input size, refused before
        # compiling (no HK code).
        self.assertEqual(BOUNDED_CODES['library_bundle.browser'], ())
        self.assertIn('4096', BOUNDED_REASONS['library_bundle.browser'])

    def test_the_catalog_names_the_dedicated_codes_from_484(self):
        for code in ('HK211_TARGET', 'HK230_IMPORT', 'HK210_USER_TARGET',
                     'HK214_USER_TEXT', 'HK203_ARRAY_SCALAR'):
            self.assertIn(code, REJECTION_CODES)
        used = set(REFUSALS.values()) | {code for codes in BOUNDED_CODES.values()
                                         for code in codes}
        self.assertTrue(used <= set(REJECTION_CODES))
        # HK203_ARRAY_SCALAR is not a per-target cell: it refuses an array name
        # where one scalar value belongs on every target.
        self.assertNotIn('HK203_ARRAY_SCALAR', set(REFUSALS.values()))
        self.assertEqual(set(REJECTION_CODES),
                         {'HK211_TARGET', 'HK230_IMPORT', 'HK210_USER_TARGET',
                          'HK214_USER_TEXT', 'HK203_ARRAY_SCALAR'})


class RefusalWitnessTests(unittest.TestCase):
    """Every `none` cell in REFUSALS is refused by the real front end with its code."""

    def refusal_source(self, feature: str, column: str) -> tuple[str, str, str]:
        """Return (source, compiler target, file) that triggers the cell's refusal."""
        if feature == 'modules':
            # The browser editor compiles one in-memory document (editor://).
            return ('<program><import path="./lib/math.html"/><main>'
                    '<print>ok</print><halt/></main></program>',
                    'user', 'editor://htmlk-program.html')
        target = target_matrix.COMPILER_TARGET[column]
        if feature == 'halt_code':
            source = wrap('', target).replace('<halt/>', '<halt code="3"/>')
            return source, target, 'fixture.html'
        if feature == 'read':
            # <read> goes first so the refusal names <read> itself.
            body = ('<read into="buf" count="n" mode="line"/>'
                    '<let name="buf" type="bytes" length="8"/>'
                    '<let name="n" type="u64" value="0"/>'
                    '<print value="n"/>')
            return wrap(body, target), target, 'fixture.html'
        return (wrap(BODIES[feature], target, DECLARATIONS.get(feature, '')),
                target, 'fixture.html')

    def test_every_refused_cell_reports_its_canonical_code(self):
        for key, code in REFUSALS.items():
            feature, column = key.split('.')
            if column == 'browser' and feature != 'modules':
                # input/read/bytes/recursion on browser go through the same
                # target="user" gate as ring3, which the ring3 witness already
                # drives. Only the browser-only modules refusal has its own path.
                continue
            source, target, file = self.refusal_source(feature, column)
            with self.subTest(cell=key, target=target):
                result = check(source, target, file=file)
                self.assertFalse(result['ok'], f'{key} compiled but is refused')
                diagnostic = result['diagnostics'][0]
                self.assertEqual(diagnostic['code'], code)
                self.assertIn(code, REJECTION_CODES)
                self.assertIsNotNone(diagnostic['hint'])


class CapabilityTargetParityTests(unittest.TestCase):
    """The scattered capability target lists agree with the canonical matrix."""

    def setUp(self):
        self.capabilities = diagnostics.capabilities()

    def columns_in(self, state: str, feature: str) -> list[str]:
        return [column for column in TARGETS
                if FEATURE_SUPPORT[feature][column] == state]

    def compiler_names(self, columns: list[str]) -> list[str]:
        return [target_matrix.COMPILER_TARGET[column] for column in columns
                if column in target_matrix.COMPILER_TARGET]

    def test_linux_only_lists_match_the_full_cells(self):
        for feature in ('bytes', 'read', 'input', 'recursion'):
            with self.subTest(feature=feature):
                self.assertEqual(self.capabilities[feature]['targets'],
                                 self.columns_in('full', feature))
                self.assertEqual(self.capabilities[feature]['targets'], ['linux'])
        # The four Linux-only rows all name the same column set.
        sets = {tuple(self.capabilities[f]['targets'])
                for f in ('bytes', 'read', 'input', 'recursion')}
        self.assertEqual(len(sets), 1)

    def test_recursion_bounded_targets_are_the_refused_compiler_targets(self):
        self.assertEqual(
            self.capabilities['recursion']['bounded_targets'],
            self.compiler_names(self.columns_in('none', 'recursion')))
        self.assertEqual(self.capabilities['recursion']['bounded_targets'],
                         ['kernel', 'user'])

    def test_halt_code_targets_are_the_cells_with_an_exit_status(self):
        accepted = [column for column in TARGETS
                    if FEATURE_SUPPORT['halt_code'][column] in ('full', 'ring3')]
        self.assertEqual(self.capabilities['halt_code']['targets'],
                         self.compiler_names(accepted))
        self.assertEqual(self.capabilities['halt_code']['targets'],
                         ['linux', 'user'])

    def test_print_bounds_follow_the_bounded_report_cells(self):
        bounded = [column for column in TARGETS
                   if FEATURE_SUPPORT['text_output'][column] != 'full']
        self.assertEqual(bounded, ['ring3', 'browser'])
        self.assertEqual(
            self.capabilities['print']['newline_false_targets'],
            self.columns_in('full', 'text_output'))
        self.assertEqual(
            self.capabilities['print']['newline_false_targets'],
            self.columns_in('full', 'numeric_report'))
        # stream="stderr" is a Linux-only channel like the Linux-only rows.
        self.assertEqual(self.capabilities['print']['stderr_targets'],
                         self.capabilities['input']['targets'])

    def test_capabilities_publishes_the_canonical_target_support_table(self):
        published = self.capabilities['target_support']
        self.assertEqual(published, target_matrix.target_support())
        self.assertEqual(diagnostics.describe()['capabilities']['target_support'],
                         published)
        self.assertEqual(published['features'], FEATURE_SUPPORT)
        self.assertEqual(published['refusals'], REFUSALS)
        self.assertEqual(published['bounded_codes'],
                         {cell: list(codes) for cell, codes in BOUNDED_CODES.items()})
        # It is a copy: mutating the published block leaves the canonical table
        # and the next describe() untouched.
        published['features']['bytes']['linux'] = 'none'
        self.assertEqual(FEATURE_SUPPORT['bytes']['linux'], 'full')
        self.assertEqual(
            diagnostics.capabilities()['target_support']['features']['bytes']['linux'],
            'full')

    def test_compact_describe_json_stays_under_the_public_grammar_cap(self):
        # capabilities.target_support adds the whole 24 x 4 matrix to describe();
        # the published htmlk-language.json (describe() + two hashes, compact
        # sorted JSON) must still fit the 32 KiB bound.
        from scripts.build_public_language_grammar import MAX_PUBLIC_GRAMMAR_BYTES
        payload = json.dumps(diagnostics.describe(), ensure_ascii=False,
                             sort_keys=True, separators=(',', ':'))
        self.assertLess(len(payload.encode('utf-8')), MAX_PUBLIC_GRAMMAR_BYTES)

    def test_llms_txt_summary_is_derived_from_the_matrix(self):
        from scripts import build_llms_txt
        summary = build_llms_txt.render()
        self.assertIn('- Target support parity (compiler/target_matrix.py;', summary)
        for cell, code in REFUSALS.items():
            self.assertIn(f'{code}=[', summary)
            self.assertIn(cell, summary)
        for cell, codes in BOUNDED_CODES.items():
            self.assertIn(cell, summary)
            for code in codes:
                self.assertIn(code, summary)
        committed = (ROOT / 'site/llms.txt').read_text(encoding='utf-8')
        self.assertIn('- Target support parity (compiler/target_matrix.py;', committed)


class LanguageParityTests(unittest.TestCase):
    """Every cell is driven through the real front end for that target."""

    def test_supported_cells_compile_on_the_targets_that_claim_them(self):
        for feature, cells in MATRIX.items():
            if feature in ('modules', 'library_bundle', 'halt_code', 'diagnostics'):
                continue
            body = BODIES[feature]
            declarations = DECLARATIONS.get(feature, '')
            for target, entry in (('linux', 'int main(void)'),
                                  ('kernel', 'void kernel_main(void)')):
                if cells[target] == 'none':
                    continue
                with self.subTest(feature=feature, target=target):
                    generated = compile_html(wrap(body, target, declarations),
                                            target=target)
                    if target == 'linux' and 'arg="' in body:
                        # argv access needs the process arguments in main.
                        self.assertIn('int main(int argc, char **argv)', generated)
                    else:
                        self.assertIn(entry, generated)
                    self.assertTrue(check(wrap(body, target, declarations),
                                          target)['ok'])
            for target in ('ring3', 'browser'):
                if cells[target] == 'none':
                    continue
                with self.subTest(feature=feature, target=target):
                    source = wrap(body, 'user', declarations)
                    generated = compile_html(source, target='user')
                    self.assertIn('__attribute__((noreturn)) void htmlk_user_main(void)',
                                  generated)
                    self.assertTrue(check(source, 'user')['ok'])

    def test_structs_lower_with_one_slot_layout_on_all_three_c_targets(self):
        body = BODIES['structs']
        declarations = DECLARATIONS['structs']
        for target in ('linux', 'kernel', 'user'):
            with self.subTest(target=target):
                generated = compile_html(wrap(body, target, declarations), target=target)
                self.assertIn('struct htmlk_struct_Point { uint64_t htmlk_f_x; '
                              'uint64_t htmlk_f_y; };', generated)
                # The canonical slot form: signed fields sign-extended, never a
                # type-punned 32-bit store.
                self.assertIn('htmlk_f_x = (uint64_t)(int64_t)(', generated)

    def test_input_is_linux_only_and_refused_by_name_elsewhere(self):
        body = BODIES['input']
        linux = wrap(body, 'linux')
        self.assertTrue(check(linux, 'linux')['ok'])
        self.assertIn('int main(int argc, char **argv)',
                      compile_html(linux, target='linux'))
        for target in ('kernel', 'user'):
            with self.subTest(target=target):
                source = wrap(body, target)
                result = check(source, target)
                self.assertFalse(result['ok'])
                self.assertEqual(result['diagnostics'][0]['code'], 'HK211_TARGET')
                self.assertIn('only supported on the Linux target',
                              result['diagnostics'][0]['message'])
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    if target == 'kernel':
                        native_x86.compile_kernel_source(source)
                    else:
                        native_x86.compile_user_source(source)
        # The kernel native object refuses it through the same front end.
        with self.assertRaisesRegex(CompileError,
                                    'only supported on the Linux target'):
            native_x86.compile_kernel_source(wrap(body, 'kernel'))

    def test_read_is_linux_only_and_refused_by_name_elsewhere(self):
        body = BODIES['read']
        linux = wrap(body, 'linux')
        self.assertTrue(check(linux, 'linux')['ok'])
        self.assertIn('htmlk_read_line(', compile_html(linux, target='linux'))
        for target in ('kernel', 'user'):
            with self.subTest(target=target):
                # <read> is placed first so the refusal names <read> itself
                # (a preceding bytes <let> would be refused on its own).
                refuse_body = ('<read into="buf" count="n" mode="line"/>'
                               '<let name="buf" type="bytes" length="8"/>'
                               '<let name="n" type="u64" value="0"/>'
                               '<print value="n"/>')
                source = wrap(refuse_body, target)
                result = check(source, target)
                self.assertFalse(result['ok'])
                self.assertEqual(result['diagnostics'][0]['code'], 'HK211_TARGET')
                self.assertIn('only supported on the Linux target',
                              result['diagnostics'][0]['message'])
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    if target == 'kernel':
                        native_x86.compile_kernel_source(source)
                    else:
                        native_x86.compile_user_source(source)

    def test_bytes_is_linux_only_and_refused_by_name_elsewhere(self):
        body = BODIES['bytes']
        linux = wrap(body, 'linux')
        self.assertTrue(check(linux, 'linux')['ok'])
        self.assertIn('uint8_t htmlk_v_buf[8]', compile_html(linux, target='linux'))
        for target in ('kernel', 'user'):
            with self.subTest(target=target):
                source = wrap(body, target)
                result = check(source, target)
                self.assertFalse(result['ok'])
                self.assertEqual(result['diagnostics'][0]['code'], 'HK211_TARGET')
                self.assertIn('only supported on the Linux target',
                              result['diagnostics'][0]['message'])
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    if target == 'kernel':
                        native_x86.compile_kernel_source(source)
                    else:
                        native_x86.compile_user_source(source)

    def test_halt_code_runs_on_linux_and_ring3_and_kernel_refuses(self):
        source = wrap('', 'kernel').replace('<halt/>', '<halt code="3"/>')
        result = check(source, 'kernel')
        self.assertFalse(result['ok'])
        self.assertEqual(result['diagnostics'][0]['code'], 'HK211_TARGET')
        linux = wrap('', 'linux').replace('<halt/>', '<halt code="3"/>')
        self.assertTrue(check(linux, 'linux')['ok'])
        self.assertIn('fflush(stdout) == EOF || ferror(stdout) ? 1 : 3',
                      compile_html(linux, target='linux'))
        source = ('<program><main><print>ok</print><halt code="3"/>'
                  '</main></program>')
        generated = compile_html(source, target='user')
        self.assertIn('htmlk_user_call(UINT64_C(1), UINT64_C(3));', generated)

    def test_front_ends_accept_halt_code_through_the_same_ir(self):
        source = ('<program><main><print>ok</print><halt code="3"/>'
                  '</main></program>')
        document = ir_export.export_source(source)
        self.assertEqual(document['entry'][-1]['kind'], 'halt')
        self.assertEqual(document['entry'][-1]['code'], 3)

    def test_a_struct_parameter_reaches_every_target(self):
        """M2-UX28: the last struct boundary is closed, not documented."""
        source = ('<program><struct name="Point"><field name="x" type="i64"/>'
                  '<field name="y" type="i64"/></struct>'
                  '<function name="sum2" params="p:Point" returns="i64">'
                  '<return value="p.x + p.y"/></function><main>'
                  '<let name="a" type="Point"/><set name="a.x" value="i64(3)"/>'
                  '<set name="a.y" value="i64(4)"/><print value="sum2(a)"/>'
                  '<print>ok</print><halt/></main></program>')
        self.assertTrue(check(source, 'linux')['ok'])
        # Generated C and the direct machine-code backends carry the parameter.
        native_x86.compile_source(source)
        native_x86.compile_user_source(source)
        # The browser IR schema carries the same whole value since M2-UX28.
        document = ir_export.export_source(source)
        self.assertEqual(document['functions'][0]['params'][0]['type']['kind'], 'struct')
        call = [node for node in document['entry']
                if node['kind'] == 'print_value'][0]['value']
        self.assertEqual(call['args'][0]['type'], 'struct:Point')

    def test_mod_imports_resolve_for_every_file_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'lib').mkdir()
            (root / 'lib/math.html').write_text(
                '<function name="sq" params="x:u64" returns="u64">'
                '<return value="x * x"/></function>', encoding='utf-8')
            program = ('<program><import path="./lib/math.html"/><main>'
                       '<print value="sq(6)"/><print>ok</print><halt/>'
                       '</main></program>')
            kernel_program = ('<kernel arch="x86_64"><import path="./lib/math.html"/>'
                              '<onboot><print value="sq(6)"/><print>ok</print>'
                              '<halt/></onboot></kernel>')
            for target, source in (('linux', program), ('user', program),
                                   ('kernel', kernel_program)):
                with self.subTest(target=target):
                    path = root / f'app-{target}.html'
                    path.write_text(source, encoding='utf-8')
                    result = check(source, target, file=str(path))
                    self.assertTrue(result['ok'], result['diagnostics'])
                    self.assertEqual(len(result['modules']), 1)

    def test_a_single_document_compile_refuses_modules_by_name(self):
        source = ('<program><import path="./lib/math.html"/><main>'
                  '<print>ok</print><halt/></main></program>')
        result = check(source, 'user', file='editor://htmlk-program.html')
        self.assertFalse(result['ok'])
        self.assertEqual(result['diagnostics'][0]['code'], 'HK230_IMPORT')


class PrivilegeBoundTests(unittest.TestCase):
    """Bounded cells refuse exactly what the document says they refuse."""

    def test_report_budget_is_a_browser_bound_only(self):
        # Owner decision 2026-12-31: timed Ring3 streams reports; the browser
        # /live/ guest (no x2APIC user timer) keeps the 8-report budget.
        body = ''.join('<print value="1"/>' for _ in range(9))
        browser, _ = diagnostics.check_with_c(wrap(body, 'user'), target='user',
                                  file='editor://x.html', untimed=True)
        self.assertFalse(browser['ok'])
        self.assertEqual(browser['diagnostics'][0]['code'], 'HK210_USER_TARGET')
        for target in ('linux', 'kernel', 'user'):
            with self.subTest(target=target):
                self.assertTrue(check(wrap(body, target), target)['ok'])

    def test_text_bounds_are_a_ring3_bound_only(self):
        body = '<print>가나다</print>'
        user = check(wrap(body, 'user'), 'user')
        self.assertFalse(user['ok'])
        self.assertIn('ASCII', user['diagnostics'][0]['message'])
        self.assertEqual(user['diagnostics'][0]['code'], 'HK214_USER_TEXT')
        self.assertIn('--target linux', user['diagnostics'][0]['hint'])
        for target in ('linux', 'kernel'):
            with self.subTest(target=target):
                self.assertTrue(check(wrap(body, target), target)['ok'])
        # 95 printable ASCII bytes (+ the final LF) is the bound itself; one
        # more byte is the same named Ring3-only refusal.
        self.assertTrue(check(wrap('<print>' + 'a' * 95 + '</print>', 'user'),
                               'user')['ok'])
        over = check(wrap('<print>' + 'a' * 96 + '</print>', 'user'), 'user')
        self.assertFalse(over['ok'])
        self.assertEqual(over['diagnostics'][0]['code'], 'HK214_USER_TEXT')
        self.assertIn('ASCII', over['diagnostics'][0]['message'])

    def test_ring3_needs_a_final_report_before_halt(self):
        # A declaration between the last report and <halt/> is legal everywhere
        # except Ring3, where the final top-level report must be unconditional
        # and immediately precede the halt.
        source = ('<program><main><print value="1"/>'
                  '<let name="x" value="2"/><halt/></main></program>')
        result = check(source, 'user')
        self.assertFalse(result['ok'])
        self.assertIn('final unconditional top-level <print>',
                      result['diagnostics'][0]['message'])
        self.assertTrue(check(source, 'linux')['ok'])


class BrowserBundleTests(unittest.TestCase):
    """The published Worker bundle is the canonical compiler, all of it."""

    def worker_files(self) -> list[str]:
        text = WORKER.read_text(encoding='utf-8')
        match = re.search(r'const FILES = \[(.*?)\];', text, re.S)
        self.assertIsNotNone(match, 'the Worker must declare its compiler files')
        return re.findall(r"'([^']+)'", match.group(1))

    def test_worker_publishes_exactly_the_canonical_modules(self):
        self.assertEqual(self.worker_files(), list(COMPILER_FILES),
                         'site/live/compiler-worker.mjs and '
                         'scripts/build_public_browser_compiler.py disagree')

    def test_modules_and_ir_are_published_because_diagnostics_imports_them(self):
        self.assertIn('modules.py', COMPILER_FILES)
        self.assertIn('modules.py', self.worker_files())
        source = (ROOT / 'compiler/diagnostics.py').read_text(encoding='utf-8')
        self.assertIn('from . import ir, modules', source)
        supplemental = (ROOT / 'scripts/build_public_browser_compiler.py').read_text(
            encoding='utf-8')
        self.assertIn("'compiler/ir.py': ('ir.py', 'compiler/ir.py')", supplemental)

    def test_target_matrix_is_published_because_diagnostics_imports_it(self):
        # PR-M2b: capabilities()["target_support"] makes diagnostics.py import
        # compiler.target_matrix, so the /live/ bundle must carry it too.
        self.assertIn('target_matrix.py', COMPILER_FILES)
        self.assertIn('target_matrix.py', self.worker_files())
        source = (ROOT / 'compiler/diagnostics.py').read_text(encoding='utf-8')
        self.assertIn('from . import ir, modules, target_matrix', source)
        self.assertIn('"target_support": target_matrix.target_support()', source)

    def test_published_bundle_alone_imports_diagnostics_and_answers_target_support(self):
        # Lay the published files out the way Pyodide's virtual FS receives
        # them and import the canonical diagnostics in an isolated interpreter
        # (-I: no repository path on sys.path, no site packages). A missing
        # target_matrix.py would fail this import, as it would in /live/.
        with tempfile.TemporaryDirectory() as directory:
            staged = Path(directory) / 'staged'
            manifest = build(staged)
            layout = Path(directory) / 'htmlk'
            (layout / 'compiler').mkdir(parents=True)
            for name in manifest['files']:
                (layout / 'compiler' / name).write_bytes((staged / name).read_bytes())
            for repository_path in manifest['supplemental']:
                destination = layout / repository_path
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes((staged / Path(repository_path).name).read_bytes())
            script = (
                'import json, sys\n'
                'sys.path.insert(0, {layout!r})\n'
                'from compiler import diagnostics, target_matrix\n'
                'schema = diagnostics.describe()\n'
                'assert schema["capabilities"]["target_support"] == '
                'target_matrix.target_support()\n'
                'print(json.dumps(schema["capabilities"]["target_support"], '
                'sort_keys=True))\n'
            ).format(layout=str(layout))
            done = subprocess.run([sys.executable, '-I', '-c', script],
                                  cwd=str(layout), capture_output=True, text=True,
                                  timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr[-800:])
            self.assertEqual(json.loads(done.stdout), target_matrix.target_support())


    def test_published_manifest_matches_the_worker_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = build(Path(directory))
        self.assertEqual(set(manifest['files']), set(self.worker_files()))
        text = WORKER.read_text(encoding='utf-8')
        self.assertIn(f'const SCHEMA_VERSION = {manifest["schema_version"]};', text)
        self.assertIn(f"pyodide_version !== '{manifest['pyodide_version']}'", text)
        self.assertIn(f"meta.target !== '{manifest['target']}'", text)


class BrowserBackendTests(unittest.TestCase):
    """The browser IR schema and its code generator carry the same language."""

    def setUp(self):
        if node_binary() is None:
            self.skipTest('Node.js is required for the browser backend')

    def test_the_ir_schema_carries_struct_declarations_and_fields(self):
        document = ir_export.export_source(browser_source('structs'))
        entry = document['entry']
        declared = [node for node in entry if node['kind'] == 'struct_decl']
        self.assertEqual(len(declared), 1)
        self.assertEqual(declared[0]['binding']['type']['kind'], 'struct')
        self.assertEqual([field['name']
                          for field in declared[0]['binding']['type']['fields']],
                         ['x', 'y'])
        writes = [node for node in entry if node['kind'] == 'set_field']
        self.assertEqual([(node['index'], node['field']) for node in writes],
                         [(0, 'x'), (1, 'y')])
        reads = [node['value'] for node in entry
                 if node['kind'] == 'print_value' and node['value']['kind'] == 'binary']
        self.assertTrue(any(operand['kind'] == 'struct_field'
                            for node in reads for operand in (node['left'], node['right'])))

    def test_every_supported_feature_builds_a_valid_hkex(self):
        for feature, cells in MATRIX.items():
            if feature in ('modules', 'library_bundle', 'halt_code', 'diagnostics'):
                continue
            if cells['browser'] == 'none':
                continue
            with self.subTest(feature=feature):
                image = compile_browser_hkex(browser_source(feature))
                self.assertEqual(image[:4], b'HKEX')
                self.assertEqual(len(image),
                                 32 + int.from_bytes(image[12:16], 'little'))

    def test_struct_field_reads_keep_their_signed_width(self):
        image = compile_browser_hkex(
            (ROOT / 'examples/user-programs/html-struct-report.html').read_text(
                encoding='utf-8'))
        code = image[32:]
        # movsxd rax, eax sign-extends an i32 field read; the high 64-bit constant
        # proves the i64 write kept its canonical sign-extended slot form.
        self.assertIn(b'\x48\x63\xc0', code)
        self.assertIn(b'\x48\xb8\xf9\xff\xff\xff\xff\xff\xff\xff', code)

    def test_the_shipped_backend_refuses_unknown_struct_fields(self):
        document = ir_export.export_source(browser_source('structs'))
        document['entry'][1]['index'] = 2           # outside Point's two fields
        with tempfile.TemporaryDirectory() as directory:
            ir_path = Path(directory) / 'program.ir.json'
            out_path = Path(directory) / 'program.hke'
            ir_path.write_text(json.dumps(document), encoding='utf-8')
            done = subprocess.run(
                [node_binary(), str(ROOT / 'scripts/build_browser_hkex.mjs'),
                 '--ir', str(ir_path), '--out', str(out_path)],
                cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertNotEqual(done.returncode, 0,
                            'an out-of-range field index was accepted')


class RuntimeOracleTests(unittest.TestCase):
    """Real execution of the browser bytes where a CPU oracle exists."""

    def test_the_unicorn_oracle_executes_the_struct_program(self):
        if node_binary() is None:
            self.skipTest('Node.js is required for the browser backend')
        try:
            import unicorn  # noqa: F401
        except ImportError:
            self.skipTest('unicorn is not installed')
        done = subprocess.run([sys.executable,
                               str(ROOT / 'scripts/test_browser_hkex_cpu.py')],
                              cwd=ROOT, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, (done.stdout[-1200:], done.stderr[-1200:]))
        self.assertIn('BROWSER_HKEX_CPU_PASS html-struct-report', done.stdout)

    def test_struct_edge_semantics_match_the_native_backend(self):
        """Two independent backends, one language: the same bytes' worth of meaning.

        The Linux ELF runs directly on an x86-64 host (CI has one, and it needs
        no C toolchain). The browser HKEX runs on Unicorn in a child process —
        the kernel's own two-page layout — because a long unittest process can
        exhaust the QEMU translator buffer that Unicorn reserves.
        """
        if not (sys.platform.startswith('linux') and os.uname().machine == 'x86_64'):
            self.skipTest('needs an x86-64 Linux host for the native backend')
        try:
            import unicorn  # noqa: F401
        except ImportError:
            self.skipTest('unicorn is not installed')
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            cases = {}
            for name, (source, expected) in EDGE_CASES.items():
                path = work / f'{name}.html'
                path.write_text(source, encoding='utf-8')
                cases[name] = {'source': str(path), 'expected': expected.decode()}
                binary = work / f'{name}.native'
                native_x86.compile_source(source).write(binary)
                binary.chmod(0o755)
                done = subprocess.run([str(binary)], capture_output=True, timeout=60)
                with self.subTest(case=name, backend='native-linux'):
                    self.assertEqual((done.returncode, done.stdout), (0, expected))
            script = work / 'oracle.py'
            script.write_text(ORACLE_SCRIPT, encoding='utf-8')
            payload = work / 'cases.json'
            payload.write_text(json.dumps(cases), encoding='utf-8')
            done = subprocess.run([sys.executable, str(script), str(payload)],
                                  cwd=ROOT, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, (done.stdout[-1500:], done.stderr[-1500:]))
        for name in EDGE_CASES:
            self.assertIn(f'PASS {name}', done.stdout)


#: Runs in a fresh interpreter: the shipped browser backend produces the image,
#: the shipped oracle executes those very bytes under the kernel's page layout.
ORACLE_SCRIPT = '''
import json, gc, pathlib, sys
sys.path.insert(0, '__ROOT__')
sys.path.insert(0, '__SCRIPTS__')
from scripts.build_browser_hkex import build
from test_browser_hkex_cpu import run
cases = json.loads(pathlib.Path(sys.argv[1]).read_text())
status = 0
for name, case in cases.items():
    image = pathlib.Path(sys.argv[1]).parent / (name + '.hke')
    build(pathlib.Path(case['source']), image)
    state = run(image.read_bytes())
    # Each Uc holds hook closures that reference it; release them before the
    # next emulator instance reserves its own translator buffer.
    gc.collect()
    rendered = ''.join(str(value) + chr(10) for value, _signed in state['reports'])
    rendered += ''.join(payload.decode('latin-1') for payload in state['texts'])
    expected = case['expected']
    if state['fault'] is not None or rendered != expected or state['exit'] != 0:
        print('FAIL', name, state['fault'], repr(rendered), repr(expected))
        status = 1
    else:
        print('PASS', name)
raise SystemExit(status)
'''.replace('__ROOT__', str(ROOT)).replace('__SCRIPTS__', str(ROOT / 'scripts'))


EDGE_CASES = {
    # Eight mixed-width fields: every slot keeps its canonical form and each
    # width wraps on its own boundary, like the generated C.
    'eight_fields': (
        '<program><struct name="Mix"><field name="a" type="u32"/>'
        '<field name="b" type="u64"/><field name="c" type="i32"/>'
        '<field name="d" type="i64"/><field name="e" type="u32"/>'
        '<field name="f" type="u64"/><field name="g" type="i32"/>'
        '<field name="h" type="i64"/></struct><main>'
        '<let name="m" type="Mix"/>'
        '<set name="m.a" value="u32(4294967295)"/>'
        '<set name="m.b" value="u64(18446744073709551615)"/>'
        '<set name="m.c" value="i32(-2147483648)"/>'
        '<set name="m.d" value="i64(-9223372036854775808)"/>'
        '<set name="m.e" value="m.a + u32(2)"/>'
        '<set name="m.f" value="m.b + u64(2)"/>'
        '<set name="m.g" value="m.c - i32(1)"/>'
        '<set name="m.h" value="m.d - i64(1)"/>'
        '<print value="m.e"/><print value="m.f"/><print value="m.g"/>'
        '<print value="m.h"/><print>mix ok</print><halt/></main></program>',
        b'1\n1\n2147483647\n9223372036854775807\nmix ok\n'),
    # A struct local inside a loop body and an if body, passed to a function,
    # next to an array in the same frame.
    'nested_scopes': (
        '<program><struct name="P"><field name="x" type="u64"/>'
        '<field name="y" type="u64"/></struct>'
        '<function name="sum2" params="a:u64,b:u64" returns="u64">'
        '<return value="a + b"/></function><main>'
        '<let name="n" type="u64" value="0"/><let name="acc" type="u64" value="0"/>'
        '<repeat times="3"><let name="p" type="P"/><set name="p.x" value="n"/>'
        '<set name="p.y" value="n + 1"/>'
        '<set name="acc" value="acc + sum2(p.x, p.y)"/>'
        '<set name="n" value="n + 1"/></repeat>'
        '<if test="acc == 9"><let name="q" type="P"/>'
        '<set name="q.x" value="acc"/><print value="q.x"/></if>'
        '<array name="xs" type="u64" length="2"/>'
        '<store name="xs" index="0" value="acc"/>'
        '<print value="xs[0]"/><print>scope ok</print><halt/></main></program>',
        b'9\n9\nscope ok\n'),
    # A signed 32-bit field: read sign-extends, conversion widens, comparison and
    # self-multiplication stay inside the declared width.
    'signed_field': (
        '<program><struct name="Acc"><field name="v" type="i32"/></struct><main>'
        '<let name="a" type="Acc"/><set name="a.v" value="i32(-3)"/>'
        '<print value="i64(a.v) * i64(2)"/>'
        '<if test="a.v &lt; i32(0)"><print value="1"/></if>'
        '<set name="a.v" value="a.v * a.v"/><print value="a.v"/>'
        '<print>sign ok</print><halt/></main></program>',
        b'-6\n1\n9\nsign ok\n'),
}


class LibraryBundleParityTests(unittest.TestCase):
    """`--library` composition reaches every target, the browser included."""

    BODY = '<print value="extra(41)"/>'
    LIBRARY = ('<function name="extra" params="x:u64" returns="u64">'
               '<return value="x + 1"/></function>')

    def bundle(self, directory: Path, target: str, body: str | None = None,
               library: str | None = None) -> str:
        app = directory / 'app.html'
        app.write_text(wrap(body if body is not None else self.BODY, target),
                       encoding='utf-8')
        lib = directory / 'lib.html'
        lib.write_text(library if library is not None else self.LIBRARY,
                       encoding='utf-8')
        out = directory / f'bundle-{target}.html'
        done = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/htmlk.py'), 'bundle', str(app),
             '--library', str(lib), '--target', target, '--out', str(out)],
            cwd=ROOT, capture_output=True, text=True, timeout=180)
        self.assertEqual(done.returncode, 0, (done.stdout[-800:], done.stderr[-800:]))
        return out.read_text(encoding='utf-8')

    def test_every_file_target_compiles_the_bundled_document(self):
        for target in ('linux', 'kernel', 'user'):
            with self.subTest(target=target):
                with tempfile.TemporaryDirectory() as directory:
                    text = self.bundle(Path(directory), target)
                self.assertEqual(modules.scan(text).imports, ())
                emitted = compile_html(text, target=target)
                self.assertIn('htmlk_fn_extra', emitted)

    def test_the_bundled_program_really_runs_on_linux(self):
        if not (sys.platform.startswith('linux') and os.uname().machine == 'x86_64'):
            self.skipTest('needs an x86-64 Linux host for the direct backend')
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            text = self.bundle(work, 'linux')
            binary = work / 'bundled'
            native_x86.compile_source(text).write(binary)
            done = subprocess.run([str(binary)], capture_output=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (0, b'42\nok\n'))

    def test_the_browser_cell_is_bounded_by_the_editor_input_size(self):
        """A bundle is one document, so the workbench's input bound is the limit."""
        limit = int(re.search(r'export const SOURCE_LIMIT = (\d+);',
                              EDITOR.read_text(encoding='utf-8')).group(1))
        self.assertIn(f'const MAX_EDITOR_BYTES = {limit};',
                      WORKER.read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            text = self.bundle(Path(directory), 'user')
        self.assertEqual(MATRIX['library_bundle']['browser'], 'bounded')
        # A bundle that fits the editor is one target-"user" document, so the
        # browser front end and its code generator carry it.
        self.assertLessEqual(len(text.encode('utf-8')), limit)
        self.assertTrue(ir_export.export_source(text)['entry'])
        if node_binary() is not None:
            self.assertEqual(compile_browser_hkex(text)[:4], b'HKEX')
        # Above the bound the workbench refuses the source before compiling;
        # that refusal lives in its own test (scripts/test_live_editor.mjs).
        self.assertGreater(len(text.encode('utf-8') * 40), limit)

    def test_a_library_may_hold_no_import_and_the_documentation_says_so(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / 'app.html'
            app.write_text(wrap(self.BODY, 'linux'), encoding='utf-8')
            lib = Path(directory) / 'lib.html'
            lib.write_text('<import path="./other.html"/>\n' + self.LIBRARY,
                           encoding='utf-8')
            done = subprocess.run(
                [sys.executable, str(ROOT / 'scripts/htmlk.py'), 'bundle',
                 str(app), '--library', str(lib), '--target', 'linux',
                 '--out', str(Path(directory) / 'out.html')],
                cwd=ROOT, capture_output=True, text=True, timeout=180)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('HK230_IMPORT', done.stdout + done.stderr)
        self.assertIn('must not declare <import>', done.stdout + done.stderr)


class NativeBackendParityTests(unittest.TestCase):
    """The direct machine-code backends accept the same language subset."""

    def test_every_supported_feature_compiles_without_a_c_toolchain(self):
        for feature, cells in MATRIX.items():
            if feature in ('modules', 'library_bundle', 'halt_code', 'diagnostics'):
                continue
            body = BODIES[feature]
            declarations = DECLARATIONS.get(feature, '')
            for backend, matrix_key, wrap_target in (
                    ('linux', 'linux', 'linux'),
                    ('ring3', 'ring3', 'user'),
                    ('kernel', 'kernel', 'kernel')):
                if cells[matrix_key] == 'none':
                    continue
                with self.subTest(feature=feature, backend=backend):
                    source = wrap(body, wrap_target, declarations)
                    if backend == 'linux':
                        native_x86.compile_source(source)
                    elif backend == 'ring3':
                        native_x86.compile_user_source(source)
                    else:
                        native_x86.compile_kernel_source(source)


class SharedDiagnosticsTests(unittest.TestCase):
    """One catalog: the same broken source reports the same code everywhere."""

    def test_unknown_tag_reports_hk101_on_every_target(self):
        source = '<program><main><bogus/><print>ok</print><halt/></main></program>'
        kernel_source = ('<kernel arch="x86_64"><onboot><bogus/><print>ok</print>'
                         '<halt/></onboot></kernel>')
        for target, source_text in (('linux', source), ('user', source),
                                    ('kernel', kernel_source)):
            with self.subTest(target=target):
                result = check(source_text, target)
                self.assertFalse(result['ok'])
                self.assertEqual(result['diagnostics'][0]['code'], 'HK101_TAG')


if __name__ == '__main__':
    unittest.main()
