#!/usr/bin/env python3
"""Prepare an opt-in loopback-only experiment from locally verified LLVM assets."""
from pathlib import Path
import argparse
import hashlib
import json
import shutil
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from scripts.build_public_browser_compiler import build

# Independently recorded upstream source-built LLVM Explorer manifest, 2026-11-29.
PINNED={
    'Compiler.js':(713187,'97fcbfb779813deb4ca6dc36f5550226507f8be53d8b1c0cd87e1820a4ce53b4'),
    'Compiler.wasm':(86780270,'15c16d146e8caf71e60b19f4703984f948f1d46a453664d3f982047b16be116d'),
    'Compiler.data':(45668886,'6acf560c2a76ea615c37b89622385d245044250a30ffd4bf0b951e2539ed8d46'),
}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--llvm-assets',required=True,type=Path)
    parser.add_argument('--out',required=True,type=Path)
    args=parser.parse_args()
    if args.out.exists():
        parser.error('output must be a new directory')
    for name,(size,digest) in PINNED.items():
        source=args.llvm_assets/name
        if source.is_symlink() or not source.is_file() or source.stat().st_size!=size:
            parser.error('LLVM asset size/type mismatch: '+name)
        data=source.read_bytes()
        if len(data)!=size or hashlib.sha256(data).hexdigest()!=digest:
            parser.error('LLVM asset pin mismatch: '+name)
    args.out.mkdir(parents=True)
    for name in PINNED:
        shutil.copyfile(args.llvm_assets/name,args.out/name)
    (args.out/'manifest.json').write_text(json.dumps({'version':'23.1.0','files':{n:{'bytes':s,'sha256':d} for n,(s,d) in PINNED.items()}}))
    build(args.out/'compiler')
    for name in ('link_browser_elf.py','build_user_image.py'):
        shutil.copyfile(ROOT/'scripts'/name,args.out/name)
    shutil.copyfile(ROOT/'scripts/tcc-freestanding/stdint.h',args.out/'stdint.h')
    shutil.copyfile(Path(__file__).with_name('probe.html'),args.out/'index.html')
    source='<program><main><print value="2026"/><halt/></main></program>'
    fixtures={'original':source,'mutated':source.replace('2026','2031'),
              'text':(ROOT/'examples/user-programs/html-message.html').read_text(),
              'stress':(ROOT/'examples/user-programs/html-tcc-stress.html').read_text(),
              'invalid':source.replace('<print ','<prnit ')}
    (args.out/'sources.json').write_text(json.dumps(fixtures),encoding='utf-8')


if __name__=='__main__':
    main()
