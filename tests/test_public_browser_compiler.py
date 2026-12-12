"""Browser Pyodide files are byte-exact canonical Python compiler sources.

Real Chromium Worker parity is an independent (not mocked) browser test;
this test protects the shipped Pages provenance and native compiler contract.

M2-UX7-C2 (below) additionally runs the *shipped* machine-code decoder over
every example image the same front end accepts, and checks its instruction
boundaries and mnemonics against GNU objdump. Nothing here emulates the guest
or asserts guest output: the listing describes real bytes only.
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
from scripts.build_public_browser_compiler import (
    COMPILER_FILES, SUPPLEMENTAL_FILES, build,
)
from scripts.build_browser_hkex import build as build_browser_image
from scripts.ir_export import export_source, to_json

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / 'site/live'
INSPECT = LIVE / 'inspect.mjs'


class BrowserCompilerTests(unittest.TestCase):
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
            self.assertEqual(len(old['files']),6)
            # `compiler/__init__.py` is a legitimately empty package marker: the
            # Worker and this manifest must accept a 0-byte module.
            self.assertEqual(old['files']['__init__.py']['bytes'],0)
            self.assertEqual(set(old['files']),set(COMPILER_FILES))
            self.assertEqual(set(old['supplemental']),
                             {'compiler/ir.py','scripts/ir_export.py'})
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
        for text in ('실제 기계어 해독 목록', 'decoded bytes', '실행 결과가 아니야'):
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


if __name__ == '__main__':
    unittest.main()
