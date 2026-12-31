#!/usr/bin/env python3
"""Opt-in Chromium/Pyodide parity against CPython and the Node HKEX build.

Serves synthetic fixtures and canonical modules from a temporary loopback
directory. Requires Chromium, CDN access and Node for the offline images.
This compares compiler output only. It does not boot a guest.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compiler.diagnostics import check_with_c
from compiler.htmlk import compile_html
from scripts.build_browser_hkex import build as build_hkex
from scripts.build_public_browser_compiler import build

COMPARE = """
function mismatchesFor(actual, expected) {
  const keys = ['schema_version','target','source_sha256','generated_c_sha256','ok','diagnostics','c'];
  const mismatches = keys.filter(k => JSON.stringify(actual[k]) !== JSON.stringify(expected[k]));
  if (expected.ok) {
    if (!(actual.hkex instanceof Uint8Array) || actual.hkex.length !== expected.hkex.length ||
        actual.hkex.some((byte, i) => byte !== expected.hkex[i])) mismatches.push('hkex');
    if (actual.hkex_sha256 !== expected.hkex_sha256) mismatches.push('hkex_sha256');
  } else if (actual.hkex != null) {
    mismatches.push('unexpected hkex');
  }
  return mismatches;
}
"""

PAGE = """<!doctype html><meta charset="utf-8"><script type="module">""" + COMPARE + """
const fixtures = await (await fetch('./fixtures.json')).json();
const results = [];
for (const item of fixtures) {
  const worker = new Worker('./live/compiler-worker.mjs', {type:'module'});
  const start = performance.now();
  try {
    const actual = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(Error('worker timeout')), 90000);
      const finish = fn => value => {clearTimeout(timer); fn(value);};
      worker.onerror = finish(reject);
      worker.onmessageerror = finish(reject);
      worker.onmessage = ({data}) => {
        if (data.requestId !== 1) return;
        if (data.type === 'result') finish(resolve)(data);
        if (data.type === 'error') finish(reject)(Error(data.message));
      };
      worker.postMessage({requestId:1,source:item.source});
    });
    const mismatches = mismatchesFor(actual, item.expected);
    results.push({name:item.name,mismatches,ms:Math.round(performance.now()-start)});
  } catch (error) {
    results.push({name:item.name,error:String(error?.message || error)});
  } finally { worker.terminate(); }
}
await fetch('/result',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(results)});
</script>"""


def fixtures():
    examples = ROOT / 'examples'
    base = '<program><main><print value="2026"/><halt/></main></program>'
    cases = [
        ('original', base, True),
        ('branch-bound', (examples/'branch-budget.html').read_text(), True),
        ('branch-over-budget', (examples/'branch-budget.html').read_text().replace('choose(0)', 'choose(0)+choose(1)'), False),
        ('constant-index', '<program><array name="a" values="10,20"/><print value="a[u32(4294967295)+1]"/><halt/></program>', True),
        ('constant-index-oob', '<program><array name="a" values="10,20"/><print value="a[1+1]"/><halt/></program>', False),
        ('array-cast', '<program><array name="a" values="10,20"/><print value="a[u32(4294967297)]"/><halt/></program>', True),
        ('array-cast-oob', '<program><array name="a" values="10,20"/><print value="a[u32(4294967298)]"/><halt/></program>', False),
        ('ergonomic', (examples/'ergonomic-program.html').read_text(), True),
        ('for-over-limit', '<program><for name="i" from="0" to="64"/><print value="1"/><halt/></program>', False),
        ('mixed-entry', '<program><print value="1"/><main><print value="2"/><halt/></main></program>', False),
        ('mutated', base.replace('2026', '2031'), True),
        ('functions-repeat', (examples/'human-agent-program.html').read_text(), True),
        ('array-while-division', (examples/'user-programs/html-tcc-stress.html').read_text(), True),
        ('signed-width-boundaries', (examples/'user-programs/html-i64-report.html').read_text(), True),
        ('unsigned-width-boundaries', (examples/'user-programs/html-u64-report.html').read_text(), True),
        ('text', (examples/'user-programs/html-message.html').read_text(), True),
        ('struct', (examples/'user-programs/html-struct-report.html').read_text(), True),
        ('unknown-tag', base.replace('<print ', '<prnit '), False),
        ('unknown-attribute', base.replace('value=', 'val='), False),
        ('wrong-nesting', base.replace('</main>', '</program>'), False),
        ('integer-overflow', base.replace('2026', '18446744073709551616'), False),
        ('undefined-variable', base.replace('2026', 'missing'), False),
        ('report-budget', '<program><main>' + '<print value="1"/>'*9 + '<halt/></main></program>', False),
    ]
    items = []
    for name, source, valid in cases:
        # The /live/ worker checks with untimed=True: its v86 guest has no
        # x2APIC user timer, so the bounded Ring3 profile applies there.
        checked, _ = check_with_c(source, target='user',
                                  file='editor://htmlk-program.html', untimed=True)
        if checked['ok'] != valid:
            raise RuntimeError(f'fixture {name} has wrong native validity: {checked}')
        expected = {k: v for k, v in checked.items() if k != 'file'}
        expected['c'] = compile_html(source,target='user') if valid else None
        if valid:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'fixture.html'
                path.write_text(source, encoding='utf-8')
                image = build_hkex(path, path.with_suffix('.hke'))
            expected['hkex'] = list(image)
            expected['hkex_sha256'] = sha256(image).hexdigest()
        items.append(dict(name=name, source=source, expected=expected))
    return items


def prepare_site(root: Path) -> None:
    build(root/'compiler')
    (root/'live').mkdir()
    for name in ('compiler-worker.mjs', 'x86.mjs'):
        shutil.copyfile(ROOT/'site/live'/name, root/'live'/name)
    (root/'index.html').write_text(PAGE, encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--chrome', help='local Chromium executable')
    mode.add_argument('--manual-browser', action='store_true', help='open printed loopback URL in existing Chromium')
    parser.add_argument('--timeout', type=int, default=240)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='htmlk-browser-parity-') as tmp:
        root = Path(tmp)/'www'
        root.mkdir()
        prepare_site(root)
        items = fixtures()
        (root/'fixtures.json').write_text(json.dumps(items), encoding='utf-8')
        done = threading.Event()
        outcome = []

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *a, **kw):
                super().__init__(*a, directory=str(root), **kw)
            def log_message(self, *a):
                pass
            def do_POST(self):
                if self.path != '/result' or self.headers.get('Origin') != origin:
                    self.send_error(403)
                    return
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 65536:
                    self.send_error(413)
                    return
                outcome.extend(json.loads(self.rfile.read(size)))
                self.send_response(204)
                self.end_headers()
                done.set()

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        origin = f'http://127.0.0.1:{server.server_port}'
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        print(f'BROWSER_PARITY_URL={origin}', flush=True)
        with (Path(tmp)/'browser.log').open('w+') as log:
            browser = subprocess.Popen([args.chrome, '--headless', '--disable-gpu',
                                        '--no-first-run', '--no-default-browser-check',
                                        f'--user-data-dir={Path(tmp)/"profile"}', origin],
                                       stdout=log, stderr=log) if args.chrome else None
            try:
                deadline = time.monotonic() + args.timeout
                while not done.wait(0.5):
                    if browser is not None and browser.poll() is not None:
                        log.seek(0)
                        raise RuntimeError('Chromium exited before result: ' + log.read()[:1500])
                    if time.monotonic() >= deadline:
                        raise RuntimeError('actual browser parity timed out')
            finally:
                if browser is not None:
                    browser.terminate()
                    try:
                        browser.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        browser.kill()
                        browser.wait()
                server.shutdown()
                server.server_close()
        print(json.dumps(outcome, indent=2, ensure_ascii=False))
        if [r.get('name') for r in outcome] != [i['name'] for i in items]:
            raise SystemExit('incomplete or out-of-order browser results')
        if any('error' in r or r.get('mismatches') != [] for r in outcome):
            raise SystemExit('actual browser parity FAILED')
        print(f'ACTUAL_BROWSER_PARITY={len(outcome)}/{len(items)}')


if __name__ == '__main__':
    main()
