"""Browser Pyodide files are byte-exact canonical Python compiler sources.

Real Chromium Worker parity is an independent (not mocked) browser test;
this test protects the shipped Pages provenance and native compiler contract.

M2-UX7-C2 (below) additionally runs the *shipped* machine-code decoder over
every example image the same front end accepts, and checks its instruction
boundaries and mnemonics against GNU objdump. Nothing here emulates the guest
or asserts guest output: the listing describes real bytes only.

M2-UX7-D (last class) proves the /live/ workbench formats source and explains
diagnostics with the repository's own ``htmlk_fmt``/``htmlk_explain``: the
published files are byte-identical, they import from the Worker's flat
``/htmlk`` layout alone, the Worker's Python glue really runs them, and the
page's own controller replaces the editor only with verified text.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from compiler.diagnostics import check, check_with_c
from compiler.htmlk import compile_html
from compiler.language import CompileError
from scripts.build_public_browser_compiler import (
    COMPILER_FILES, SUPPLEMENTAL_FILES, build,
)
from scripts.build_browser_hkex import build as build_browser_image
from scripts.htmlk_explain import CATALOG, explain_document, resolve
from scripts.htmlk_fmt import format_source
from scripts.htmlk_report import UsageError
from scripts.ir_export import export_source, to_json
from scripts import test_browser_compiler_real as browser_parity

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / 'site/live'
INSPECT = LIVE / 'inspect.mjs'


class BrowserCompilerTests(unittest.TestCase):
    def test_real_browser_runner_stages_worker_imports_and_checks_hkex_bytes(self):
        # Load the staged module graph without starting Pyodide or requiring a
        # CDN. Chromium itself is covered by the opt-in runner.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            browser_parity.prepare_site(root)
            for name in ('compiler-worker.mjs', 'x86.mjs'):
                self.assertEqual((root/'live'/name).read_bytes(), (LIVE/name).read_bytes())
            if node_binary() is None:
                self.skipTest("Node.js required for the offline HKEX comparison")
            items = {item['name']: item for item in browser_parity.fixtures()}
            fixture = items['struct']
            self.assertNotEqual(items['original']['expected']['hkex'],
                                items['mutated']['expected']['hkex'])
            script = browser_parity.COMPARE + """
import assert from 'node:assert/strict';
import fs from 'node:fs';
globalThis.self = globalThis;
await import('./live/compiler-worker.mjs');
assert.equal(typeof self.onmessage, 'function');
const {compileIrToHkex} = await import('./live/x86.mjs');
const {expected, ir, invalid} = JSON.parse(fs.readFileSync(0, 'utf8'));
const actual = {...expected, hkex: compileIrToHkex(ir).image};
assert.deepEqual(mismatchesFor(actual, expected), []);
assert.deepEqual(mismatchesFor({...actual, hkex: null}, expected), ['hkex']);
assert.deepEqual(mismatchesFor({...actual, hkex_sha256: ''}, expected), ['hkex_sha256']);
actual.hkex[32] ^= 1;
assert.deepEqual(mismatchesFor(actual, expected), ['hkex']);
assert.deepEqual(mismatchesFor({...invalid, hkex: actual.hkex}, invalid), ['unexpected hkex']);
"""
            result = subprocess.run(
                [node_binary(), '--input-type=module', '-e', script], cwd=root,
                input=json.dumps(dict(expected=fixture['expected'],
                                      ir=export_source(fixture['source']),
                                      invalid=items['unknown-tag']['expected'])),
                capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_manifest_is_deterministic_and_contains_exact_canonical_sources(self):
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)/'compiler'
            old = build(directory)
            before = (directory/'manifest.json').read_bytes()
            self.assertEqual(old, build(directory))
            self.assertEqual(before, (directory/'manifest.json').read_bytes())
            self.assertEqual(old['schema_version'],2)
            self.assertEqual(old['pyodide_version'],'0.29.5')
            self.assertEqual(old['target'],'user')
            self.assertEqual(len(old['files']),len(COMPILER_FILES))
            # `compiler/__init__.py` is a legitimately empty package marker: the
            # Worker and this manifest must accept a 0-byte module.
            self.assertEqual(old['files']['__init__.py']['bytes'],0)
            self.assertEqual(set(old['files']),set(COMPILER_FILES))
            self.assertEqual(set(old['supplemental']), set(SUPPLEMENTAL_FILES))
            for path,(destination_name,source_name) in SUPPLEMENTAL_FILES.items():
                expected=(ROOT/source_name).read_bytes()
                self.assertEqual((directory/destination_name).read_bytes(),expected)
                self.assertEqual(old['supplemental'][path]['sha256'],
                                 hashlib.sha256(expected).hexdigest())
                self.assertEqual(old['supplemental'][path]['bytes'],len(expected))
            for name in COMPILER_FILES:
                expected=(ROOT/'compiler'/name).read_bytes()
                actual=(directory/name).read_bytes()
                self.assertEqual(actual,expected)
                self.assertEqual(old['files'][name]['sha256'],hashlib.sha256(expected).hexdigest())
                self.assertEqual(old['files'][name]['bytes'],len(expected))

    def test_symlink_destinations_are_never_followed(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            victim=root/'victim.txt'
            victim.write_text('NEVER REPLACE')
            output=root/'safe'
            output.mkdir()
            (output/'language.py').symlink_to(victim)
            with self.assertRaises(ValueError):
                build(output)
            self.assertEqual(victim.read_text(),'NEVER REPLACE')
            bad_dir=root/'outside'
            bad_dir.symlink_to(output)
            with self.assertRaises(ValueError):
                build(bad_dir)

    def test_single_pass_validated_c_preserves_diagnostics_and_bytes(self):
        fixture = (ROOT / 'examples' / 'human-agent-program.html').read_text()
        for source in (fixture, fixture.replace('<halt/>', '<prnit/>')):
            with self.subTest(source=source):
                expected = check(source, target='user', file='editor://htmlk-program.html')
                with patch('compiler.diagnostics.compile_html', wraps=compile_html) as compiler:
                    result, c = check_with_c(source, target='user', file='editor://htmlk-program.html')
                    self.assertEqual(compiler.call_count, 1)
                self.assertEqual(expected, result)
                if expected['ok']:
                    self.assertEqual(c, compile_html(source, target='user'))
                    self.assertEqual(hashlib.sha256(c.encode()).hexdigest(), result['generated_c_sha256'])
                else:
                    self.assertIsNone(c)

    def test_user_program_differential_code_hash_and_errors(self):
        template=subprocess.check_output(['node','--input-type=module','-e',
                   'import {TEMPLATE} from "./site/live/editor.mjs"; process.stdout.write(TEMPLATE)'],
                   cwd=ROOT,timeout=8).decode()
        changed=template.replace('value="2026"','value="2031"')
        self.assertNotEqual(template,changed)
        codes=[]
        for source in (template,changed):
            validation=check(source,target='user',file='editor://htmlk-program.html')
            self.assertTrue(validation['ok'],validation)
            code=compile_html(source,target='user')
            self.assertEqual(validation['generated_c_sha256'],hashlib.sha256(code.encode()).hexdigest())
            codes.append(code)
        self.assertNotEqual(codes[0],codes[1])
        self.assertEqual(hashlib.sha256(codes[0].encode()).hexdigest(),
                         'c776330a638300731a1a23eeef9a1b68b6b511915d0db5e28e22ff8534c23bfc')
        self.assertEqual(hashlib.sha256(codes[1].encode()).hexdigest(),
                         '74f31f1b58eec45a9420534a255e286280fb8d5347d08fd2566aed1572750f9c')
        invalid=template.replace('<print value="value"/>','<prnit value="value"/>')
        result=check(invalid,target='user',file='editor://htmlk-program.html')
        self.assertFalse(result['ok'])
        self.assertIsNone(result['generated_c_sha256'])
        self.assertEqual(result['diagnostics'][0]['code'],'HK101_TAG')
        self.assertEqual(result['diagnostics'][0]['line'],5)
        self.assertEqual(result['diagnostics'][0]['column'],5)
        self.assertIn('Did you mean <print>?',result['diagnostics'][0]['hint'])


# --------------------------------------------------------------------------
# M2-UX7-C2 — decoded machine-code listing and diagnostic source linking
# --------------------------------------------------------------------------

HARNESS = r"""
import fs from 'node:fs';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
const root = process.argv[2];
const mode = process.argv[3];
const x86 = await import(pathToFileURL(path.join(root, 'site/live/x86.mjs')));
const inspect = await import(pathToFileURL(path.join(root, 'site/live/inspect.mjs')));
const emit = value => process.stdout.write(JSON.stringify(value));
if (mode === 'compile') {
  const ir = JSON.parse(fs.readFileSync(process.argv[4], 'utf8'));
  const result = x86.compileIrToHkex(ir);
  fs.writeFileSync(process.argv[5], result.image);
  const decoded = inspect.decodeCodePage(result.code, result.layout);
  emit({image_sha256: createHash('sha256').update(result.image).digest('hex'),
        image_bytes: result.image.length,
        code_hex: Buffer.from(result.code).toString('hex'),
        layout: result.layout,
        offsets: decoded.ok ? decoded.rows.map(row => row.offset) : null,
        listing: inspect.buildListing(result.code, result.layout, 400)});
} else if (mode === 'decode') {
  const code = Uint8Array.from(Buffer.from(fs.readFileSync(process.argv[4], 'utf8').trim(), 'hex'));
  const layout = JSON.parse(fs.readFileSync(process.argv[5], 'utf8'));
  emit(inspect.decodeCodePage(code, layout));
} else if (mode === 'diagnostic') {
  const source = fs.readFileSync(process.argv[4], 'utf8');
  const frame = inspect.diagnosticFrame(source, JSON.parse(process.argv[5]));
  emit({frame, text: inspect.formatDiagnosticFrame(frame)});
} else {
  process.stderr.write('unknown mode ' + mode + '\n');
  process.exit(2);
}
"""

# Every example the canonical Python front end accepts for the Ring3 user
# target. Together they exercise arrays, loops, functions, signed division,
# shifts, comparisons and text reports, i.e. every form the emitter produces.
LISTING_FIXTURES = (
    'examples/user-programs/html-hello.html',
    'examples/user-programs/html-message.html',
    'examples/user-programs/html-multireport.html',
    'examples/user-programs/html-u64-report.html',
    'examples/user-programs/html-i64-report.html',
    'examples/user-programs/html-tcc-stress.html',
    'examples/array-kernel.html',
    'examples/block-locals.html',
    'examples/branch-budget.html',
    'examples/ergonomic-program.html',
    'examples/framebuffer-kernel.html',
    'examples/human-agent-hello.html',
    'examples/human-agent-program.html',
    'examples/inferred-let.html',
    'examples/kernel.html',
    'examples/m2-exercises-kernel.html',
    'examples/math-kernel.html',
)

OBJDUMP_LINE = re.compile(r'^\s*([0-9a-f]+):\t((?:[0-9a-f]{2} )+)\s*\t(\S+)(?:\s+(.*))?$')
LISTING_LINE = re.compile(r'^([0-9a-f]{4})  ([0-9a-f ]*?)\s\s(\S+)(.*)$')


def node_binary() -> str | None:
    candidate = os.environ.get('HTMLK_NODE') or 'node'
    return shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)


def objdump_binary() -> str | None:
    candidate = os.environ.get('HTMLK_OBJDUMP') or 'objdump'
    found = shutil.which(candidate)
    if found:
        return found
    # A locally extracted binutils tree is usable too, but CI must never depend
    # on it: without a tool this differential check skips instead of failing.
    fallback = Path('/workspace/work/toolchain/objdump')
    return str(fallback) if fallback.is_file() else None


class BrowserMachineListingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        node = node_binary()
        if node is None:
            raise unittest.SkipTest('Node.js is required to execute the browser backend')
        cls.node = node
        cls.directory = tempfile.TemporaryDirectory()
        cls.temp = Path(cls.directory.name)
        cls.harness = cls.temp / 'harness.mjs'
        cls.harness.write_text(HARNESS, encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def run_harness(self, *args: str) -> dict:
        done = subprocess.run([self.node, str(self.harness), str(ROOT), *args],
                              cwd=ROOT, capture_output=True, text=True, timeout=180)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        return json.loads(done.stdout)

    def compile_example(self, relative: str) -> dict:
        source = (ROOT / relative).read_text(encoding='utf-8')
        document = export_source(source)
        ir_path = self.temp / 'program.ir.json'
        ir_path.write_text(to_json(document), encoding='utf-8')
        image_path = self.temp / 'program.hke'
        outcome = self.run_harness('compile', str(ir_path), str(image_path))
        outcome['image_path'] = image_path
        outcome['source'] = source
        return outcome

    def compile_source(self, source: str, name: str) -> dict:
        ir_path = self.temp / (name + '.ir.json')
        ir_path.write_text(to_json(export_source(source)), encoding='utf-8')
        image_path = self.temp / (name + '.hke')
        return self.run_harness('compile', str(ir_path), str(image_path))

    def decode(self, code_hex: str, layout: dict) -> dict:
        code_path = self.temp / 'code.hex'
        code_path.write_text(code_hex + '\n', encoding='utf-8')
        layout_path = self.temp / 'layout.json'
        layout_path.write_text(json.dumps(layout), encoding='utf-8')
        return self.run_harness('decode', str(code_path), str(layout_path))

    def objdump_instructions(self, code: bytes) -> list[tuple[int, str, list[str]]]:
        path = self.temp / 'code.bin'
        path.write_bytes(code)
        done = subprocess.run([objdump_binary(), '-D', '-b', 'binary', '-m', 'i386:x86-64',
                               '-M', 'intel', '--insn-width=16', str(path)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-400:])
        return [(int(match.group(1), 16), match.group(3), match.group(2).strip().split())
                for match in (OBJDUMP_LINE.match(line) for line in done.stdout.splitlines())
                if match]

    @staticmethod
    def listing_rows(text: str) -> list[tuple[int, str]]:
        rows = []
        for line in text.splitlines():
            if line.startswith(';'):
                continue
            match = LISTING_LINE.match(line)
            if match:
                rows.append((int(match.group(1), 16), match.group(3)))
        return rows

    def editor_template(self) -> str:
        return subprocess.check_output(
            [self.node, '--input-type=module', '-e',
             'import {TEMPLATE} from "./site/live/editor.mjs"; process.stdout.write(TEMPLATE)'],
            cwd=ROOT, timeout=60).decode()

    # ---- the real proof ------------------------------------------------

    def test_every_example_decodes_into_a_complete_listing(self):
        for relative in LISTING_FIXTURES:
            with self.subTest(fixture=relative):
                outcome = self.compile_example(relative)
                listing = outcome['listing']
                self.assertTrue(listing['ok'], listing.get('reason'))
                layout = outcome['layout']
                self.assertEqual(layout['schema'], 1)
                self.assertEqual(layout['code_bytes'], outcome['image_bytes'] - 32)
                # Every emitted byte is accounted for exactly once.
                self.assertEqual(listing['instruction_bytes'] + listing['data_bytes'],
                                 listing['code_bytes'])
                self.assertGreater(listing['instructions'], 0)
                # Only the documented kernel ABI ids may appear in a real image.
                self.assertLessEqual({entry['id'] for entry in listing['syscalls']},
                                     {0, 1, 2, 3, 4, 99})
                self.assertNotIn('M5_C_USER_VALUE=', listing['text'])
                self.assertNotIn('M5_RUN_EXIT_CODE', listing['text'])
                rows = self.listing_rows(listing['text'])
                self.assertEqual([row[0] for row in rows], outcome['offsets'])
                self.assertEqual(len(rows), listing['instructions'])
                # Source correlation must point inside the real source.
                lines = outcome['source'].count('\n') + 1
                self.assertTrue(layout['spans'])
                for span in layout['spans']:
                    self.assertGreaterEqual(span['line'], 1)
                    self.assertLessEqual(span['line'], lines)
                    self.assertLess(span['start'], span['end'])

    def test_layout_metadata_never_changes_the_emitted_bytes(self):
        """The side table is debug data: the offline proof must match exactly."""
        for relative in LISTING_FIXTURES:
            with self.subTest(fixture=relative):
                outcome = self.compile_example(relative)
                offline = build_browser_image(ROOT / relative, self.temp / 'offline.hke')
                self.assertEqual(hashlib.sha256(offline).hexdigest(), outcome['image_sha256'])
                self.assertEqual(outcome['image_path'].read_bytes(), offline)

    @unittest.skipIf(objdump_binary() is None, 'GNU objdump is not available')
    def test_decoder_boundaries_and_mnemonics_match_gnu_objdump(self):
        checked = 0
        for relative in LISTING_FIXTURES:
            with self.subTest(fixture=relative):
                outcome = self.compile_example(relative)
                listing = outcome['listing']
                self.assertTrue(listing['ok'], listing.get('reason'))
                code = bytes.fromhex(outcome['code_hex'])
                executable = code[:listing['code_bytes'] - listing['data_bytes']]
                reference = self.objdump_instructions(executable)
                rows = self.listing_rows(listing['text'])
                self.assertEqual([item[0] for item in reference], [item[0] for item in rows],
                                 'instruction boundaries must match GNU objdump')
                mismatched = [(hex(row[0]), ref[1], row[1])
                              for ref, row in zip(reference, rows) if ref[1] != row[1]]
                self.assertEqual(mismatched, [])
                checked += len(rows)
        self.assertGreater(checked, 1000, 'the differential check must cover the examples')

    def test_listing_names_only_syscalls_it_can_prove(self):
        template = self.editor_template()
        produced = self.compile_source(template, 'template')
        message = self.compile_source(
            (ROOT / 'examples/user-programs/html-message.html').read_text(encoding='utf-8'),
            'message')
        template_text = produced['listing']['text']
        self.assertIn('syscall 2 · unsigned report', template_text)
        self.assertIn('syscall 1 · exit status', template_text)
        # `int 0x80` with no provable id (the stack probe) carries no id note.
        self.assertIn('syscall 0 · stack probe', message['listing']['text'])
        self.assertIn('syscall 3 · text report', message['listing']['text'])
        self.assertIn('syscall 99 · protocol abort', message['listing']['text'])
        self.assertIn('텍스트 데이터', message['listing']['text'])
        self.assertIn('줄 4 · print_text', message['listing']['text'])

    def test_unsupported_or_inconsistent_bytes_fail_closed(self):
        outcome = self.compile_example('examples/user-programs/html-message.html')
        layout = outcome['layout']
        code_hex = outcome['code_hex']
        self.assertTrue(self.decode(code_hex, layout)['ok'])

        # A `syscall` instruction the generator never emits.
        patched = bytearray(bytes.fromhex(code_hex))
        patched[0x55:0x57] = b'\x0f\x05'
        rejected = self.decode(bytes(patched).hex(), layout)
        self.assertFalse(rejected['ok'])
        self.assertIn('unsupported 0x0f opcode', rejected['reason'])

        # A doubled REX prefix.
        patched = bytearray(bytes.fromhex(code_hex))
        patched[0x07:0x07] = b'\x48\x48'
        self.assertFalse(self.decode(bytes(patched).hex(), layout)['ok'])

        # Code that no longer matches the declared page length.
        self.assertFalse(self.decode(code_hex[:-2], layout)['ok'])

        # A layout range that is not on an instruction boundary.
        broken = json.loads(json.dumps(layout))
        broken['spans'][0]['start'] += 1
        rejected = self.decode(code_hex, broken)
        self.assertFalse(rejected['ok'])
        self.assertIn('instruction boundaries', rejected['reason'])

        # A call displacement aiming into the middle of an instruction.
        patched = bytearray(bytes.fromhex(code_hex))
        self.assertEqual(bytes(patched[:1]), b'\xe8')
        patched[1:5] = (1).to_bytes(4, 'little')      # entry call -> 0x06
        rejected = self.decode(bytes(patched).hex(), layout)
        self.assertFalse(rejected['ok'])
        self.assertIn('instruction boundary', rejected['reason'])

        # A text payload reported outside the data range.
        broken = json.loads(json.dumps(layout))
        broken['data'][0]['start'] -= 1
        self.assertFalse(self.decode(code_hex, broken)['ok'])

    # ---- page wiring ---------------------------------------------------

    def test_published_page_wires_the_listing_and_real_diagnostics(self):
        html = (LIVE / 'index.html').read_text(encoding='utf-8')
        module = (LIVE / 'compile.mjs').read_text(encoding='utf-8')
        inspect = INSPECT.read_text(encoding='utf-8')
        css = (LIVE / 'live.css').read_text(encoding='utf-8')
        missing = [identifier for identifier in
                   ('browser-listing', 'browser-listing-status', 'browser-save-listing',
                    'browser-diagnostics', 'browser-reproduce', 'browser-reproduce-command')
                   if 'id="' + identifier + '"' not in html]
        self.assertEqual(missing, [])
        for text in ('기계어 목록', '명령어 단위로 해독', '실행 기록과는 다릅니다'):
            self.assertIn(text, html)
        self.assertEqual([token for token in
                          ("from './inspect.mjs'", 'buildListing', 'diagnosticFrame',
                           'formatDiagnosticFrame', 'setSelectionRange', 'reproduceCommand',
                           'clearPanel') if token not in module], [])
        self.assertEqual([token for token in ('innerHTML', 'eval(', 'document.write')
                          if token in module or token in inspect], [])
        self.assertEqual([token for token in ('decodeCodePage', 'formatListing',
                                              'SYSCALL_NAMES', 'int 0x80', 'Fail closed')
                          if token not in inspect], [])
        self.assertNotIn('M5_C_USER_VALUE=', inspect)
        self.assertNotIn('M5_RUN_EXIT_CODE', inspect)
        self.assertNotIn('fetch(', inspect)
        self.assertIn('.machine-listing', css)
        self.assertIn('.diagnostic-frame', css)
        done = subprocess.run([self.node, '--check', str(INSPECT)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-400:])

    def test_diagnostics_link_to_the_exact_source_position(self):
        invalid = self.editor_template().replace('<print value="value"/>',
                                                '<prnit value="value"/>')
        result = check(invalid, target='user', file='editor://htmlk-program.html')
        self.assertFalse(result['ok'])
        issue = result['diagnostics'][0]
        self.assertEqual(issue['code'], 'HK101_TAG')
        source_path = self.temp / 'broken.html'
        source_path.write_text(invalid, encoding='utf-8')
        outcome = self.run_harness('diagnostic', str(source_path), json.dumps(issue))
        frame = outcome['frame']
        self.assertTrue(frame['ok'], frame)
        self.assertEqual(frame['line'], issue['line'])
        source_line = invalid.split('\n')[issue['line'] - 1]
        self.assertEqual(frame['text'], source_line)
        self.assertEqual(frame['caret'], ' ' * (issue['column'] - 1) + '^')
        self.assertIn('HK101_TAG', outcome['text'])
        self.assertIn('Did you mean <print>?', outcome['text'])
        # A location the source does not have is refused, never clamped.
        bad = self.run_harness('diagnostic', str(source_path),
                               json.dumps({'line': 99, 'column': 1, 'code': 'HK101_TAG'}))
        self.assertFalse(bad['frame']['ok'])
        self.assertIn('문서 전체', bad['text'])


# --------------------------------------------------------------------------
# M2-UX7-D — canonical htmlk fmt + htmlk explain inside the /live/ workbench
# --------------------------------------------------------------------------

# Exactly what Pages CI publishes: eight canonical compiler modules plus these
# supplemental files, each under the repository path the Worker reconstructs.
PUBLISHED_SUPPLEMENTAL = {
    'compiler/ir_expr.py': ('ir_expr.py', 'compiler/ir_expr.py'),
    'compiler/ir.py': ('ir.py', 'compiler/ir.py'),
    'scripts/ir_export.py': ('ir_export.py', 'scripts/ir_export.py'),
    'scripts/htmlk_fmt.py': ('htmlk_fmt.py', 'scripts/htmlk_fmt.py'),
    'scripts/htmlk_check.py': ('htmlk_check.py', 'scripts/htmlk_check.py'),
    'scripts/htmlk_report.py': ('htmlk_report.py', 'scripts/htmlk_report.py'),
    'scripts/htmlk_explain.py': ('htmlk_explain.py', 'scripts/htmlk_explain.py'),
}

MESSY_SOURCE = ("<program><main>\n"
                "   <let   name='answer' type='u64' value='42'/>\n"
                "      <print value='answer'/><halt />\n"
                "</main></program>\n")

FORMATTED_SOURCE = ('<program>\n  <main>\n'
                    '    <let name="answer" type="u64" value="42"/>\n'
                    '    <print value="answer"/>\n'
                    '    <halt/>\n  </main>\n</program>\n')

BROKEN_SOURCE = ("<program>\n  <main>\n"
                 "    <prnit value=\"answer\"/>\n"
                 "    <halt/>\n  </main>\n</program>\n")

# Compiled Python glue is executed in an isolated interpreter with only the
# published files on its path: no repo root, no site-packages of this project.
GLUE_RUNNER = '''
import sys, json
sys.path.insert(0, {layout!r})
sys.path.insert(0, {scripts!r})
{bootstrap}
_htmlk_source = {messy!r}
{format_glue}
_good = _htmlk_out
_htmlk_source = {broken!r}
{format_glue}
_bad = _htmlk_out
_htmlk_codes_json = json.dumps([item["code"] for item in json.loads(_bad)["diagnostics"]])
_guidance = (
{explain_glue}
)
print(json.dumps({{"good": json.loads(_good), "bad": json.loads(_bad),
                   "guidance": json.loads(_guidance)}}))
'''

# A minimal DOM and a stunted Worker: the page controller itself is the subject.
# The Worker replies with canned payloads, so nothing here pretends to run
# Pyodide or to be a browser; the real browser proof is the Chromium check.
DOM_HARNESS = r'''
import fs from 'node:fs';
import path from 'node:path';
import {pathToFileURL} from 'node:url';

const root = process.argv[2];
const data = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));

class FakeNode {
  constructor(tag) {
    this.tagName = String(tag || 'div').toUpperCase();
    this.children = [];
    this.listeners = {};
    this.className = '';
    this.textContent = '';
    this.value = '';
    this.disabled = false;
    this.dataset = {};
    this.type = '';
    this.selectionStart = 0;
    this.selectionEnd = 0;
  }
  append(...nodes) { for (const node of nodes) this.children.push(node); }
  appendChild(node) { this.children.push(node); return node; }
  replaceChildren(...nodes) { this.children = nodes; }
  remove() {}
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  dispatchEvent(event) { for (const fn of this.listeners[event.type] || []) fn(event); return true; }
  click() { this.dispatchEvent({type: 'click'}); }
  focus() {}
  setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
}

const ids = ['html-editor', 'browser-compile', 'browser-format', 'browser-format-undo',
  'browser-save-c', 'browser-save-hkex', 'browser-compile-status',
  'browser-compiler-output', 'browser-hkex-status', 'browser-listing-status',
  'browser-listing', 'browser-save-listing', 'browser-diagnostics',
  'browser-reproduce', 'browser-reproduce-command', 'browser-format-status'];
const nodes = Object.fromEntries(ids.map(id => [id, new FakeNode('div')]));
const document = {
  getElementById: id => nodes[id] || null,
  createElement: tag => new FakeNode(tag),
  body: new FakeNode('body'),
};

let lastRequest = null;
class FakeWorker {
  constructor() { this.onmessage = null; this.onerror = null; this.onmessageerror = null; }
  terminate() {}
  postMessage(message) {
    lastRequest = message;
    let reply = data.replies[message.action];
    if (Array.isArray(reply)) reply = reply.shift();
    if (!reply) return;
    const payload = Object.assign({}, reply,
      {requestId: message.requestId, action: message.action});
    setTimeout(() => { if (this.onmessage) this.onmessage({data: payload}); }, 0);
  }
}
globalThis.window = globalThis;
globalThis.addEventListener = globalThis.addEventListener || (() => {});
globalThis.document = document;
globalThis.Worker = FakeWorker;

await import(pathToFileURL(path.join(root, 'site/live/compile.mjs')).href);

const text = node => String(node.textContent || '') + node.children.map(text).join('');
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const editor = nodes['html-editor'];
const diagnostics = nodes['browser-diagnostics'];

editor.value = data.messy;
nodes['browser-format'].click();
await wait(50);
const formatted = {value: editor.value,
  status: nodes['browser-format-status'].textContent,
  main: nodes['browser-compile-status'].textContent,
  undo: nodes['browser-format-undo'].disabled};

// A compile press is not an edit: the pre-format text is still undoable.
nodes['browser-compile'].click();
await wait(120);
const undoAfterCompile = nodes['browser-format-undo'].disabled;

// A real edit does drop it, so undo can never discard newer work.
editor.value = editor.value + '\n';
editor.dispatchEvent({type: 'input'});
const undoAfterEdit = nodes['browser-format-undo'].disabled;

// Format once more and take it back: the visitor's exact text returns.
editor.value = data.messy;
nodes['browser-format'].click();
await wait(50);
nodes['browser-format-undo'].click();
await wait(50);
const undone = {value: editor.value,
  status: nodes['browser-format-status'].textContent,
  undo: nodes['browser-format-undo'].disabled};

editor.value = data.broken;
nodes['browser-format'].click();
await wait(50);
const refused = {value: editor.value,
  items: diagnostics.children.map(text),
  layout: diagnostics.children.map(item => item.children.map(child =>
    child.className || child.tagName)),
  status: nodes['browser-format-status'].textContent,
  output: nodes['browser-compiler-output'].textContent};

editor.value = data.template;
nodes['browser-compile'].click();
await wait(120);
const compiled = {saveC: nodes['browser-save-c'].disabled,
  status: nodes['browser-compile-status'].textContent,
  output: nodes['browser-compiler-output'].textContent,
  diagnostics: diagnostics.children.length};

process.stdout.write(JSON.stringify({formatted, undoAfterCompile, undone, undoAfterEdit,
  refused, compiled, lastRequest}));
'''


def published_layout(directory: Path) -> dict:
    """Publish the browser compiler exactly as CI does, then lay it out for Pyodide."""
    directory.mkdir(parents=True, exist_ok=True)
    manifest = build(directory)
    layout = directory / 'htmlk'
    (layout / 'compiler').mkdir(parents=True, exist_ok=True)
    for name in manifest['files']:
        (layout / 'compiler' / name).write_bytes((directory / name).read_bytes())
    for repository_path in manifest['supplemental']:
        destination = layout / repository_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((directory / Path(repository_path).name).read_bytes())
    return {'directory': directory, 'layout': layout, 'manifest': manifest}


class BrowserFormatterExplainTests(unittest.TestCase):
    """`htmlk fmt` and `htmlk explain` reach the page only as canonical modules."""

    @classmethod
    def setUpClass(cls):
        node = node_binary()
        if node is None:
            raise unittest.SkipTest('Node.js is required to execute the page controller')
        cls.node = node

    def editor_template(self) -> str:
        return subprocess.check_output(
            [self.node, '--input-type=module', '-e',
             'import {TEMPLATE} from "./site/live/editor.mjs"; process.stdout.write(TEMPLATE)'],
            cwd=ROOT, timeout=60).decode()

    # ---- what Pages publishes -----------------------------------------

    def test_published_pages_files_are_the_canonical_formatter_and_catalog(self):
        with tempfile.TemporaryDirectory() as td:
            published = published_layout(Path(td) / 'compiler')
            manifest = published['manifest']
            self.assertEqual(set(SUPPLEMENTAL_FILES), set(PUBLISHED_SUPPLEMENTAL))
            self.assertEqual(set(manifest['files']), set(COMPILER_FILES))
            self.assertEqual(len(manifest['files']), len(COMPILER_FILES))
            self.assertEqual(set(manifest['supplemental']), set(PUBLISHED_SUPPLEMENTAL))
            for repository_path, (name, source_name) in PUBLISHED_SUPPLEMENTAL.items():
                with self.subTest(path=repository_path):
                    expected = (ROOT / source_name).read_bytes()
                    self.assertGreater(len(expected), 0)
                    self.assertEqual((published['directory'] / name).read_bytes(), expected)
                    self.assertEqual(manifest['supplemental'][repository_path],
                                     {'sha256': hashlib.sha256(expected).hexdigest(),
                                      'bytes': len(expected)})
            # No copy of the formatter or catalog may live next to the page: the
            # browser runs the published canonical files, nothing else.
            for copied in ('htmlk_fmt.py', 'htmlk_explain.py', 'htmlk_report.py'):
                self.assertFalse((LIVE / copied).exists(),
                                 'site/live must not carry a second Python copy')

    def test_the_worker_layout_imports_them_by_bare_name(self):
        with tempfile.TemporaryDirectory() as td:
            layout = published_layout(Path(td) / 'compiler')['layout']
            script = (
                'import sys, json\n'
                'sys.path.insert(0, {layout!r})\n'
                'sys.path.insert(0, {scripts!r})\n'
                'import htmlk_fmt, htmlk_explain\n'
                'from htmlk_report import failure_report\n'
                'files = [htmlk_fmt.__file__, htmlk_explain.__file__]\n'
                'formatted = htmlk_fmt.format_source({messy!r}, target="user")\n'
                'try:\n'
                '    htmlk_fmt.format_source({broken!r}, target="user")\n'
                'except Exception as error:\n'
                '    report = failure_report({broken!r}, target="user", file="editor", error=error)\n'
                'else:\n'
                '    raise SystemExit("an invalid source was reformatted")\n'
                'entry = htmlk_explain.resolve("HK101_TAG")\n'
                'print(json.dumps({{"files": files, "changed": formatted.changed,\n'
                '   "text": formatted.text, "targets": list(formatted.targets),\n'
                '   "diagnostics": report["diagnostics"], "code": entry.code,\n'
                '   "fix": htmlk_explain.explain_document(entry)["explain"]["fix"]}}))\n'
            ).format(layout=str(layout), scripts=str(layout / 'scripts'),
                     messy=MESSY_SOURCE, broken=BROKEN_SOURCE)
            done = subprocess.run([sys.executable, '-I', '-c', script], cwd=str(layout),
                                  capture_output=True, text=True, timeout=180)
            self.assertEqual(done.returncode, 0, done.stderr[-800:])
            outcome = json.loads(done.stdout)
            self.assertEqual(outcome['text'], FORMATTED_SOURCE)
            self.assertTrue(outcome['changed'])
            self.assertEqual(outcome['targets'], ['linux', 'user'])
            self.assertEqual(outcome['diagnostics'][0]['code'], 'HK101_TAG')
            self.assertEqual(outcome['diagnostics'][0]['line'], 3)
            self.assertEqual(outcome['code'], 'HK101_TAG')
            self.assertTrue(outcome['fix'].strip())
            for name in outcome['files']:
                self.assertTrue(Path(name).resolve().is_relative_to(layout.resolve()), name)

    # ---- the canonical formatter contract ------------------------------

    def test_format_source_is_fail_closed_and_never_changes_meaning(self):
        stable = format_source(self.editor_template(), target='user')
        self.assertFalse(stable.changed, 'the shipped template is already canonical')
        self.assertEqual(set(stable.targets), {'linux', 'user'})

        messy = format_source(MESSY_SOURCE, target='user')
        self.assertTrue(messy.changed)
        self.assertEqual(messy.text, FORMATTED_SOURCE)
        # The exact proof the page relies on before it touches the editor.
        for target, digest in messy.generated_c_sha256.items():
            self.assertEqual(
                hashlib.sha256(compile_html(messy.text, target=target).encode()).hexdigest(),
                digest, target)
        self.assertEqual(format_source(messy.text, target='user').text, messy.text)

        from scripts.htmlk_report import failure_report
        with self.assertRaises(CompileError) as invalid:
            format_source(BROKEN_SOURCE, target='user')
        report = failure_report(BROKEN_SOURCE, target='user', file='editor', error=invalid.exception)
        self.assertEqual(report['diagnostics'][0]['code'], 'HK101_TAG')
        self.assertEqual((report['diagnostics'][0]['line'], report['diagnostics'][0]['column']),
                         (3, 5))
        for unusable in ('', '<program>'):
            with self.subTest(source=unusable):
                with self.assertRaises(Exception):
                    format_source(unusable, target='user')

    def test_every_diagnostic_the_workbench_reports_has_canonical_guidance(self):
        candidates = (
            BROKEN_SOURCE,
            '<program>\n  <main>\n    stray text\n    <halt/>\n  </main>\n</program>\n',
            '<program>\n  <main>\n    <print value="1"/>\n  </main>\n</program>\n',
            '<program>\n  <main>\n    <let name="x" type="u64"/>\n    <halt/>\n  </main>\n</program>\n',
            '<program>\n  <main>\n    <let name="x" type="u64" value="1"/>\n'
            '    <set name="missing" value="1"/>\n    <halt/>\n  </main>\n</program>\n',
            '<program>\n  <main>\n    <print/>\n    <halt/>\n  </main>\n</program>\n',
            '<program>\n  <main>\n    <let name="x" type="u64" value="&quot;a&quot;"/>\n'
            '    <halt/>\n  </main>\n</program>\n',
        )
        codes = set()
        for source in candidates:
            result = check(source, target='user', file='editor://htmlk-program.html')
            self.assertFalse(result['ok'], source)
            codes.update(item['code'] for item in result['diagnostics'])
        self.assertGreaterEqual(len(codes), 4, codes)
        for code in sorted(codes):
            with self.subTest(code=code):
                entry = resolve(code)
                self.assertEqual(entry.code, code)
                document = explain_document(entry)
                self.assertTrue(document['title'].strip())
                self.assertTrue(document['explain']['meaning'].strip())
                self.assertTrue(document['explain']['fix'].strip())
        self.assertGreaterEqual(len(CATALOG), len(codes))
        for entry in CATALOG:
            self.assertEqual(resolve(entry.code).code, entry.code)
            self.assertTrue(explain_document(entry)['explain']['fix'].strip(), entry.code)
        with self.assertRaises(UsageError) as unknown:
            resolve('HK999')
        self.assertEqual(unknown.exception.code, 'HK005_EXPLAIN')

    def test_worker_glue_really_runs_the_canonical_formatter_and_catalog(self):
        worker = (LIVE / 'compiler-worker.mjs').read_text(encoding='utf-8')
        scripts = {}
        for name in ('PYTHON_BOOTSTRAP', 'PYTHON_FORMAT', 'PYTHON_EXPLAIN'):
            match = re.search(r'const ' + name + r' = `([\s\S]*?)`;', worker)
            self.assertIsNotNone(match, 'missing embedded script ' + name)
            scripts[name] = match.group(1)
        for path in PUBLISHED_SUPPLEMENTAL:
            if path.startswith('scripts/htmlk_'):
                self.assertIn("'" + path + "'", worker)
        self.assertIn('htmlk_fmt.format_source', scripts['PYTHON_FORMAT'])
        self.assertIn("target='user'", scripts['PYTHON_FORMAT'])
        self.assertIn('htmlk_explain.explain_document', scripts['PYTHON_BOOTSTRAP'])
        for name, text_glue in scripts.items():
            self.assertNotIn(chr(92) + 'n', text_glue.replace('\\n', ''),
                             name + ' contains a doubled escape, not a newline')
            done = subprocess.run(
                [sys.executable, '-c',
                 'import sys; compile(sys.stdin.read(), sys.argv[1], "exec")', name],
                input=text_glue, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, name + ': ' + done.stderr[-400:])

        with tempfile.TemporaryDirectory() as td:
            layout = published_layout(Path(td) / 'compiler')['layout']
            runner = GLUE_RUNNER.format(
                layout=str(layout), scripts=str(layout / 'scripts'),
                bootstrap=scripts['PYTHON_BOOTSTRAP'], format_glue=scripts['PYTHON_FORMAT'],
                explain_glue=scripts['PYTHON_EXPLAIN'],
                messy=MESSY_SOURCE, broken=BROKEN_SOURCE)
            done = subprocess.run([sys.executable, '-I', '-c', runner], cwd=str(layout),
                                  capture_output=True, text=True, timeout=180)
            self.assertEqual(done.returncode, 0, done.stderr[-800:])
            outcome = json.loads(done.stdout)
            good = outcome['good']
            self.assertTrue(good['ok'], good)
            self.assertTrue(good['changed'])
            self.assertEqual(good['formatted'], FORMATTED_SOURCE)
            self.assertEqual(good['targets'], ['linux', 'user'])
            self.assertEqual(good['formatted_sha256'],
                             hashlib.sha256(FORMATTED_SOURCE.encode()).hexdigest())
            self.assertEqual(good['formatted_bytes'], len(FORMATTED_SOURCE.encode()))
            bad = outcome['bad']
            self.assertFalse(bad['ok'])
            self.assertEqual(bad['diagnostics'][0]['code'], 'HK101_TAG')
            self.assertEqual((bad['diagnostics'][0]['line'], bad['diagnostics'][0]['column']), (3, 5))
            self.assertIsNone(bad['generated_c_sha256'])
            guidance = outcome['guidance']['HK101_TAG']
            expected = explain_document(resolve('HK101_TAG'))
            self.assertEqual(guidance['title'], expected['title'])
            self.assertEqual(guidance['meaning'], expected['explain']['meaning'])
            self.assertEqual(guidance['fix'], expected['explain']['fix'])
            self.assertEqual(guidance['related'], expected['explain']['related'])

    # ---- the page controller itself ------------------------------------

    def test_page_wires_the_formatter_and_the_catalog_guidance(self):
        html = (LIVE / 'index.html').read_text(encoding='utf-8')
        module = (LIVE / 'compile.mjs').read_text(encoding='utf-8')
        css = (LIVE / 'live.css').read_text(encoding='utf-8')
        missing = [identifier for identifier in
                   ('browser-format', 'browser-format-status', 'browser-format-undo')
                   if 'id="' + identifier + '"' not in html]
        self.assertEqual(missing, [])
        for text in ('서식 정리', '서식 되돌리기',
                     'scripts/htmlk_fmt.py', 'scripts/htmlk_explain.py'):
            self.assertIn(text, html)
        for token in ("startAction('compile')", "startAction('format')",
                      'applyCompileResult', 'applyFormatResult', 'diagnostic-explain',
                      'message.action !== action', 'sourceState(formatted)',
                      'lastFormatSource', 'worker.postMessage({requestId:id,source:snapshot,action})'):
            self.assertIn(token, module)
        self.assertNotIn('innerHTML', module)
        # The page owns no formatter and no explanation text of its own.
        self.assertNotIn('format_source', module)
        self.assertNotIn('Did you mean', module)
        for token in ('.diagnostic-explain', '.diagnostic-explain-fix',
                      '.browser-format-status'):
            self.assertIn(token, css)
        done = subprocess.run([self.node, '--check', str(LIVE / 'compile.mjs')],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-400:])

    def test_page_replaces_the_editor_only_with_verified_text(self):
        with tempfile.TemporaryDirectory() as td:
            harness = Path(td) / 'dom_harness.mjs'
            harness.write_text(DOM_HARNESS, encoding='utf-8')
            data = {
                'messy': MESSY_SOURCE,
                'broken': BROKEN_SOURCE,
                'template': self.editor_template(),
                'replies': {
                    # The first two format presses succeed, the third is refused.
                    'format': [
                        {
                            'type': 'result', 'ok': True, 'schema_version': 1, 'changed': True,
                            'formatted': FORMATTED_SOURCE,
                            'source_bytes': len(MESSY_SOURCE.encode()),
                            'formatted_bytes': len(FORMATTED_SOURCE.encode()),
                            'targets': ['linux', 'user'],
                        },
                        {
                            'type': 'result', 'ok': True, 'schema_version': 1, 'changed': True,
                            'formatted': FORMATTED_SOURCE,
                            'source_bytes': len(MESSY_SOURCE.encode()),
                            'formatted_bytes': len(FORMATTED_SOURCE.encode()),
                            'targets': ['linux', 'user'],
                        },
                        {
                            'type': 'result', 'ok': False, 'schema_version': 1,
                            'diagnostics': [{
                                'severity': 'error', 'code': 'HK101_TAG',
                                'message': '<prnit> is not allowed under <main>',
                                'line': 3, 'column': 5,
                                'hint': 'Did you mean <print>?',
                            }],
                            'explain': {'HK101_TAG': {
                                'code': 'HK101_TAG',
                                'title': 'A tag is unknown or not allowed under its parent',
                                'category': 'language',
                                'meaning': 'A tag must appear under one of its documented parents.',
                                'fix': 'Use a documented tag under a documented parent.',
                                'related': ['HK102_ATTRS'],
                            }},
                        },
                    ],
                    'compile': {
                        'type': 'result', 'ok': True, 'c': '/* real C */\n',
                        'generated_c_sha256': 'a' * 64,
                    },
                },
            }
            reply_path = Path(td) / 'session.json'
            reply_path.write_text(json.dumps(data), encoding='utf-8')
            done = subprocess.run([self.node, str(harness), str(ROOT), str(reply_path)],
                                  cwd=ROOT, capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr[-800:])
            outcome = json.loads(done.stdout)
            self.assertEqual(outcome['formatted']['value'], FORMATTED_SOURCE)
            self.assertIn('서식 적용 완료', outcome['formatted']['status'])
            self.assertFalse(outcome['formatted']['undo'])
            self.assertFalse(outcome['undoAfterCompile'],
                             'a compile press must not discard the undo')
            self.assertEqual(outcome['undone']['value'], MESSY_SOURCE)
            self.assertTrue(outcome['undone']['undo'])
            self.assertIn('되돌렸', outcome['undone']['status'])
            self.assertTrue(outcome['undoAfterEdit'],
                            'a real edit must drop the stale pre-format text')
            # A refused source is shown, explained, and left untouched.
            self.assertEqual(outcome['refused']['value'], BROKEN_SOURCE)
            self.assertIn('HK101_TAG', outcome['refused']['output'])
            self.assertEqual(len(outcome['refused']['items']), 1)
            refusal = outcome['refused']['items'][0]
            self.assertIn('HK101_TAG', refusal)
            self.assertIn('오류 원인', refusal)
            self.assertIn('해결 방법', refusal)
            self.assertIn('A tag must appear under one of its documented parents.', refusal)
            self.assertIn('Did you mean <print>?', refusal)
            self.assertEqual(outcome['refused']['layout'][0],
                             ['diagnostic-jump', 'diagnostic-explain', 'diagnostic-frame'])
            self.assertIn('원본을 유지했습니다', outcome['refused']['status'])
            self.assertFalse(outcome['compiled']['saveC'])
            self.assertEqual(outcome['compiled']['output'], '/* real C */\n')
            self.assertEqual(outcome['compiled']['diagnostics'], 0)
            self.assertEqual(outcome['lastRequest']['action'], 'compile')
            self.assertEqual(outcome['lastRequest']['source'], data['template'])


if __name__ == '__main__':
    unittest.main()
