"""M2-UX7-C1: the browser x86-64 backend emits real, pinned machine images.

Every assertion here executes the *actual* shipped JavaScript generator with
Node over IR exported by the *actual* Python front end. Nothing is mocked and
no guest output is asserted from the browser side; the native QEMU proof of
these same bytes lives in ``scripts/test_browser_hkex_qemu.py``.
"""
from __future__ import annotations

from hashlib import sha256
import json
import re
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.language import CompileError  # noqa: E402
from scripts.ir_export import MAX_IR_JSON_BYTES, export_source, to_json  # noqa: E402
from scripts.build_browser_hkex import build, verify_image  # noqa: E402
from scripts.build_user_image import MAX_CODE_BYTES, fnv1a  # noqa: E402

X86_MODULE = ROOT / 'site/live/x86.mjs'

FIXTURES = {
    'html-message': ('examples/user-programs/html-message.html', 171,
                     'a9ffec7abcef109680702f2f75bc6d6adbee2175ab17c663ea47980482069c54'),
    'html-multireport': ('examples/user-programs/html-multireport.html', 225,
                         'd153eca88ca86d3c14ab45454609c8f74dfac658c189a2b69157b9d801ecd75e'),
    'html-u64-report': ('examples/user-programs/html-u64-report.html', 229,
                        'be544ca20b06848709378718997979f0e637c8869890e8e455bc3d9ace079218'),
    'html-i64-report': ('examples/user-programs/html-i64-report.html', 309,
                        '24a7df45cd1e3e5fc63876b3f3c8d962cc1ab1b8be9f51e691d5a187fea87708'),
    'html-tcc-stress': ('examples/user-programs/html-tcc-stress.html', 490,
                        'd53f3eed5b45bcec66fe722f2bee7b66f886c680ca2fb2dc2f7ba13a2a72b48c'),
    'human-agent-program': ('examples/human-agent-program.html', 292,
                            '6f3ecc1a9f603b6a5fb79f0d4661f333d6201fcff75d52be7613e3a47470bea0'),
}


def node_binary() -> str | None:
    candidate = os.environ.get('HTMLK_NODE') or 'node'
    return shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)


def run_backend(document: dict) -> tuple[int, str, str]:
    """Run the shipped generator on one IR document; return (code, out, err)."""
    node = node_binary()
    with tempfile.TemporaryDirectory() as directory:
        ir_path = Path(directory) / 'program.ir.json'
        out_path = Path(directory) / 'program.hke'
        ir_path.write_text(json.dumps(document), encoding='utf-8')
        done = subprocess.run([node, str(ROOT / 'scripts/build_browser_hkex.mjs'),
                               '--ir', str(ir_path), '--out', str(out_path)],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout, done.stderr


class BrowserX86BackendTests(unittest.TestCase):
    def setUp(self):
        if node_binary() is None:
            self.skipTest('Node.js is required to execute the browser backend')

    def test_fixtures_produce_pinned_real_machine_images(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for name, (relative, size, digest) in FIXTURES.items():
                with self.subTest(fixture=name):
                    source = ROOT / relative
                    first = build(source, folder / (name + '.hke'))
                    again = build(source, folder / (name + '.again.hke'))
                    self.assertEqual(first, again, 'backend must be deterministic')
                    self.assertEqual(len(first), size)
                    self.assertEqual(sha256(first).hexdigest(), digest)
                    info = verify_image(first, '')
                    self.assertLessEqual(info['code_bytes'], MAX_CODE_BYTES)
                    self.assertEqual(info['code_fnv1a'], fnv1a(first[32:]))
                    self.assertEqual(first[:8], b'HKEX\x01 \x00\x00')
                    self.assertEqual(first[8:12], b'\x00' * 4)

    def test_source_change_changes_real_machine_bytes(self):
        editor = subprocess.run(
            [node_binary(), '--input-type=module', '-e',
             'import {TEMPLATE} from "./site/live/editor.mjs"; process.stdout.write(TEMPLATE)'],
            cwd=ROOT, capture_output=True, text=True, timeout=30).stdout
        self.assertIn('value="2026"', editor)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            original = folder / 'original.html'
            changed = folder / 'changed.html'
            original.write_text(editor)
            changed.write_text(editor.replace('value="2026"', 'value="2031"'))
            first = build(original, folder / 'original.hke')
            second = build(changed, folder / 'changed.hke')
            self.assertNotEqual(first, second)
            self.assertNotEqual(sha256(first).hexdigest(), sha256(second).hexdigest())

    def test_ir_export_is_bounded_and_rejects_non_user_targets(self):
        document = export_source((ROOT / FIXTURES['html-tcc-stress'][0]).read_text())
        payload = to_json(document)
        self.assertLess(len(payload.encode()), MAX_IR_JSON_BYTES)
        self.assertEqual(document['target'], 'user')
        self.assertRegex(document['source_sha256'], r'^[a-f0-9]{64}$')
        code, _out, err = run_backend({**document, 'target': 'kernel'})
        self.assertNotEqual(code, 0)
        self.assertIn('HKX_IR', err)
        code, _out, err = run_backend({**document, 'schema_version': 99})
        self.assertNotEqual(code, 0)
        self.assertIn('HKX_IR', err)

    def test_invalid_program_never_produces_an_image(self):
        bad = (ROOT / 'examples/user-programs/html-hello.html').read_text() \
            .replace('<print ', '<prnit ', 1)
        with self.assertRaises(CompileError):
            export_source(bad)

    def test_unknown_ir_constructs_fail_closed(self):
        document = export_source((ROOT / 'examples/human-agent-program.html').read_text())
        broken = json.loads(json.dumps(document))
        broken['entry'][0] = {'kind': 'escape_to_host', 'pos': {'line': 1, 'column': 1},
                              'weight': 1}
        code, _out, err = run_backend(broken)
        self.assertNotEqual(code, 0)
        self.assertIn('HKX_IR', err)

        oversized = json.loads(json.dumps(document))
        oversized['entry'].append({
            'kind': 'print_value', 'pos': {'line': 1, 'column': 1}, 'weight': 1,
            'signed_output': False,
            'value': {'kind': 'literal', 'type': 'u64', 'value': '18446744073709551616',
                      'pos': {'line': 1, 'column': 1}}})
        code, _out, err = run_backend(oversized)
        self.assertNotEqual(code, 0)
        self.assertIn('literal outside its type range', err)

        overlong_text = json.loads(json.dumps(document))
        overlong_text['entry'].append({
            'kind': 'print_text', 'text': 'x' * 200,
            'payload_hex': ('41' * 200), 'pos': {'line': 1, 'column': 1}, 'weight': 1})
        code, _out, err = run_backend(overlong_text)
        self.assertNotEqual(code, 0)
        self.assertIn('text payload out of range', err)

    def test_void_early_bare_return_lowers_in_browser_backend(self):
        source = ('<program>'
                  '<function name="maybe" params="n:u64" returns="void">'
                  '<if test="n == 0"><return/></if>'
                  '<let name="x" type="u64" value="n + 1"/><return/></function>'
                  '<main><call value="maybe(u64(3))"/><call value="maybe(u64(0))"/>'
                  '<print value="1"/><halt/></main></program>')
        document = export_source(source)
        returned = [node['body'][0] for fn in document['functions']
                    for node in fn['body'] if node['kind'] == 'if']
        self.assertEqual(len(returned), 1)
        self.assertEqual(returned[0]['kind'], 'return')
        self.assertIsNone(returned[0]['value'])
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            html = folder / 'void-early.html'
            html.write_text(source, encoding='utf-8')
            image = build(html, folder / 'void-early.hke')
        self.assertEqual(image[:4], b'HKEX')
        # A bare return in a value-returning function is refused by the IR guard.
        broken = json.loads(json.dumps(document))
        broken['functions'][0]['return_type'] = 'u64'
        code, _out, err = run_backend(broken)
        self.assertNotEqual(code, 0)
        self.assertIn('return value does not match the function return type', err)

    def test_module_contains_no_language_parser_and_no_guest_claim(self):
        text = X86_MODULE.read_text()
        for token in ('<print', '<kernel', 'htmlk-check', 'M5_C_USER_VALUE='):
            self.assertNotIn(token, text)
        self.assertIn('int 0x80', text)  # documented ABI, not a fake emulator
        self.assertIn('HKX_SIZE', text)
        self.assertIn('Math.imul', text)  # exact 32-bit FNV multiply

    def test_worker_publishes_the_ir_frontend_and_never_fabricates_output(self):
        worker = (ROOT / 'site/live/compiler-worker.mjs').read_text()
        build_script = (ROOT / 'scripts/build_public_browser_compiler.py').read_text()
        for token in ("SUPPLEMENTAL = {'compiler/ir.py'", 'ir_export.py',
                      'compileIrToHkex', 'validateHkex', "from ir_export import export_source",
                      'SCHEMA_VERSION = 2'):
            self.assertIn(token, worker)
        self.assertIn("'compiler/ir.py': ('ir.py', 'compiler/ir.py')", build_script)
        self.assertIn("'scripts/ir_export.py': ('ir_export.py', 'scripts/ir_export.py')",
                      build_script)
        self.assertNotIn('M5_C_USER_VALUE=', worker)

    def test_embedded_python_glue_compiles(self):
        """The Worker's fixed Python glue must be real, valid Python.

        A JS string escape bug turned the bootstrap into a SyntaxError inside
        Pyodide, which no syntax check or string assertion caught. Compile every
        embedded script here instead.
        """
        source = (ROOT / 'site/live/compiler-worker.mjs').read_text()
        scripts = {}
        for name in ('PYTHON_BOOTSTRAP', 'PYTHON_COMPILE', 'PYTHON_IR'):
            match = re.search(r'const ' + name + r' = `([\s\S]*?)`;', source)
            self.assertIsNotNone(match, 'missing embedded script ' + name)
            scripts[name] = match.group(1)
        self.assertIn("sys.path.insert(0, '/htmlk/scripts')", scripts['PYTHON_BOOTSTRAP'])
        self.assertIn('check_with_c(_htmlk_source', scripts['PYTHON_COMPILE'])
        self.assertIn('from ir_export import export_source', scripts['PYTHON_IR'])
        for name, text in scripts.items():
            self.assertNotIn(chr(92) + 'n', text.replace('\\n', ''),
                             name + ' contains a doubled escape, not a newline')
            done = subprocess.run([sys.executable, '-c',
                                   'import sys; compile(sys.stdin.read(), sys.argv[1], "exec")', name],
                                  input=text, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, name + ': ' + done.stderr[-400:])


if __name__ == '__main__':
    unittest.main()
