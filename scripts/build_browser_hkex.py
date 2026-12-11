#!/usr/bin/env python3
"""Build one real x86-64 HKEX from HTMLK with the browser code generator.

Chain: canonical Python front end (`compiler.ir` via ``scripts/ir_export.py``)
-> bounded IR JSON -> ``site/live/x86.mjs`` executed by Node -> HKEX bytes.

The *same* JS module runs in the GitHub Pages Worker, so the browser and this
offline proof compile the same checked program instead of two different front
ends. No emulation and no invented guest output happens here; only the container
produced by the generator is validated and written.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.ir_export import export_source, to_json  # noqa: E402
from scripts.build_user_image import MAX_CODE_BYTES, HEADER_BYTES, fnv1a  # noqa: E402

MAX_SOURCE_BYTES = 131072
DRIVER = ROOT / 'site/live/x86.mjs'
CLI = ROOT / 'scripts/build_browser_hkex.mjs'


def node_binary() -> str:
    """Resolve Node: explicit environment override, then PATH."""
    candidate = os.environ.get('HTMLK_NODE') or 'node'
    found = shutil.which(candidate)
    if found:
        return found
    if Path(candidate).is_file():
        return candidate
    raise RuntimeError('Node.js is required for the browser x86-64 backend '
                       '(set HTMLK_NODE or install node)')


def verify_image(image: bytes, source_sha256: str) -> dict:
    if len(image) < HEADER_BYTES + 1 or image[:4] != b'HKEX':
        raise ValueError('browser backend produced no HKEX container')
    if image[4] != 1 or image[5] != HEADER_BYTES or image[6] or image[7]:
        raise ValueError('browser backend produced an unsupported HKEX header')
    offset = int.from_bytes(image[8:12], 'little')
    length = int.from_bytes(image[12:16], 'little')
    checksum = int.from_bytes(image[16:20], 'little')
    if offset != 0:
        raise ValueError('browser backend HKEX must start at code offset zero')
    if not 1 <= length <= MAX_CODE_BYTES or len(image) != HEADER_BYTES + length:
        raise ValueError('browser backend HKEX code length is out of range')
    code = image[HEADER_BYTES:]
    if fnv1a(code) != checksum:
        raise ValueError('browser backend HKEX checksum does not match its code')
    return {'image_bytes': len(image), 'code_bytes': length,
            'code_fnv1a': checksum, 'image_sha256': sha256(image).hexdigest(),
            'source_sha256': source_sha256}


def build(source: Path, output: Path, *, node: str | None = None,
          document: dict | None = None) -> bytes:
    if source.is_symlink() or not source.is_file():
        raise ValueError('source must be a regular non-symlink file')
    raw = source.read_bytes()
    if not 0 < len(raw) <= MAX_SOURCE_BYTES:
        raise ValueError(f'source must contain 1..{MAX_SOURCE_BYTES} bytes')
    if document is None:
        document = export_source(raw.decode('utf-8'))
    payload = to_json(document)
    with tempfile.TemporaryDirectory(prefix='htmlk-browser-hkex-') as directory:
        ir_path = Path(directory) / 'program.ir.json'
        image_path = Path(directory) / 'program.hke'
        ir_path.write_text(payload + '\n', encoding='utf-8')
        result = subprocess.run([node or node_binary(), str(CLI),
                                 '--ir', str(ir_path), '--out', str(image_path)],
                                cwd=ROOT, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip().splitlines()
            raise ValueError('browser x86-64 backend refused the program: ' +
                             (detail[-1] if detail else 'unknown failure'))
        image = image_path.read_bytes()
        reported = {}
        for line in result.stdout.splitlines():
            if '=' in line:
                key, value = line.split('=', 1)
                reported[key] = value
    info = verify_image(image, document['source_sha256'])
    if reported.get('HKEX_IMAGE_SHA256', info['image_sha256']) != info['image_sha256']:
        raise ValueError('browser backend reported a different image than it wrote')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(image)
    return image


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--node', default=None,
                        help='Node.js executable (default: $HTMLK_NODE then PATH)')
    args = parser.parse_args(argv)
    if args.out.is_symlink():
        parser.error('refusing symlink output')
    try:
        image = build(args.source, args.out, node=args.node)
    except (ValueError, RuntimeError) as error:
        print(f'BROWSER_HKEX_BUILD_FAILED={error}', file=sys.stderr)
        return 1
    info = verify_image(image, '')
    print('BROWSER_HKEX_IMAGE_BYTES=' + str(info['image_bytes']))
    print('BROWSER_HKEX_CODE_BYTES=' + str(info['code_bytes']))
    print('BROWSER_HKEX_CODE_FNV1A=' + format(info['code_fnv1a'], '08x'))
    print('BROWSER_HKEX_IMAGE_SHA256=' + info['image_sha256'])
    try:
        document = export_source(args.source.read_text(encoding='utf-8'))
        print('BROWSER_HKEX_SOURCE_SHA256=' + document['source_sha256'])
        print('BROWSER_HKEX_IR_SHA256=' +
              sha256(to_json(document).encode('utf-8')).hexdigest())
    except Exception:  # noqa: BLE001 - a failed re-export is reported above
        pass
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
