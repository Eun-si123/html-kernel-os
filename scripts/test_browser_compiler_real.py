#!/usr/bin/env python3
"""Opt-in actual Chromium/Pyodide parity; needs a local Chromium and CDN access.

Serves synthetic fixtures and canonical modules from a temporary loopback
directory; does not deploy or use the user's browser profile.
"""
from __future__ import annotations

import argparse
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
from compiler.diagnostics import check
from compiler.htmlk import compile_html
from scripts.build_public_browser_compiler import build

PAGE = """<!doctype html><meta charset="utf-8"><script type="module">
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
    const keys = ['schema_version','target','source_sha256','generated_c_sha256','ok','diagnostics','c'];
    const mismatches = keys.filter(k => JSON.stringify(actual[k]) !== JSON.stringify(item.expected[k]));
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
        ('unknown-tag', base.replace('<print ', '<prnit '), False),
        ('unknown-attribute', base.replace('value=', 'val='), False),
        ('wrong-nesting', base.replace('</main>', '</program>'), False),
        ('integer-overflow', base.replace('2026', '18446744073709551616'), False),
        ('undefined-variable', base.replace('2026', 'missing'), False),
        ('report-budget', '<program><main>' + '<print value="1"/>'*9 + '<halt/></main></program>', False),
    ]
    items = []
    for name, source, valid in cases:
        checked = check(source, target='user', file='editor://htmlk-program.html')
        if checked['ok'] != valid:
            raise RuntimeError(f'fixture {name} has wrong native validity: {checked}')
        expected = {k: v for k, v in checked.items() if k != 'file'}
        expected['c'] = compile_html(source,target='user') if valid else None
        items.append(dict(name=name, source=source, expected=expected))
    return items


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
        build(root/'compiler')
        (root/'live').mkdir()
        shutil.copyfile(ROOT/'site/live/compiler-worker.mjs', root/'live/compiler-worker.mjs')
        items = fixtures()
        (root/'fixtures.json').write_text(json.dumps(items), encoding='utf-8')
        (root/'index.html').write_text(PAGE, encoding='utf-8')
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
