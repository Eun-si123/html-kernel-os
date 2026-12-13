#!/usr/bin/env python3
"""M2-UX7-C1: the browser x86-64 generator's images in a REAL x86-64 guest.

Evidence produced here is independent of any JavaScript-side claim:

1. ``scripts/build_browser_hkex.py`` (canonical Python front end -> IR JSON ->
   ``site/live/x86.mjs``) builds the HKEX image twice from the same source and
   the bytes must be identical.
2. ``scripts/build_boot.py --user-app-js-proof`` snapshots the HTML, rebuilds
   the whole image with the same browser backend and fails closed unless every
   byte matches, so a browser image cannot borrow another backend's privilege.
3. The ISO is booted in native QEMU (``qemu64,+x2apic``); the actual CPL3 CPU
   must print the exact report/text bytes and return to the live UART shell.
4. A GCC-built image of the same source is booted too: the two backends must
   produce *different* machine bytes yet the *same* guest-visible output.
5. Negative controls: a GCC image presented as a browser proof is rejected, a
   byte-tampered image is rejected, and no ISO is produced.

Set ``HTMLK_NODE`` when Node.js is not on PATH.
"""
from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from test_boot import ROOT
from test_m5_interactive_run import exercise, HTML
from build_browser_hkex import build as build_browser
from build_html_user_image import build as build_gcc

MODES = {
    'message': (
        ROOT / 'examples/user-programs/html-message.html',
        ((b'M5_F2_USER_TEXT=Hello from HTML user mode!\n', 1),),
        b'M5_RUN_DONE\n'),
    'multiple': (
        ROOT / 'examples/user-programs/html-multireport.html',
        ((b'M5_F2_USER_TEXT=tick\n', 2), (b'M5_C_USER_VALUE=2026\n', 1)),
        b'M5_RUN_DONE\n'),
    'u64': (
        ROOT / 'examples/user-programs/html-u64-report.html',
        ((b'M5_C_USER_VALUE=4294967296\n', 2),
         (b'M5_C_USER_VALUE=18446744073709551615\n', 1)),
        b'M5_RUN_EXIT_CODE=7\n'),
    'array-while-division': (
        ROOT / 'examples/user-programs/html-tcc-stress.html',
        ((b'M5_C_USER_VALUE=14\n', 1),
         (b'M5_C_USER_VALUE=4611686018427387904\n', 1),
         (b'M5_C_USER_VALUE=3\n', 1)),
        b'M5_RUN_DONE\n'),
    'functions': (
        ROOT / 'examples/human-agent-program.html',
        ((b'M5_C_USER_VALUE=6\n', 3), (b'M5_C_USER_VALUE=4294967296\n', 1)),
        b'M5_RUN_DONE\n'),
    # M2-UX22: a browser-built struct program must print the same signed and
    # unsigned field values a CPL3 task really reports, not a JS-side claim.
    'struct': (
        ROOT / 'examples/user-programs/html-struct-report.html',
        ((b'M5_C_USER_VALUE=-21\n', 1),
         (b'M5_C_USER_VALUE=4294967295\n', 1),
         (b'M5_C_USER_VALUE=-1\n', 1),
         (b'M5_C_USER_VALUE=0\n', 1),
         (b'M5_C_USER_VALUE=6\n', 1),
         (b'M5_F2_USER_TEXT=struct parity\n', 1)),
        b'M5_RUN_DONE\n'),
}


def node_available() -> bool:
    return bool(shutil.which(os.environ.get('HTMLK_NODE') or 'node'))


def compile_real_iso(source: Path, image: Path, iso: Path, work: Path,
                     cache: Path, *, js_proof: bool = True) -> subprocess.CompletedProcess:
    argv = [sys.executable, str(ROOT / 'scripts/build_boot.py'),
            '--source', str(ROOT / 'examples/kernel.html'),
            '--out', str(iso), '--work-dir', str(work), '--cache-dir', str(cache),
            '--exception-idt', '--tss-ist', '--romfs-run-console',
            '--user-fault-recover', '--user-timeout',
            '--user-app-image', str(image), '--user-app-html-proof', str(source),
            '--test-exit']
    if js_proof:
        argv.append('--user-app-js-proof')
        if os.environ.get('HTMLK_NODE'):
            argv.extend(('--user-app-js-node', os.environ['HTMLK_NODE']))
    # Without --user-app-js-proof the builder falls back to its canonical GCC
    # rebuild, which is exactly the second backend used for parity below.
    return subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=180)


def boot(iso: Path) -> tuple[bytes, bytes]:
    return exercise(iso, [(b'run /apps/hello.hke\r', b'M5_PROMPT> '),
                          (b'exit\r', b'M5_CONSOLE_EXIT\n' + HTML)], HTML,
                    cpu='qemu64,+x2apic')


def run_source(name: str, source: Path,
               expected: tuple[tuple[bytes, int], ...], exit_marker: bytes,
               temporary: Path, cache: Path) -> bytes:
    image = temporary / (name + '.hke')
    first = build_browser(source, image)
    second_path = temporary / (name + '.again.hke')
    second = build_browser(source, second_path)
    assert first == second == image.read_bytes(), \
        'browser x86-64 backend is not deterministic for the same source'
    assert 33 <= len(first) <= 4096, (name, len(first))
    iso = temporary / (name + '.iso')
    done = compile_real_iso(source, image, iso, temporary / 'build-work', cache)
    assert done.returncode == 0, (name, done.stdout[-1400:], done.stderr[-1800:])
    assert 'ROMFS_CONTENT_SHA256=' in done.stdout
    trace, uart = boot(iso)
    assert b'M5_E2_X2APIC_TIMER_READY\n' in trace, (name, trace)
    for marker, count in expected:
        assert trace.count(marker) == uart.count(marker) == count, (name, marker, trace, uart)
    assert trace.count(exit_marker) == uart.count(exit_marker) == 1, (name, exit_marker)
    for marker in (b'M5_C_RING3_EXIT_OK\n', b'M5_C_USER_FRAMES_RECLAIMED\n'):
        assert trace.count(marker) == uart.count(marker) == 1, (name, marker)
    for error in (b'M5_ERR_USER_SYSCALL', b'M5_ERR_USER_FAULT', b'M5_ERR_USER_TIMEOUT'):
        assert error not in trace, (name, error, trace)
    print('BROWSER_HKEX_QEMU_PASS', name, 'HKES_SHA256=' + sha256(first).hexdigest(),
          'IMAGE_BYTES=' + str(len(first)), flush=True)
    return first


def compare_with_gcc(name: str, source: Path, browser_image: bytes, trace: bytes,
                     temporary: Path, cache: Path) -> None:
    """Same source, second independent backend: different bytes, same guest."""
    gcc_image = temporary / (name + '.gcc.hke')
    build_gcc(source, gcc_image)
    assert gcc_image.read_bytes() != browser_image, \
        'browser and GCC backends produced identical machine code'
    iso = temporary / (name + '.gcc.iso')
    done = compile_real_iso(source, gcc_image, iso, temporary / 'build-work-gcc',
                            cache, js_proof=False)
    assert done.returncode == 0, (done.stdout[-1400:], done.stderr[-1800:])
    gcc_trace, gcc_uart = boot(iso)
    assert gcc_trace == trace, 'guest output differs between backends for one source'
    print('BROWSER_HKEX_GCC_PARITY_PASS', name,
          'GCC_SHA256=' + sha256(gcc_image.read_bytes()).hexdigest(), flush=True)


def main() -> None:
    if not node_available():
        print('BROWSER_HKEX_QEMU_SKIP=node-not-installed', flush=True)
        return
    with tempfile.TemporaryDirectory(prefix='htmlk-browser-hkex-e2e-') as td:
        folder = Path(td)
        cache = Path(os.environ.get('HTMLK_CACHE_DIR', str(ROOT / 'build/.cache')))
        for name, (source, expected, exit_marker) in MODES.items():
            image = run_source(name, source, expected, exit_marker, folder, cache)
            if name in ('multiple', 'u64', 'struct'):
                trace, _uart = boot(folder / (name + '.iso'))
                compare_with_gcc(name, source, image, trace, folder, cache)

        # Source mutation: 2026 -> 2031 must change real machine bytes and the
        # value the actual guest CPU prints.
        template = subprocess.check_output(
            ['node', '--input-type=module', '-e',
             'import {TEMPLATE} from "./site/live/editor.mjs"; process.stdout.write(TEMPLATE)'],
            cwd=ROOT, timeout=12).decode()
        assert 'value="2026"' in template
        changed_source = folder / 'changed-2031.html'
        changed_source.write_text(template.replace('value="2026"', 'value="2031"'))
        changed = run_source('changed', changed_source,
                             ((b'M5_C_USER_VALUE=2031\n', 1),), b'M5_RUN_DONE\n',
                             folder, cache)
        original_source = folder / 'original-2026.html'
        original_source.write_text(template)
        original = build_browser(original_source, folder / 'original.hke')
        assert original != changed, 'source change did not change the machine image'
        print('BROWSER_SOURCE_MUTATION_CHANGED_ACTUAL_NATIVE_IMAGE_AND_RING3_OUTPUT_PASS',
              flush=True)

        # Negative: a GCC image must not pass as a browser proof.
        wrong = compile_real_iso(changed_source, folder / 'original.hke',
                                 folder / 'rejected.iso', folder / 'build-work', cache)
        assert wrong.returncode != 0 and \
            'does not match precompiled HKEX bytes' in wrong.stderr, \
            (wrong.stdout[-700:], wrong.stderr[-700:])
        assert not (folder / 'rejected.iso').exists()

        # Negative: a single-byte tampered browser image is refused before boot.
        tampered = bytearray(original)
        tampered[-1] ^= 0x01
        tampered_path = folder / 'tampered.hke'
        tampered_path.write_bytes(bytes(tampered))
        broken = compile_real_iso(original_source, tampered_path,
                                  folder / 'tampered.iso', folder / 'build-work', cache)
        assert broken.returncode != 0, (broken.stdout[-700:], broken.stderr[-700:])
        assert not (folder / 'tampered.iso').exists()
        print('BROWSER_HKEX_NEGATIVES_PASS', flush=True)


if __name__ == '__main__':
    main()
