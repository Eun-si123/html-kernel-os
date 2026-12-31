#!/usr/bin/env python3
"""Copy the actual Python HTMLK compiler and a hash manifest for browser WASM.

Only the explicitly listed public-safe Python modules are exported as the
compiler package; the supplemental entries are the same repository's IR
serialiser, formatter, report layer and error catalog, published unchanged.
The worker loads these unchanged bytes in Pyodide's private virtual FS.
"""
from __future__ import annotations
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
COMPILER_FILES = ('__init__.py', 'numeric_types.py', 'value_types.py',
                  'parser_core.py', 'language.py', 'function_codegen.py',
                  'htmlk.py', 'modules.py', 'target_matrix.py',
                  'hint_rules.py', 'diagnostics.py')
# M2-UX7-C1: the canonical typed IR plus its serialiser are published unchanged
# so the browser lowers the SAME checked program the offline proof compiles.
SUPPLEMENTAL_FILES = {
    'compiler/ir_expr.py': ('ir_expr.py', 'compiler/ir_expr.py'),
    'compiler/ir.py': ('ir.py', 'compiler/ir.py'),
    'scripts/ir_export.py': ('ir_export.py', 'scripts/ir_export.py'),
    # M2-UX7-D: the /live/ workbench formats source and explains real
    # diagnostics with the repository's own formatter and error catalog, so
    # those modules (and the shared report layer they import) are published
    # byte-for-byte too. They are pure Python and add no browser-only path.
    'scripts/htmlk_fmt.py': ('htmlk_fmt.py', 'scripts/htmlk_fmt.py'),
    'scripts/htmlk_check.py': ('htmlk_check.py', 'scripts/htmlk_check.py'),
    'scripts/htmlk_report.py': ('htmlk_report.py', 'scripts/htmlk_report.py'),
    'scripts/htmlk_explain.py': ('htmlk_explain.py', 'scripts/htmlk_explain.py'),
}
# The per-file bound of one published browser compiler module. It is the same
# 128 KiB the language accepts as one source document (language.MAX_SOURCE_BYTES)
# instead of an unrelated round number: `compiler/language.py` reached the old
# 100,000-byte round number, and lowering it would have been a documentation
# cut, not a contract. Every published file is still refused above this bound
# here, in the Worker's own download limit and in tests/test_bool_type.py.
MAX_COMPILER_FILE = 131_072


def build(directory: Path) -> dict:
    if directory.is_symlink():
        raise ValueError('refusing browser compiler symlink output directory')
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {'schema_version': 2, 'runtime': 'Pyodide', 'pyodide_version': '0.29.5',
                'compiler': 'HTML Kernel Language canonical Python compiler',
                'target': 'user', 'files': {}, 'supplemental': {}}
    for name in COMPILER_FILES:
        source = ROOT / 'compiler' / name
        if source.is_symlink() or not source.is_file():
            raise ValueError('missing or symlinked canonical compiler: ' + name)
        raw = source.read_bytes()
        if len(raw) > MAX_COMPILER_FILE:
            raise ValueError('oversize canonical compiler: ' + name)
        destination = directory / name
        if destination.is_symlink():
            raise ValueError('refusing symlink destination: ' + name)
        destination.write_bytes(raw)
        manifest['files'][name] = {'sha256': sha256(raw).hexdigest(), 'bytes': len(raw)}
    for path, (destination_name, source_name) in SUPPLEMENTAL_FILES.items():
        source = ROOT / source_name
        if source.is_symlink() or not source.is_file():
            raise ValueError('missing or symlinked canonical IR source: ' + source_name)
        raw = source.read_bytes()
        if not raw or len(raw) > MAX_COMPILER_FILE:
            raise ValueError('oversize canonical IR source: ' + source_name)
        destination = directory / destination_name
        if destination.is_symlink():
            raise ValueError('refusing symlink destination: ' + destination_name)
        destination.write_bytes(raw)
        manifest['supplemental'][path] = {'sha256': sha256(raw).hexdigest(),
                                          'bytes': len(raw)}
    output = directory / 'manifest.json'
    if output.is_symlink():
        raise ValueError('refusing manifest symlink destination')
    output.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                                 separators=(',', ':')) + '\n', encoding='utf-8')
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out-dir', required=True, type=Path)
    args = parser.parse_args()
    manifest = build(args.out_dir)
    print('HTMLK_BROWSER_COMPILER_FILES=' + str(len(manifest['files'])))


if __name__ == '__main__':
    main()
