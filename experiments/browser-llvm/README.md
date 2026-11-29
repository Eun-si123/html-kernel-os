# M2-UX7-B2: experimental browser HTMLK → x86-64 HKEX

This is a **local research spike**, not an integrated Pages feature or a secure
untrusted-code sandbox. It uses canonical HTMLK through Pyodide, upstream LLVM
Explorer's WASM Clang for x86-64 ET_REL, and a bounded Python linker. No native
tools or server-side compilation are used in the browser pipeline. It does not
run an emulator, update an ISO or grant the HTML ABI to imported objects.

## Reproduce

The upstream source-built runtime was inspected at LLVM Explorer v0.11.0,
LLVM 23.1.0, WasmBolt revision 6566da129fde331db3f4f24856c7ea56c2c4d71c.
Obtain the three public compiler assets from
https://llvm-explorer.dev/compiler/ (Compiler.js, Compiler.wasm, Compiler.data).
Inspect upstream licenses and code before executing. The exact known hashes
are pinned in prepare.py; mismatches fail closed. This download is optional,
not part of normal builds, Pages, or CI.

```sh
python3 experiments/browser-llvm/prepare.py --llvm-assets /path/to/assets --out build/browser-llvm-spike
python3 -m http.server 8765 --bind 127.0.0.1 --directory build/browser-llvm-spike
```

Open http://127.0.0.1:8765 in an existing browser. Pyodide 0.29.5 is fetched
from the same pinned CDN as the existing browser compiler, so the CDN must
be accessible. Use only the synthetic fixtures; do not load secrets. The
page reports results, hashes, and object/HKEX base64 in the page. Nothing
is uploaded by the page. It is an experimental main-thread probe, not a
responsive Worker-based production UI.

## Evidence (2026-11-29)

Real Chromium in the existing isolated Playwright container ran the full
HTMLK→C→ELF→HKEX sequence. Each of the four valid fixtures returned a
native object and image; a misspelled tag returned HK101_TAG and no image.

| Fixture | ELF bytes | HKEX bytes | SHA-256 of HKEX |
| --- | ---: | ---: | --- |
| 2026 | 920 | 101 | faca7f062283582039ff6dadd89e4d8b915e87be4c1b37b1cc9f4c61e42fc237 |
| 2031 | 920 | 101 | 9497ed1fb0b6c05c458d69bb2ed1dc9bbfc0a42d22062f8ad778ca021e027b1c |
| Text | 1200 | 139 | ba96d6b5c42cddee51333b23765edbe59cb91c6c86149d786d3cb958049f232a |
| Array/function/while/division | 1048 | 127 | a35e3d6b1de09f951637ab3f240b9a312e8edb9d9e241672f3842a4c2628 |

The four browser objects independently linked on Linux through GNU ld with
the existing user entry/linker script and explicit zero padding produced
byte-identical HKEX files. The probe's object and image hashes matched the
independently captured objects and local linker output. Native QEMU tests
use the ordinary guarded **legacy** numeric-report ABI; the 2026/2031
fixtures are within its existing range. Both final browser-identical HKEX
files passed two actual CPL3 runs each on qemu64,+x2apic, with exact COM1
output and frame reclamation, returning to the shell. Text/advanced ABI execution from
these imported images is not claimed.

The bounded linker supports one ELF64 little-endian x86-64 relocatable
object, one entry symbol, executable .text and literal .rodata, with
internal R_X86_64_PC32 / PLT32 only. It rejects undefined symbols,
nonempty writable data/BSS, out-of-bounds/overlapping sections and
relocations, unsupported metadata, missing entry, and page overflow.
It does not verify instruction semantics, compiler provenance, or grant
trust to arbitrary ELF. The kernel's GCC/TCC byte-exact source proof and
timeout gates remain unchanged.

```sh
python3 -m unittest tests.test_browser_elf_link -v
```

## Why not deploy this yet?

The verified upstream runtime files total 133,162,343 bytes (before
transport compression), without Pyodide; upstream documents 256 MiB
initial WASM memory, excluding browser overhead. The supplied lld only
implements the Wasm driver: attempting x86 ELF linking returned 1.
The local linker is deliberately limited; broader Clang output and
runtime helpers may require additional support. There is no mobile
memory or latency measurement, no signed/independently reproducible
upstream build, no production Worker wiring and no browser ISO/guest
execution or HTML source/image attestation for this backend.
Next: measure a reduced x86-only toolchain, extend safe differential
fixtures, design a browser ISO build with source/image proof and test
actual guest execution. Keep existing GCC and TinyCC backends.

References:
- https://github.com/afshin/llvm-explorer/tree/v0.11.0/runtime
- https://llvm-explorer.dev/compiler/manifest.json
- https://github.com/anutosh491/WasmBolt
- https://gitlab.com/x86-psABIs/x86-64-ABI
- https://github.com/Eun-si123/html-kernel-os/issues/112
